import asyncio
import shutil

from deck.config import ROOT
from deck.store import Store, file_hash

from conftest import FakeCodex, FakeGroq, client_for, recording, setup_app


async def upload(client, qa=False):
    response = await client.post("/api/sessions", files={"audio": ("narrator.wav", recording(), "audio/wav")},
                                 data={"genre_id": "fixture", "language": "hi",
                                       "vision_qa": str(qa).lower(), "image_workers": "3"})
    assert response.status_code == 202, response.text
    return response.json()["id"]


async def wait_session(client, sid, expected):
    async with asyncio.timeout(40):
        while True:
            response = await client.get(f"/api/sessions/{sid}")
            assert response.status_code == 200
            row = response.json()
            if row["status"] in {"completed", "failed", "cancelled"}:
                assert row["status"] == expected, row["error"]
                return row
            await asyncio.sleep(0.06)


async def test_endpoint_pipeline_and_single_frame_reroll(setup_project, monkeypatch):
    monkeypatch.setattr("deck.pipeline.compile.BATCH", 2)
    codex, groq = FakeCodex(), FakeGroq()
    codex.first_bad_ratio = True
    app = setup_app(setup_project, codex, groq)
    async with app.router.lifespan_context(app), await client_for(app) as c:
        health = (await c.get("/api/health")).json()
        assert health["ffmpeg"] and health["status"] == "ready"
        assert (await c.get("/api/genres")).json()["genres"][0]["id"] == "fixture"
        bad = await c.post("/api/youtube/run", headers={"Origin": "https://example.org"})
        assert bad.status_code == 403
        sid = await upload(c, qa=True)
        row = await wait_session(c, sid, "completed")
        assert row["title"] == "Offline story"
        assert row["frames"][0]["spoken_text"].startswith("Narration beat")
        assert groq.language == "hi" and groq.calls == 1 and codex.plans == 1
        assert codex.high_water >= 2 and codex.qa_calls == 2
        assert len(codex.calls) == 6  # reference, 3 frames, ratio retry, QA repair
        assert row["qa_issues"] == []
        video = await c.get(row["video_url"], headers={"Range": "bytes=0-63"})
        assert video.status_code == 206 and b"ftyp" in video.content and len(video.content) == 64
        assert (await c.get(f"/api/sessions/{sid}/files/.qa.json")).status_code == 404
        store = Store(setup_project.data)
        folder = store.folder(sid)
        before = {f.name: (file_hash(f), f.stat().st_mtime_ns) for f in (folder / "frames").glob("*.png")}
        assert "qa_reroll" in {kind for _, kind, _ in store.events(sid, 0)}
        response = await c.post(f"/api/sessions/{sid}/frames/2/reroll", json={"image_prompt": "An updated oak scene"})
        assert response.status_code == 202, response.text
        updated = await wait_session(c, sid, "completed")
        assert len(codex.calls) == 7 and "An updated oak scene" in codex.calls[-1][0]
        assert updated["video_url"] != row["video_url"] and updated["frames"][1]["image_prompt"] == "An updated oak scene"
        after = {f.name: (file_hash(f), f.stat().st_mtime_ns) for f in (folder / "frames").glob("*.png")}
        assert before["001.png"] == after["001.png"] and before["003.png"] == after["003.png"]
        assert before["002.png"] != after["002.png"]


async def test_restart_reuses_frames_and_recovers_the_rename_sqlite_gap(setup_project, monkeypatch):
    codex, groq = FakeCodex(), FakeGroq()
    original = Store.frame

    def interrupted(self, sid, index, request, sha):
        if index == 2:
            raise ValueError("Simulated crash after PNG rename")
        return original(self, sid, index, request, sha)

    monkeypatch.setattr(Store, "frame", interrupted)
    app = setup_app(setup_project, codex, groq)
    async with app.router.lifespan_context(app), await client_for(app) as c:
        sid = await upload(c)
        await wait_session(c, sid, "failed")
    store = Store(setup_project.data)
    assert (store.folder(sid) / "frames/002.png").exists() and 2 not in store.frames(sid)
    before = file_hash(store.folder(sid) / "frames/002.png")
    store.update(sid, "running", error=None)
    codex.calls.clear()
    monkeypatch.setattr(Store, "frame", original)
    app = setup_app(setup_project, codex, groq)
    async with app.router.lifespan_context(app), await client_for(app) as c:
        await wait_session(c, sid, "completed")
        assert all("Scene 2" not in prompt for prompt, key in codex.calls)
        assert file_hash(store.folder(sid) / "frames/002.png") == before
        assert groq.calls == 1 and codex.plans == 1


