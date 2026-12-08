import asyncio
import json
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from uuid import uuid4

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .config import ROOT, Settings
from .genres import discover
from .models import Batch, Channel, Options, Reroll
from .pipeline.audio import AUDIO_EXTENSIONS, audio_info, media
from .pipeline.runner import Runner
from .providers.codex import Codex, ProviderError
from .providers.groq import Groq
from .store import ACTIVE, Store, atomic, process_lock, read, remove_folder
from .youtube import Youtube

ORIGINS = {f"http://{host}:{port}" for host in ("localhost", "127.0.0.1") for port in (8000, 5173)}
ARTIFACT = re.compile(r"(?:(?:frames/\d{3,}\.png)|(?:previews/\d{3,}\.jpg)|(?:refs/[a-z0-9-]+\.png)|plan\.json|transcript\.json|video\.mp4)")


def filename_for(upload):
    name = Path((upload.filename or "").replace("\\", "/")).name
    if not name or len(name) > 240 or Path(name).suffix.lower() not in AUDIO_EXTENSIONS:
        raise ValueError("Choose a supported audio file, such as MP3, WAV, M4A or FLAC.")
    return name


def upload_blocks(source, limit):
    count = 0
    while chunk := source.read(1024**2):
        count += len(chunk)
        if count > limit:
            raise ValueError("The audio file exceeds the configured upload limit.")
        yield chunk


