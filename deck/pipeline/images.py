import asyncio
import io
from itertools import islice

from PIL import Image, ImageDraw

from ..models import Contract
from ..providers.codex import IMAGE_MODEL
from ..store import atomic, digest, matches, read, save
from .compile import HEIGHT, WIDTH
from .plan import strict_schema


class InvalidImage(ValueError):
    pass


class Flag(Contract):
    index: int
    reason: str


class Findings(Contract):
    defects: list[Flag]


def normalized(raw, partial=False):
    try:
        with Image.open(io.BytesIO(raw)) as img:
            width, height = img.size
            if width * height > 36_000_000:
                raise InvalidImage("Sunburst returned an unusually large image.")
            if abs(width / height - 16 / 9) > 0.04:
                raise InvalidImage(f"Sunburst returned {width}×{height}. Deck requires 16:9.")
            size = (384, 216) if partial else (WIDTH, HEIGHT)
            result = img.convert("RGB").resize(size, Image.Resampling.LANCZOS)
            with io.BytesIO() as output:
                result.save(output, "JPEG" if partial else "PNG", quality=82, compress_level=3)
                return output.getvalue()
    except (OSError, Image.DecompressionBombError) as exc:
        raise InvalidImage("Sunburst returned unreadable image bytes.") from exc


async def worker_pool(items, limit, callback):
    iterator = iter(items)

    async def worker():
        for item in iterator:
            await callback(item)

    async with asyncio.TaskGroup() as group:
        for _ in range(min(limit, len(items))):
            group.create_task(worker())