async def test_local_channel_deduplicates_and_delivers(setup_project):
    codex, groq = FakeCodex(), FakeGroq()
    app = setup_app(setup_project, codex, groq)
    async with app.router.lifespan_context(app), await client_for(app) as c:
        profile = await c.post("/api/youtube/channels", json={"slug": "studio", "name": "Studio",
                                                              "genre_id": "fixture", "vision_qa": False})
        assert profile.status_code == 201, profile.text
        queue = setup_project.root / "youtube/studio"
        # Generate a true MP3 so the test exercises the local intake protocol.
        wav = setup_project.root / "input.wav"
        wav.write_bytes(recording())
        from deck.pipeline.audio import media
        from conftest import png
        (queue / "watermark.png").write_bytes(png("#f39859"))
        named = queue / "06-01-26_1.mp3"
        await media(setup_project, "ffmpeg", "-y", "-loglevel", "error", "-i", wav, named)
        started = await c.post("/api/youtube/run", json={"date": "2026-01-06"})
        assert started.status_code == 202, started.text
        sid = started.json()["queued"][0]
        row = await wait_session(c, sid, "completed")
        async with asyncio.timeout(10):
            while not (await c.get("/api/youtube/jobs")).json()["jobs"][0]["delivered"]:
                await asyncio.sleep(.05)
        target = queue / "videos" / "06-01-26_1.mp4"
        assert target.is_file() and file_hash(target) == file_hash(setup_project.data / "sessions" / sid / "video.mp4")
        same = (await c.post("/api/youtube/run", json={"date": "2026-01-06"})).json()
        assert same["existing"] == [sid] and not same["queued"]
        assert row["channel_slug"] == "studio"


async def test_static_app_serves_assets_and_reports_missing_build(setup_project):
    codex, groq = FakeCodex(), FakeGroq()
    app = setup_app(setup_project, codex, groq)
    async with app.router.lifespan_context(app), await client_for(app) as c:
        assert (await c.get("/")).status_code == 503
    build = ROOT / "web/dist"
    assert (build / "index.html").is_file(), "Run npm run build in web before the release tests"
    shutil.copytree(build, setup_project.root / "web/dist")
    app = setup_app(setup_project, codex, groq)
    async with app.router.lifespan_context(app), await client_for(app) as c:
        index = await c.get("/")
        assert index.status_code == 200 and "deck — Audio to video" in index.text
        asset = index.text.split('src="/assets/')[1].split('"')[0]
        assert (await c.get(f"/assets/{asset}")).status_code == 200



async def test_cancel_retry_and_delete(setup_project):
    class Pausable(FakeCodex):
        blocked = True
        started = asyncio.Event()

        async def image(self, prompt, *args, **kwargs):
            if self.blocked and "Scene" in prompt:
                self.started.set()
                await asyncio.Event().wait()
            return await super().image(prompt, *args, **kwargs)

    codex, groq = Pausable(), FakeGroq()
    app = setup_app(setup_project, codex, groq)
    async with app.router.lifespan_context(app), await client_for(app) as c:
        sid = await upload(c)
        await asyncio.wait_for(codex.started.wait(), 10)
        path = f"/api/sessions/{sid}"
        assert (await c.delete(path)).status_code == 400
        assert (await c.post(path + "/cancel")).json()["status"] == "cancelled"
        codex.blocked = False
        assert (await c.post(path + "/retry")).status_code == 202
        row = await wait_session(c, sid, "completed")
        assert groq.calls == 1 and codex.plans == 1
        assert (await c.delete(path)).status_code == 204
        assert (await c.get(row["video_url"])).status_code == 404
        assert not (setup_project.data / "sessions" / sid).exists()
