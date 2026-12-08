import asyncio
import logging
import time
from pathlib import Path
from uuid import uuid4

from ..genres import discover
from ..models import DeckPlan
from ..providers.codex import ProviderError
from ..store import ACTIVE, matches, read, remove_folder, replace
from .audio import audio_info
from .compile import compile_video
from .images import Images
from .plan import plan_story
from .transcribe import transcribe

LOG = logging.getLogger(__name__)


class Runner:
    def __init__(self, settings, store, codex, groq, deliver):
        self.settings, self.store = settings, store
        self.codex, self.groq, self.deliver = codex, groq, deliver
        self.slots = asyncio.Semaphore(settings.max_concurrent_sessions)
        self.tasks = {}

    def genre(self, genre_id):
        genres, _ = discover(self.settings.root / "genres")
        if genre_id not in genres:
            raise ValueError("That genre is not installed or has invalid frontmatter.")
        return genres[genre_id]

    def admit(self, sid, filename, audio_file, sha, info, options, job=None):
        genre = self.genre(options.genre_id)
        attrs = options.model_dump()
        attrs["image_workers"] = attrs["image_workers"] or self.settings.image_workers
        if attrs["vision_qa"] is None:
            attrs["vision_qa"] = self.settings.vision_qa
        now = time.time()
        self.store.insert(sid, {
            "filename": filename, "audio_file": audio_file, "audio_sha256": sha, **info,
            "genre": genre.snapshot(), "options": attrs, "steps": {}, "title": Path(filename).stem,
            "created_at": now, "updated_at": now, "error": None, "reroll": None, "video": None,
            "channel_job": job[1] if job else None,
        }, job)
        self.schedule(sid)

    def schedule(self, sid):
        if sid not in self.tasks:
            task = self.tasks[sid] = asyncio.create_task(self.run(sid), name=f"deck-{sid}")
            task.add_done_callback(lambda finished: self.tasks.pop(sid, None) if self.tasks.get(sid) is finished else None)

    async def restore(self):
        trash = self.store.root / "trash"
        for tombstone in trash.glob("*"):
            if tombstone.is_dir() and not tombstone.is_symlink():
                folder = self.store.folder(tombstone.name)
                if self.store.get(tombstone.name) and not folder.exists():
                    replace(tombstone, folder)
                else:
                    await asyncio.to_thread(remove_folder, trash, tombstone)
        for session in self.store.sessions():
            for leftover in self.store.folder(session["id"]).glob("transcribe-*"):
                if leftover.is_dir() and not leftover.is_symlink():
                    await asyncio.to_thread(remove_folder, leftover.parent, leftover)
            if session["status"] in ACTIVE:
                self.schedule(session["id"])
            elif session["status"] == "completed" and session["channel_job"]:
                await self.deliver(session)

    async def close(self):
        jobs = list(self.tasks.values())
        for task in jobs:
            task.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        self.tasks.clear()

    async def cancel(self, session):
        sid = session["id"]
        if session["status"] not in ACTIVE:
            raise ValueError("This session is no longer running.")
        self.store.update(sid, "cancelled", event=("cancelled", {}), error=None)
        if task := self.tasks.get(sid):
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def retry(self, session):
        if session["status"] not in {"cancelled", "failed"} or session["id"] in self.tasks:
            raise ValueError("Only stopped sessions can be retried.")
        self.store.update(session["id"], "queued", event=("queued", {}), error=None)
        self.schedule(session["id"])

    def reroll(self, session, index, prompt=None):
        sid = session["id"]
        if session["status"] != "completed" or sid in self.tasks:
            raise ValueError("Wait for the verified video before rerolling a frame.")
        plan = DeckPlan.model_validate(read(self.store.folder(sid) / "plan.json"))
        frame = next((f for f in plan.frames if f.index == index), None)
        if frame is None:
            raise LookupError("That frame does not exist.")
        overrides = session.get("overrides", {}).copy()
        previous = overrides.get(str(index), {})
        overrides[str(index)] = {"ticket": uuid4().hex, "prompt": prompt or previous.get("prompt", frame.image_prompt)}
        self.store.update(sid, "rerolling", event=("rerolling", {"index": index}), reroll=index,
                          overrides=overrides, error=None)
        self.schedule(sid)

    async def delete(self, session):
        if session["status"] in ACTIVE or session["id"] in self.tasks:
            raise ValueError("Stop this session before deleting it.")
        folder = self.store.folder(session["id"])
        trash = self.store.root / "trash"
        trash.mkdir(exist_ok=True)
        tombstone = trash / session["id"]
        if folder.exists():
            if folder.resolve().parent != folder.parent.resolve() or tombstone.resolve().parent != trash.resolve():
                raise ValueError("The session folder resolves outside Deck's storage.")
            replace(folder, tombstone)
        try:
            self.store.delete(session["id"])
        except Exception:
            if tombstone.exists():
                replace(tombstone, folder)
            raise
        try:
            await asyncio.to_thread(remove_folder, trash, tombstone)
        except OSError:
            LOG.warning("Session deleted; file cleanup will retry on restart.")

    async def run(self, sid):
        async with self.slots:
            session = self.store.get(sid)
            if not session or session["status"] not in ACTIVE:
                return
            folder = self.store.folder(sid)
            reroll = session["reroll"]
            steps = session["steps"]
            state = "rerolling" if reroll else "running"
            self.store.update(sid, state, event=("started", {"status": state}))

            def step(name, phase, detail=""):
                entry = {"state": phase, "detail": detail}
                if steps.get(name) != entry:
                    steps[name] = entry
                    self.store.update(sid, event=("step", {"step": name, **entry}), steps=steps)

            try:
                step("probe", "active")
                source = folder / session["audio_file"]
                if not await asyncio.to_thread(matches, source, session["audio_sha256"]):
                    raise ValueError("The retained source audio is missing or changed.")
                info = await audio_info(self.settings, source)
                step("probe", "done", f"{info['duration']:.1f}s · {info['sample_rate']/1000:g} kHz")
                if reroll:
                    plan = DeckPlan.model_validate(read(folder / "plan.json"))
                    images = Images(self.codex, self.store, session, plan)
                    frame = next(f for f in plan.frames if f.index == reroll)
                    await images.reference_sheets(lambda _: None, generate=False, required=frame.entity_ids)
                    step("images", "active", f"Rerolling frame {reroll}")
                    await images.frame(frame)
                    step("images", "done", f"Frame {reroll} updated")
                    issues = [i for i in session.get("qa_issues", []) if i != reroll]
                else:
                    step("transcribe", "active")
                    transcript = await transcribe(self.settings, self.groq, session, folder,
                                                  lambda msg: step("transcribe", "active", msg))
                    step("transcribe", "done", f"{len(transcript['chunks'])} chunks · {len(transcript['segments'])} segments")
                    step("plan", "active")
                    plan = await plan_story(self.codex, session, transcript, folder)
                    self.store.update(sid, title=plan.title, frame_count=len(plan.frames), event=("plan_ready", {}))
                    step("plan", "done", f"{len(plan.frames)} beats · {len(plan.entities)} recurring entities")
                    images = Images(self.codex, self.store, session, plan)
                    if images.config["continuity"]:
                        step("references", "active")
                        await images.reference_sheets(lambda msg: step("references", "active", msg))
                        step("references", "done", f"{len(images.refs)} references ready")
                    step("images", "active")
                    await images.all_frames(lambda msg: step("images", "active", msg))
                    step("images", "done", f"{len(plan.frames)} of {len(plan.frames)} ready")
                    issues = []
                    if session["options"]["vision_qa"]:
                        step("qa", "active")
                        issues = await images.verify(lambda msg: step("qa", "active", msg))
                        step("qa", "done", steps["qa"]["detail"])
                    else:
                        step("qa", "skipped")
                hashes = await images.checked_hashes()
                step("compile", "active", "Encoding final video…")
                video = await compile_video(self.settings, folder, session, plan.frames, hashes,
                                            lambda msg: step("compile", "active", msg))
                step("compile", "done", "Verified H.264 · 1536×864 · 30 fps")
                if session["channel_job"]:
                    await self.deliver({**session, "video": video})
                self.store.update(sid, "completed", event=("compiled", video), video=video, reroll=None, qa_issues=issues)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                while isinstance(exc, ExceptionGroup):
                    exc = exc.exceptions[0]
                if isinstance(exc, (ValueError, ProviderError)):
                    message = str(exc).split(" [type=", 1)[0][:800]
                elif isinstance(exc, TimeoutError):
                    message = "A media or provider operation timed out. Retry this session."
                else:
                    LOG.error("Deck session %s failed with %s", sid, type(exc).__name__, exc_info=exc)
                    message = "Deck could not finish this session. See the terminal log and retry."
                self.store.update(sid, "failed", event=("error", {"message": message}), error=message)
