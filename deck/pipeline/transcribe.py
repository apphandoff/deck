import asyncio
import math
import tempfile
from pathlib import Path

from ..models import Narration
from ..store import digest, read, save
from .audio import audio_chunks


def normalize(items, start, end):
    segments = []
    for item in items:
        try:
            a, b = float(item["start"]), float(item["end"])
            if not math.isfinite(a) or not math.isfinite(b):
                continue
            a = max(start, start + a)
            b = min(end, start + b)
            if b > a:
                segments.append(Narration(start=round(a, 3), end=round(b, 3), text=item["text"]).model_dump())
        except (ValueError, TypeError, KeyError):
            continue
    return sorted(segments, key=lambda item: (item["start"], item["end"]))


async def transcribe(settings, groq, session, folder, report):
    checkpoint = folder / "transcript.json"
    audio_hash = session["audio_sha256"]
    language = session["options"]["language"]
    key = digest(["groq-flac-v1", audio_hash, language])
    saved = read(checkpoint) or {}
    if saved.get("key") == key:
        if saved.get("complete"):
            return saved
    else:
        saved = {"key": key, "audio_sha256": audio_hash, "language": language, "chunks": {}}
    duration = session["duration"]
    with tempfile.TemporaryDirectory(prefix="transcribe-", dir=folder) as temporary:
        async for path, start, end in audio_chunks(settings, folder / session["audio_file"], duration, Path(temporary)):
            chunk = f"{start:.3f}:{end:.3f}"
            if chunk not in saved["chunks"]:
                response = await groq.transcribe(path, language)
                saved["chunks"][chunk] = normalize(response, start, end)
                await asyncio.to_thread(save, checkpoint, saved)
            report(f"{len(saved['chunks'])} chunks · {sum(map(len, saved['chunks'].values()))} segments")
    saved["segments"] = sorted((s for group in saved["chunks"].values() for s in group), key=lambda s: s["start"])
    if not saved["segments"]:
        raise ValueError("Groq found no spoken narration in this recording.")
    saved["complete"] = True
    await asyncio.to_thread(save, checkpoint, saved)
    return saved
