import asyncio
import json
import math
import os
import re
import subprocess
from pathlib import Path

AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".webm"}


async def media(settings, tool, *args, cwd=None, timeout=600):
    executable = settings.media_tool(tool)
    if not executable:
        raise ValueError(f"{tool} was not found. Install FFmpeg or set FFMPEG_BIN_DIR.")
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = await asyncio.create_subprocess_exec(
        executable, *map(str, args), cwd=cwd, creationflags=flags,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except (asyncio.CancelledError, TimeoutError):
        if proc.returncode is None:
            proc.kill()
            await proc.communicate()
        raise
    if proc.returncode != 0:
        reason = err.decode(errors="replace").strip().splitlines()
        raise ValueError(f"{tool} could not process the media. {' '.join(reason[-2:])[:350]}")
    return out.decode(errors="replace"), err.decode(errors="replace")


async def probe(settings, path):
    out, _ = await media(settings, "ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe",
                         "-show_streams", "-show_format", "-of", "json", path, timeout=30)
    return json.loads(out)


async def audio_info(settings, path):
    facts = await probe(settings, path)
    stream = next((s for s in facts.get("streams", []) if s.get("codec_type") == "audio"), {})
    try:
        duration = float(stream.get("duration") or facts["format"]["duration"])
        rate = int(stream["sample_rate"])
        if not math.isfinite(duration) or not 0.04 <= duration <= settings.max_audio_seconds or rate < 1:
            raise ValueError
    except (ValueError, TypeError, KeyError):
        raise ValueError(f"Choose a readable audio file between 0.04 seconds and {settings.max_audio_seconds // 60} minutes.") from None
    return {"duration": duration, "sample_rate": rate}


def chunk_edges(duration, pauses):
    edges = [0.0]
    while duration - edges[-1] > 300.0:
        start = edges[-1]
        upper = min(start + 300, duration - 120)
        goal = min(upper, start + 240)
        candidates = [point for point in pauses if start + 120 <= point <= upper]
        edges.append(round(min(candidates, key=lambda p: abs(p - goal)) if candidates else goal, 3))
    return [*edges, duration]


async def audio_chunks(settings, audio: Path, duration, folder: Path):
    edges = [0, duration]
    if duration > 600:
        _, log = await media(settings, "ffmpeg", "-nostdin", "-hide_banner", "-vn",
                             "-protocol_whitelist", "file,pipe", "-i", audio, "-map", "0:a:0",
                             "-af", "silencedetect=noise=-34dB:d=0.30", "-f", "null", "-",
                             timeout=max(90, duration / 4))
        pauses = [float(end) - float(length) / 2 for end, length in re.findall(
            r"silence_end:\s*([\d.]+)\s*\|\s*silence_duration:\s*([\d.]+)", log)]
        edges = chunk_edges(duration, pauses)
    for index, (start, end) in enumerate(zip(edges, edges[1:])):
        path = folder / f"{index:03}.flac"
        await media(settings, "ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y",
                    "-ss", f"{start:.6f}", "-protocol_whitelist", "file,pipe", "-i", audio,
                    "-t", f"{end-start:.6f}", "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-sample_fmt", "s16", "-c:a", "flac",
                    path, timeout=90)
        yield path, start, end
