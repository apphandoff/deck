import io
import math
import struct
import wave

import httpx
import pytest
from PIL import Image

from deck.api import create_app
from deck.config import Settings

GENRE = """---
id: fixture
name: Fixture Style
description: A fourth data-only style for an offline test.
accent_color: "#777777"
cadence: {target_sec: 0.6, min_sec: 0.35, max_sec: 0.8}
continuity: true
text_policy: none
default_transition: dissolve
image_quality: high
---
Use spare ink lines and natural light. FEATURE FIXTURE GRAMMAR
"""


def png(color, size=(320, 180)):
    output = io.BytesIO()
    Image.new("RGB", size, color).save(output, "PNG")
    return output.getvalue()


def recording(duration=1.8):
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(b"".join(struct.pack("<h", int(7000 * math.sin(i * 0.09))) for i in range(int(16000*duration))))
    return output.getvalue()


class FakeGroq:
    count = 2

    async def transcribe(self, path, language):
        assert path.suffix == ".flac"
        result = [{"start": i * 0.6, "end": (i+1) * 0.6, "text": f"Narration beat {i+1}"} for i in range(3)]
        self.language = language
        self.calls += 1
        return result

    def __init__(self):
        self.calls = 0


class FakeCodex:
    def __init__(self):
        self.calls = []
        self.qa_calls = 0
        self.fail_frame = None
        self.plans = 0
        self.first_bad_ratio = False
        self.parallel = 0
        self.high_water = 0

    def status(self):
        return {"authenticated": True, "status": "connected", "login": {}}

    async def close(self):
        pass

    async def structured(self, prompt, schema, effort, images=()):
        if schema["title"] == "Findings":
            assert len(images) == 1 and b"\xff\xd8" == images[0][:2]
            self.qa_calls += 1
            return {"defects": [{"index": 2, "reason": "Blank corner"}] if self.qa_calls == 1 else []}
        assert "FEATURE FIXTURE GRAMMAR" in prompt and "Narration beat" in prompt
        self.plans += 1
        return {"title": "Offline story", "entities": [
            {"id": "tree", "name": "Tree", "type": "prop", "description": "Oak with a split trunk"}],
            "frames": [{"index": i+1, "start": i * 0.6, "end": (i+1) * 0.6, "spoken_text": "",
                        "scene_beat": f"Scene {i+1}", "image_prompt": f"Scene {i+1} and a tree",
                        "entity_ids": ["tree"], "transition": ["cut", "dissolve", "camera_push"][i]}
                       for i in range(3)]}

    async def image(self, prompt, quality, refs, key, preview=None):
        import asyncio
        self.calls.append((prompt, key))
        if "continuity reference sheet" in prompt:
            return png("#8dbe9a")
        assert len(refs) == 1
        self.parallel += 1
        self.high_water = max(self.high_water, self.parallel)
        try:
            await asyncio.sleep(0.05)
            if self.fail_frame and f"Scene {self.fail_frame}" in prompt:
                await asyncio.sleep(0.18)
                raise ValueError("Intentional worker failure")
            raw = png((min(len(self.calls) * 16, 250), len(self.calls) * 11 % 256, 65))
            if preview:
                await preview(raw)
            if self.first_bad_ratio:
                self.first_bad_ratio = False
                return png("#8fa155", (320, 200))
            return raw
        finally:
            self.parallel -= 1


@pytest.fixture
def setup_project(tmp_path):
    (tmp_path / "genres").mkdir()
    (tmp_path / "genres" / "fixture.md").write_text(GENRE, encoding="utf-8")
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    assert settings.media_tool("ffmpeg") and settings.media_tool("ffprobe"), "Install FFmpeg to run Deck's integration tests"
    return settings


def setup_app(settings, codex, groq):
    return create_app(settings, lambda *_: codex, lambda *_: groq)


async def client_for(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000")