def contact_sheet(folder, indexes):
    width, height = 384, 216
    sheet = Image.new("RGB", (width * 3, (height + 24) * ((len(indexes)+2)//3)), "#14171f")
    labels = ImageDraw.Draw(sheet)
    for slot, index in enumerate(indexes):
        x, y = slot % 3 * width, slot // 3 * (height + 24)
        with Image.open(folder / "frames" / f"{index:03}.png") as source:
            sheet.paste(source.resize((width, height), Image.Resampling.LANCZOS), (x, y))
        labels.text((x + 10, y + height + 5), f"Frame {index}", fill="#ffffff")
    with io.BytesIO() as output:
        sheet.save(output, "JPEG", quality=92)
        return output.getvalue()


class Images:
    def __init__(self, codex, store, session, plan):
        self.codex, self.store, self.session, self.plan = codex, store, session, plan
        self.sid = session["id"]
        self.folder = store.folder(self.sid)
        self.genre = session["genre"]
        self.config = self.genre["config"]
        self.workers = session["options"]["image_workers"]
        self.refs = {}
        self.records = store.frames(self.sid)
        self.qa_path = self.folder / ".qa.json"
        self.qa_key = digest(["deck-vision-v1", plan.model_dump(), self.genre["fingerprint"]])
        qa = read(self.qa_path) or {}
        self.qa = qa if qa.get("key") == self.qa_key else {"key": self.qa_key, "changes": {}, "verified": None}
        self.overrides = session.get("overrides", {})

    async def generate(self, prompt, refs, key, preview=None):
        for attempt in range(3):
            correction = "\nReturn 16:9 at 1536×864 exactly, with no matte." if attempt else ""
            raw = await self.codex.image(prompt + correction, self.config["image_quality"], refs,
                                         digest([key, attempt]), preview)
            try:
                return await asyncio.to_thread(normalized, raw)
            except InvalidImage:
                if attempt == 2:
                    raise

    async def reference_sheets(self, report, generate=True, required=None):
        if not self.config["continuity"]:
            return
        referenced = {entity for frame in self.plan.frames for entity in frame.entity_ids} if required is None else set(required)
        active = [e for e in self.plan.entities if e.id in referenced]
        count = 0

        async def sheet(entity):
            nonlocal count
            folder = self.folder / "refs"
            path = folder / f"{entity.id}.png"
            meta = folder / f".{entity.id}.json"
            current = read(meta) or {}
            key = digest(["reference-v1", IMAGE_MODEL, self.sid, entity.model_dump(), self.genre["fingerprint"]])
            if current.get("key") != key or not await asyncio.to_thread(matches, path, current.get("sha256")):
                if not generate:
                    raise ValueError(f"The reference sheet for {entity.name} is missing or changed.")
                prompt = (f"Create one 16:9 continuity reference sheet for the {entity.type} {entity.name}. "
                          f"Canonical appearance: {entity.description}. Show useful angles or persistent landmarks "
                          f"with clear lighting and forms. Omit titles, letters, and branding.\n{self.genre['grammar']}")
                raw = await self.generate(prompt, [], key)
                current = {"key": key, "sha256": digest(raw)}
                save(meta, current)
                atomic(path, raw)
            self.refs[entity.id] = (path, current["sha256"])
            count += 1
            report(f"{count} of {len(active)} reference sheets ready")

        await worker_pool(active, self.workers, sheet)

    def effective(self, frame):
        manual = self.overrides.get(str(frame.index))
        qa = self.qa["changes"].get(str(frame.index), {})
        return (manual or {}).get("prompt", frame.image_prompt), manual or qa

    async def frame(self, frame):
        index = frame.index
        path = self.folder / "frames" / f"{index:03}.png"
        preview_path = self.folder / "previews" / f"{index:03}.jpg"
        meta_path = self.folder / "frames" / f".{index:03}.json"
        prompt, change = self.effective(frame)
        refs = [self.refs[key] for key in frame.entity_ids]
        context = (f"Render one clean 16:9 frame at 1536×864. Text policy: {self.config['text_policy']}. "
                   f"Follow the setting and identity from the attached sheets, when present. "
                   f"\nSTYLE\n{self.genre['grammar']}\nBEAT\n{frame.scene_beat}\nIMAGE\n{prompt}")
        if change.get("note"):
            context += f"\nCorrect this visible defect while preserving the same beat: {change['note']}"
        request = digest(["frame-v1", IMAGE_MODEL, self.sid, index, context, self.config["image_quality"],
                          change, [sha for _, sha in refs]])
        record = self.records.get(index, {})
        if record.get("prompt_hash") == request and await asyncio.to_thread(matches, path, record["file_sha256"]):
            return
        # The intent sidecar bridges an interruption between the PNG rename and SQLite commit.
        intent = read(meta_path) or {}
        if intent.get("prompt_hash") == request and await asyncio.to_thread(matches, path, intent.get("file_sha256")):
            sha = intent["file_sha256"]
        else:
            async def preview(raw):
                try:
                    preview_bytes = await asyncio.to_thread(normalized, raw, True)
                except InvalidImage:
                    return
                version = atomic(preview_path, preview_bytes)
                self.store.emit(self.sid, "frame_preview", index=index, sha256=version)

            references = await asyncio.to_thread(lambda: [ref.read_bytes() for ref, _ in refs])
            raw = await self.generate(context, references, request, preview)
            sha = digest(raw)
            save(meta_path, {"prompt_hash": request, "file_sha256": sha})
            atomic(path, raw)
        self.store.frame(self.sid, index, request, sha)
        self.records[index] = {"idx": index, "prompt_hash": request, "file_sha256": sha}

    async def all_frames(self, report):
        count, total = 0, len(self.plan.frames)

        async def work(frame):
            nonlocal count
            await self.frame(frame)
            count += 1
            report(f"{count} of {total} ready")

        await worker_pool(self.plan.frames, self.workers, work)

    async def verify(self, report):
        total = len(self.plan.frames)
        indexes = {frame.index: frame for frame in self.plan.frames}
        batches = iter(indexes)
        verified = self.qa["verified"] or {}
        passed, unresolved = 0, []
        while batch := list(islice(batches, 6)):
            batch_id = str(batch[0])
            signature = digest([self.records[i]["file_sha256"] for i in batch])
            cached = verified.get(batch_id, {})
            if cached.get("signature") == signature:
                unresolved.extend(cached["unresolved"])
                passed += len(batch) - len(cached["unresolved"])
                continue
            defects = []
            for check in range(3):
                sheet = await asyncio.to_thread(contact_sheet, self.folder, batch)
                context = "\n".join(f"{i}: {indexes[i].scene_beat}; {self.effective(indexes[i])[0][:450]}" for i in batch)
                raw = await self.codex.structured(
                    "Inspect this labeled 16:9 contact sheet as a visual QA gate. Report only hard defects: "
                    "blank/broken images, obviously garbled intended text, severe continuity breaks or an objective "
                    "mismatch with the described beat. Ignore minor taste differences. Return the printed indexes "
                    f"and actionable reasons. Genre text policy: {self.config['text_policy']}.\n{context}",
                    strict_schema(Findings), "low", [sheet])
                defects = {flag.index: flag.reason[:450] for flag in Findings.model_validate(raw).defects
                           if flag.index in batch}
                attempts = self.qa["changes"]
                eligible = [i for i in defects if str(i) not in self.overrides and attempts.get(str(i), {}).get("round", 0) < 2]
                if not eligible or check == 2:
                    break
                for index in eligible:
                    number = attempts.get(str(index), {}).get("round", 0) + 1
                    attempts[str(index)] = {"round": number, "note": defects[index]}
                save(self.qa_path, self.qa)
                for index in eligible:
                    self.store.emit(self.sid, "qa_reroll", index=index, attempt=attempts[str(index)]["round"], reason=defects[index])
                await worker_pool([indexes[i] for i in eligible], self.workers, self.frame)
            remaining = list(defects)
            unresolved.extend(remaining)
            passed += len(batch) - len(remaining)
            verified[batch_id] = {"signature": digest([self.records[i]["file_sha256"] for i in batch]), "unresolved": remaining}
            self.qa["verified"] = verified
            save(self.qa_path, self.qa)
            report(f"{passed} of {total} checked and passed")
        rerolls = len(self.qa["changes"])
        tail = f" · {len(unresolved)} flagged for review" if unresolved else ""
        report(f"{passed} passed · {rerolls} auto-rerolled{tail}")
        return unresolved

    async def checked_hashes(self):
        hashes = {}
        for frame in self.plan.frames:
            record = self.records.get(frame.index, {})
            path = self.folder / "frames" / f"{frame.index:03}.png"
            if not await asyncio.to_thread(matches, path, record.get("file_sha256")):
                raise ValueError(f"Frame {frame.index} is missing or changed. Retry the full session.")
            hashes[frame.index] = record["file_sha256"]
        return hashes
