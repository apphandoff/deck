import asyncio
import math
import os
from pathlib import Path

from ..store import digest, file_hash, matches, read, replace, save
from .audio import media, probe

WIDTH, HEIGHT, FPS = 1536, 864, 30
EFFECTS = {"dissolve": "fade", "camera_push": "zoomin", "feathered_reveal": "smoothleft",
           "dark_dip": "custom:expr=(A*(1-P)+B*P)*(1-0.72*sin(PI*P))"}
ENCODE = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "18", "-threads", "3"]
BATCH = 16


async def verify_video(settings, path, duration):
    facts = await probe(settings, path)
    video = next((s for s in facts["streams"] if s["codec_type"] == "video"), {})
    sound = next((s for s in facts["streams"] if s["codec_type"] == "audio"), {})
    actual = float(facts["format"].get("duration", 0))
    if (video.get("width"), video.get("height"), video.get("codec_name"), video.get("pix_fmt"),
            video.get("r_frame_rate"), sound.get("codec_name")) != (WIDTH, HEIGHT, "h264", "yuv420p", "30/1", "aac"):
        raise ValueError("The compiled MP4 is missing the required H.264 1536×864/30fps or AAC stream.")
    if not math.isfinite(actual) or abs(actual - duration) > 0.25:
        raise ValueError(f"The compiled duration is {actual:.2f}s, expected {duration:.2f}s.")
    return {"duration": actual, "sha256": await asyncio.to_thread(file_hash, path), "bytes": path.stat().st_size}


def filter_graph(frames, lengths, fade, begin, end, watermark):
    use_rgb = any(f.transition == "dark_dip" for f in frames[:-1])
    color = "gbrp" if use_rgb else "yuv444p"
    inputs, filters = [], []
    for i, length in enumerate(lengths):
        extended = length + fade[i-1] // 2 + fade[i] // 2
        inputs.append(extended)
        filters.append(f"[{i}:v]fps={FPS},format={color},setsar=1,trim=end_frame={extended},setpts=PTS-STARTPTS[v{i}]")
    current, offset = "v0", 0
    for i, length in enumerate(lengths[:-1]):
        offset += length
        pad = f"join{i}"
        pair = f"[{current}][v{i+1}]"
        if fade[i]:
            effect = EFFECTS[frames[i].transition]
            command = f"xfade=transition={effect}:duration={fade[i]/FPS:.9f}:offset={(offset-fade[i]//2)/FPS:.9f}"
        else:
            # concat emits a microsecond timebase; normalize before a later xfade.
            command = f"concat=n=2:v=1:a=0,fps={FPS},settb=1/{FPS},setpts=N"
        filters.append(f"{pair}{command}[{pad}]")
        current = pad
    filters.append(f"[{current}]trim=start_frame={begin}:end_frame={end},setpts=PTS-STARTPTS[trimmed]")
    if watermark:
        filters += [f"[{len(frames)}:v]format=rgba[mark]",
                    "[trimmed][mark]overlay=x=W-w-32:y=H-h-32:eof_action=repeat[output]"]
    else:
        filters.append("[trimmed]null[output]")
    return inputs, ";".join(filters)


async def compile_video(settings, folder, session, frames, hashes, progress):
    work = folder / ".compile"
    work.mkdir(exist_ok=True)
    boundaries = [0, *[round(f.end * FPS) for f in frames[:-1]], math.ceil(session["duration"] * FPS)]
    lengths = [b-a for a, b in zip(boundaries, boundaries[1:])]
    if any(length <= 0 for length in lengths):
        raise ValueError("Every planned beat needs at least one video frame.")
    fades = [min(14, (min(lengths[i:i+2]) // 4) * 2) if frame.transition != "cut" else 0
             for i, frame in enumerate(frames[:-1])] + [0]
    source = folder / session["audio_file"]
    watermark = folder / "watermark.png"
    water_hash = await asyncio.to_thread(file_hash, watermark) if watermark.is_file() else None
    playlist = []
    for start in range(0, len(frames), BATCH):
        stop = min(len(frames), start + BATCH)
        left = start - (start > 0 and fades[start-1] > 0)
        right = stop + (stop < len(frames) and fades[stop-1] > 0)
        subset = frames[left:right]
        trim_start, trim_end = boundaries[start]-boundaries[left], boundaries[stop]-boundaries[left]
        local_fade = fades[left:right-1] + [0]
        key = digest(["deck-xfade-v3", [hashes[f.index] for f in subset],
                      [f.transition for f in subset], lengths[left:right], local_fade, trim_start, trim_end, water_hash])
        clip = work / f"{start:04}.mp4"
        manifest = clip.with_suffix(".json")
        cached = read(manifest) or {}
        if cached.get("key") != key or not await asyncio.to_thread(matches, clip, cached.get("sha256")):
            counts, graph = filter_graph(subset, lengths[left:right], local_fade, trim_start, trim_end, water_hash)
            partial = clip.with_suffix(".partial.mp4")
            args = ["-y", "-nostdin", "-v", "error", "-filter_complex_threads", "2"]
            for count, frame in zip(counts, subset):
                args += ["-loop", "1", "-framerate", str(FPS), "-t", f"{(count+1)/FPS:.8f}", "-i", f"frames/{frame.index:03}.png"]
            if water_hash:
                args += ["-i", "watermark.png"]
            try:
                await media(settings, "ffmpeg", *args, "-filter_complex", graph, "-map", "[output]", "-an",
                            *ENCODE, "-frames:v", trim_end-trim_start, partial, cwd=folder, timeout=600)
                replace(partial, clip)
                save(manifest, {"key": key, "sha256": await asyncio.to_thread(file_hash, clip)})
            finally:
                partial.unlink(missing_ok=True)
        playlist.append(f"file '{clip.name}'\n")
        progress(f"{len(playlist)} of {math.ceil(len(frames)/BATCH)} sections encoded")
    concat = work / "concat.txt"
    concat.write_text("".join(playlist), encoding="ascii")
    partial = folder / "video.partial.mp4"
    try:
        await media(settings, "ffmpeg", "-y", "-nostdin", "-v", "error", "-f", "concat", "-safe", "1", "-i", concat,
                    "-protocol_whitelist", "file,pipe", "-i", source, "-map", "0:v:0", "-map", "1:a:0",
                    "-c:v", "copy", "-af", "apad", "-c:a", "aac", "-b:a", "192k", "-t", f"{session['duration']:.9f}",
                    "-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart", partial, timeout=600)
        result = await verify_video(settings, partial, session["duration"])
        with partial.open("rb+") as stream:
            os.fsync(stream.fileno())
        replace(partial, folder / "video.mp4")
        return result
    finally:
        partial.unlink(missing_ok=True)