def create_app(settings=None, codex_factory=Codex, groq_factory=Groq):
    if settings is None:
        load_dotenv(ROOT / ".env")
        settings = Settings()
    store = Store(settings.data)
    youtube = Youtube(settings, store)

    @asynccontextmanager
    async def lifespan(app):
        with process_lock(settings.data / "runner.lock"):
            async with httpx.AsyncClient(timeout=90, limits=httpx.Limits(max_connections=70), trust_env=False) as client:
                codex, groq = codex_factory(settings, client), groq_factory(client)
                app.state.runner = Runner(settings, store, codex, groq, youtube.deliver)

                async def executable(name):
                    try:
                        await media(settings, name, "-version", timeout=5)
                        return True
                    except (ValueError, OSError, TimeoutError):
                        return False

                app.state.ffmpeg = all(await asyncio.gather(executable("ffmpeg"), executable("ffprobe")))
                try:
                    await app.state.runner.restore()
                    yield
                finally:
                    await app.state.runner.close()
                    await codex.close()

    app = FastAPI(title="Deck", version="1.0.0", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.middleware("http")
    async def local_requests(request, call_next):
        if request.method in {"POST", "DELETE", "PUT", "PATCH"}:
            origin = request.headers.get("origin")
            if (origin and origin not in ORIGINS) or request.headers.get("sec-fetch-site") == "cross-site":
                return JSONResponse({"detail": "Deck accepts browser changes from its local workspace."}, status_code=403)
            size = request.headers.get("content-length")
            if size and size.isdecimal() and int(size) > settings.upload_limit + 1024**2:
                return JSONResponse({"detail": "The upload is too large."}, status_code=413)
        return await call_next(request)

    def runner():
        return app.state.runner

    def session(sid):
        row = store.get(sid) if re.fullmatch(r"[a-f0-9]{32}", sid) else None
        if not row:
            raise HTTPException(404, "Session not found.")
        return row

    def url(row, path, sha=None):
        return f"/api/sessions/{row['id']}/files/{path}" + (f"?v={sha[:16]}" if sha else "")

    def project(row, detail=False):
        value = {key: row.get(key) for key in ("id", "status", "filename", "title", "duration", "sample_rate",
                                               "created_at", "updated_at", "frame_count", "error", "qa_issues", "reroll")}
        value.update(genre=row["genre"]["config"], channel_slug=row["options"]["channel_slug"])
        video = row.get("video")
        value["video_url"] = url(row, "video.mp4", video["sha256"]) if video else None
        if cover := store.cover(row["id"]):
            value["cover_url"] = url(row, "frames/001.png", cover)
        if detail:
            ready = store.frames(row["id"])
            folder = store.folder(row["id"])
            plan = read(folder / "plan.json") or {}
            value.update(steps=row["steps"], vision_qa=row["options"]["vision_qa"], frames=[], event_cursor=store.event_cursor(row["id"]))
            for frame in plan.get("frames", []):
                idx = frame["index"]
                record = ready.get(idx)
                override = row.get("overrides", {}).get(str(idx), {})
                value["frames"].append({**frame, "image_prompt": override.get("prompt", frame["image_prompt"]),
                                        "url": url(row, f"frames/{idx:03}.png", record["file_sha256"]) if record else None})
            for artifact in ("plan", "transcript"):
                if (folder / f"{artifact}.json").is_file():
                    value[f"{artifact}_url"] = url(row, f"{artifact}.json")
        return value

    @app.exception_handler(RequestValidationError)
    @app.exception_handler(ValidationError)
    async def validation_error(_request, exc):
        return JSONResponse({"detail": [{"loc": item["loc"], "msg": item["msg"]} for item in exc.errors()]}, status_code=422)

    @app.exception_handler(ProviderError)
    async def provider_error(_request, exc):
        return JSONResponse({"detail": str(exc), "code": exc.code}, status_code=503)

    @app.exception_handler(ValueError)
    async def value_error(_request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.get("/api/health")
    async def health():
        auth = runner().codex.status()
        count = runner().groq.count
        return {"status": "ready" if app.state.ffmpeg and auth["authenticated"] and count else "setup",
                "ffmpeg": app.state.ffmpeg, "codex": {k: auth[k] for k in ("authenticated", "status")},
                "groq_key_count": count, "active_sessions": store.active_count(),
                "image_workers": settings.image_workers, "max_concurrent_sessions": settings.max_concurrent_sessions,
                "vision_qa": settings.vision_qa}

    @app.get("/api/genres")
    async def genres():
        installed, errors = discover(settings.root / "genres")
        return {"genres": [g.config.model_dump() for g in installed.values()], "errors": errors}

    @app.get("/api/sessions")
    async def sessions(status: str | None = None, genre: str | None = None):
        return {"sessions": [project(row) for row in store.sessions()
                             if (not genre or row["options"]["genre_id"] == genre)
                             and (not status or (row["status"] in ACTIVE if status == "active" else row["status"] == status))]}

    @app.post("/api/sessions", status_code=202)
    async def create(
        audio: Annotated[UploadFile, File()], genre_id: Annotated[str, Form()],
        language: Annotated[str, Form()] = "en", transition: Annotated[str | None, Form()] = None,
        reasoning_effort: Annotated[str, Form()] = "low", image_workers: Annotated[int | None, Form()] = None,
        vision_qa: Annotated[bool | None, Form()] = None, custom_note: Annotated[str, Form()] = "",
        channel_slug: Annotated[str | None, Form()] = None,
    ):
        options = Options(genre_id=genre_id, language=language, transition=transition or None,
                          reasoning_effort=reasoning_effort, image_workers=image_workers, vision_qa=vision_qa,
                          custom_note=custom_note, channel_slug=channel_slug)
        runner().genre(genre_id)
        filename = filename_for(audio)
        sid = uuid4().hex
        folder = store.folder(sid)
        path = folder / ("audio" + Path(filename).suffix.lower())
        try:
            checksum = await asyncio.to_thread(atomic, path, upload_blocks(audio.file, settings.upload_limit))
            info = await audio_info(settings, path)
            youtube.watermark(channel_slug, folder)
            runner().admit(sid, filename, path.name, checksum, info, options)
        except (ValueError, OSError, TimeoutError):
            if folder.exists():
                await asyncio.to_thread(remove_folder, store.root / 'sessions', folder)
            raise
        return project(session(sid), True)

    @app.get("/api/sessions/{sid}")
    async def detail(sid: str):
        return project(session(sid), True)

    @app.get("/api/sessions/{sid}/events")
    async def events(sid: str, request: Request, after: int = 0):
        session(sid)
        cursor = request.headers.get("last-event-id", "")
        after = int(cursor) if cursor.isdecimal() and len(cursor) < 19 else max(0, min(after, 2**63-1))

        async def stream():
            nonlocal after
            idle = 0
            while not await request.is_disconnected():
                items = store.events(sid, after)
                for after, kind, data in items:
                    if kind == "frame_preview":
                        data["url"] = url({"id": sid}, f"previews/{data['index']:03}.jpg", data["sha256"])
                    yield f"id: {after}\nevent: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                if len(items) == 200:
                    continue
                if store.get(sid) is None:
                    return
                if items:
                    idle = 0
                else:
                    idle += 1
                    if idle % 25 == 0:
                        yield ": keepalive\n\n"
                await asyncio.sleep(0.4)
        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.post("/api/sessions/{sid}/cancel")
    async def cancel(sid: str):
        await runner().cancel(session(sid))
        return project(session(sid))

    @app.post("/api/sessions/{sid}/retry", status_code=202)
    async def retry(sid: str):
        runner().retry(session(sid))
        return project(session(sid))

    @app.delete("/api/sessions/{sid}", status_code=204)
    async def delete(sid: str):
        await runner().delete(session(sid))

    @app.post("/api/sessions/{sid}/frames/{index}/reroll", status_code=202)
    async def reroll(sid: str, index: int, body: Reroll | None = None):
        try:
            runner().reroll(session(sid), index, body.image_prompt if body else None)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None
        return project(session(sid), True)

    @app.get("/api/sessions/{sid}/files/{artifact:path}")
    async def files(sid: str, artifact: str, download: bool = False):
        row = session(sid)
        if not ARTIFACT.fullmatch(artifact):
            raise HTTPException(404, "Artifact not found.")
        root = store.folder(sid).resolve()
        target = (root / artifact).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            raise HTTPException(404, "Artifact not found.")
        name = f"{row['title'][:100]}.mp4" if artifact == "video.mp4" else target.name
        return FileResponse(target, filename=name if download else None,
                            headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"})

    @app.get("/api/youtube/channels")
    async def channels():
        return youtube.channels()

    @app.post("/api/youtube/channels", status_code=201)
    async def add_channel(body: Channel):
        return youtube.save_channel(body, runner())

    @app.post("/api/youtube/run", status_code=202)
    async def run_batch(body: Batch | None = None):
        return await youtube.run_batch(body or Batch(), runner())

    @app.get("/api/youtube/jobs")
    async def channel_jobs(today: bool = False):
        return {"jobs": youtube.jobs(today)}

    @app.get("/api/auth/status")
    async def auth(metadata: bool = False):
        provider = runner().codex
        return provider.status() | (await provider.account_metadata() if metadata else {})

    @app.post("/api/auth/login", status_code=202)
    async def login():
        return await runner().codex.login()

    @app.post("/api/auth/logout")
    async def logout():
        await runner().codex.logout()
        return runner().codex.status()

    dist = settings.root / "web" / "dist"
    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/", include_in_schema=False)
    async def frontend():
        index = dist / "index.html"
        if not index.is_file():
            return JSONResponse({"detail": "Build the frontend with npm run build in web/."}, status_code=503)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app
