import asyncio
import hashlib
import logging
import re
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from PIL import Image

from .models import Channel, Options
from .store import atomic, file_hash, matches, read, remove_folder, replace, save
from .pipeline.audio import audio_info
from .pipeline.compile import verify_video

AUDIO = re.compile(r"(\d{2}-\d{2}-\d{2})_([1-9]\d*)\.mp3", re.I)
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def batch_date(value=None):
    if not value:
        return datetime.now(ZoneInfo("Asia/Kolkata")).date()
    for fmt in ("%Y-%m-%d", "%d-%m-%y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    raise ValueError("Use a valid date in YYYY-MM-DD or DD-MM-YY format.")


def blocks(path, limit, expected=None):
    checksum = hashlib.sha256()
    size = 0
    with path.open("rb") as source:
        while chunk := source.read(1024**2):
            size += len(chunk)
            if size > limit:
                raise ValueError("The source file exceeds the configured size limit.")
            checksum.update(chunk)
            yield chunk
    if expected and expected != checksum.hexdigest():
        raise ValueError("The source changed while it was being copied.")


class Youtube:
    def __init__(self, settings, store):
        self.settings, self.store = settings, store
        self.root = (settings.root / "youtube").resolve()
        self.lock = asyncio.Lock()

    def channel_folder(self, slug):
        folder = self.root / slug
        if not SLUG.fullmatch(slug) or slug in RESERVED or folder.resolve().parent != self.root or folder.is_symlink():
            raise ValueError("Use a channel folder with lowercase letters, numbers and single hyphens.")
        return folder

    def channels(self):
        result, errors = [], []
        for path in sorted(self.root.glob("*/settings.json")):
            try:
                raw = read(path)
                if not isinstance(raw, dict):
                    raise ValueError("Invalid settings.json.")
                slug = path.parent.name
                self.channel_folder(slug)
                if raw.get("slug", slug) != slug:
                    raise ValueError("Settings slug differs from the channel directory.")
                raw = {**raw, "slug": slug, "name": raw.get("name") or slug.replace("-", " ").title()}
                # Dated drops can retain the legacy channel settings file.
                if "genre" in raw and "genre_id" not in raw:
                    raw = {"slug": slug, "name": raw["name"], "genre_id": raw["genre"],
                           "reasoning_effort": raw.get("reasoning_effort", "low"),
                           "language": {"english": "en", "hindi": "hi"}.get(raw.get("language"), raw.get("language", "en")),
                           "custom_note": raw.get("custom_prompt", ""), "transition": raw.get("transition") or None}
                profile = Channel.model_validate(raw)
                result.append(profile.model_dump() | {"folder": str(path.parent)})
            except (OSError, ValueError) as exc:
                errors.append({"channel": path.parent.name, "message": str(exc).split(" [type=", 1)[0][:300]})
        return {"channels": result, "errors": errors}

    def save_channel(self, channel, runner):
        runner.genre(channel.genre_id)
        folder = self.channel_folder(channel.slug)
        if (folder / "settings.json").exists():
            raise ValueError("A channel with this folder name already exists.")
        save(folder / "settings.json", channel.model_dump())
        (folder / "videos").mkdir(exist_ok=True)
        return channel.model_dump() | {"folder": str(folder)}

    def watermark(self, slug, destination):
        if not slug:
            return
        folder = self.channel_folder(slug)
        path = folder / "watermark.png"
        if not path.is_file():
            return
        if path.resolve().parent != folder.resolve():
            raise ValueError("The watermark must be a PNG inside the channel folder.")
        try:
            with Image.open(path, formats=["PNG"]) as source:
                thumbnail = source.convert("RGBA")
                thumbnail.thumbnail((280, 160), Image.Resampling.LANCZOS)
                thumbnail.save(destination / "watermark.png", "PNG")
        except (OSError, Image.DecompressionBombError):
            raise ValueError("The channel watermark is not a readable PNG.") from None

    def jobs(self, today_only=False):
        with self.store.connect() as db:
            rows = db.execute("""SELECT j.*, s.status, s.data FROM youtube_jobs j JOIN sessions s ON j.session_id=s.id
                                 ORDER BY s.rowid DESC""").fetchall()
        prefix = batch_date().strftime("%d-%m-%y") + "_"
        return [{key: row[key] for key in ("slug", "name", "session_id", "status", "error")} |
                {"delivered": bool(row["delivered_hash"] and row["status"] == "completed" and not row["error"])}
                for row in rows if not today_only or row["name"].startswith(prefix)]

    async def run_batch(self, request, runner):
        date = batch_date(request.date)
        results = self.channels()
        channels = [c for c in results["channels"] if not request.channel_slug or request.channel_slug == c["slug"]]
        if request.channel_slug and not channels:
            raise ValueError("That channel has no valid settings.")
        added, existing, errors = [], [], results["errors"]
        async with self.lock:
            for channel in channels:
                slug = channel["slug"]
                folder = self.channel_folder(slug)
                candidates = [(int(match[2]), path) for path in folder.glob("*.mp3")
                              if (match := AUDIO.fullmatch(path.name)) and match[1] == date.strftime("%d-%m-%y")]
                draft = {k: v for k, v in channel.items() if k in Options.model_fields} | {"channel_slug": slug}
                opts = Options.model_validate(draft)
                for _, path in sorted(candidates):
                    sid = uuid4().hex
                    destination = self.store.folder(sid)
                    try:
                        if path.resolve().parent != folder.resolve() or path.is_symlink():
                            raise ValueError("Audio must be a regular file in its channel folder.")
                        with self.store.connect() as db:
                            row = db.execute("SELECT * FROM youtube_jobs WHERE slug=? AND name=?",
                                             (slug, path.name)).fetchone()
                        if row:
                            if await asyncio.to_thread(file_hash, path) != row["source_hash"]:
                                raise ValueError("Different audio already uses this name. Choose a new sequence number.")
                            existing.append(row["session_id"])
                            prior = self.store.get(row["session_id"])
                            if prior["status"] == "completed":
                                await self.deliver(prior)
                            continue
                        checksum = await asyncio.to_thread(atomic, destination / "audio.mp3",
                                                           blocks(path, self.settings.upload_limit))
                        facts = await audio_info(self.settings, destination / "audio.mp3")
                        self.watermark(slug, destination)
                        runner.admit(sid, path.name, "audio.mp3", checksum, facts, opts, (slug, path.name, checksum))
                        added.append(sid)
                    except (ValueError, OSError) as exc:
                        if destination.is_dir():
                            remove_folder(self.store.root / 'sessions', destination)
                        errors.append({"channel": slug, "filename": path.name, "message": str(exc)[:300]})
        return {"date": date.isoformat(), "queued": added, "existing": existing, "errors": errors}

    async def deliver(self, session):
        slug, filename = session["options"]["channel_slug"], session["channel_job"]
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM youtube_jobs WHERE session_id=?", (session["id"],)).fetchone()
        if row is None:
            return
        try:
            folder = self.store.folder(session["id"])
            video = folder / "video.mp4"
            sha = session["video"]["sha256"]
            channel = self.channel_folder(slug)
            output = channel / "videos"
            target = output / (filename.rsplit(".", 1)[0] + ".mp4")
            if output.resolve().parent != channel.resolve() or target.is_symlink():
                raise ValueError("The delivery folder must stay inside its channel.")
            current = await asyncio.to_thread(file_hash, target) if target.is_file() else None
            if current != sha or row["delivered_hash"] != sha:
                if current and current not in {sha, row["delivered_hash"]}:
                    raise ValueError("A different video already exists at the delivery path.")
                if not await asyncio.to_thread(matches, folder / session["audio_file"], session["audio_sha256"]):
                    raise ValueError("The retained channel audio failed verification.")
                facts = await verify_video(self.settings, video, session["duration"])
                if facts["sha256"] != sha:
                    raise ValueError("The verified video no longer matches its saved checksum.")
                if current != sha:
                    staged = target.with_name(f".{session['id']}.delivery.partial")
                    work = asyncio.create_task(asyncio.to_thread(atomic, staged, blocks(video, facts["bytes"], sha)))
                    try:
                        await asyncio.shield(work)
                        replace(staged, target)
                    except asyncio.CancelledError:
                        await asyncio.gather(work, return_exceptions=True)
                        raise
                    finally:
                        staged.unlink(missing_ok=True)
            with self.store.connect() as db:
                db.execute("UPDATE youtube_jobs SET delivered_hash=?, error=NULL WHERE session_id=?", (sha, session["id"]))
        except (ValueError, OSError, TimeoutError) as exc:
            logging.getLogger(__name__).warning("Channel delivery failed for %s: %s", session["id"], str(exc)[:300])
            with self.store.connect() as db:
                db.execute("UPDATE youtube_jobs SET error=? WHERE session_id=?", (str(exc)[:300], session["id"]))
