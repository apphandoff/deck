import base64
import json
import time

import httpx

from deck.config import Settings
from deck.providers.codex import Codex, IMAGE_MODEL, MODEL
from deck.providers.groq import Groq

from conftest import png


def stream(*events):
    return httpx.Response(200, content="".join("data: " + json.dumps(item) + "\n\n" for item in events),
                          headers={"content-type": "text/event-stream"})


async def test_codex_subscription_request_shapes_and_sse_final_item(tmp_path):
    auth = tmp_path / "auth.json"
    claims = base64.urlsafe_b64encode(json.dumps({"exp": time.time() + 3600}).encode()).decode().rstrip("=")
    auth.write_text(json.dumps({"auth_mode": "chatgpt", "tokens": {
        "access_token": "stub." + claims + ".stub", "refresh_token": "fixture", "account_id": "fixture-account"}}))
    raw = png("blue")
    encoded = base64.b64encode(raw).decode()
    calls, previews = [], []

    async def handle(request):
        calls.append(request)
        body = json.loads(request.content)
        assert request.url.host == "chatgpt.com"
        assert request.headers["ChatGPT-Account-ID"] == "fixture-account"
        assert body["store"] is False and body["stream"] is True and body["model"] == MODEL
        assert body["input"][0]["content"][0]["type"] == "input_text"
        if "tools" not in body:
            assert body["text"]["format"]["strict"] is True
            return stream({"type": "response.output_text.delta", "delta": '{"ok":true}'},
                          {"type": "response.completed", "response": {"output": []}})
        assert body["tools"] == [{"type": "image_generation", "model": IMAGE_MODEL,
                                  "quality": "high", "size": "1536x864", "partial_images": 1}]
        assert body["input"][0]["content"][1]["image_url"].startswith("data:image/png;base64,")
        assert request.headers["Idempotency-Key"] == "test-render"
        return stream({"type": "response.image_generation_call.partial_image", "partial_image_b64": encoded},
                      {"type": "response.output_item.done", "item": {"type": "image_generation_call", "result": encoded}},
                      {"type": "response.completed", "response": {"output": []}})

    async def save_preview(value):
        previews.append(value)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        provider = Codex(Settings(openai_auth_file=auth), client)
        assert provider.status()["status"] == "connected"
        assert await provider.structured("A plan", {"title": "Plan"}) == {"ok": True}
        assert await provider.image("Blue sky", "high", [raw], "test-render", save_preview) == raw
        assert len(calls) == 2 and previews == [raw]


async def test_groq_rotates_on_rate_limit_with_multipart_language(tmp_path, monkeypatch):
    monkeypatch.setattr("deck.providers.groq.keys_from_env", lambda: ("first", "second"))
    path = tmp_path / "audio.flac"
    path.write_bytes(b"fLaCfixture")
    calls = []

    async def handle(request):
        calls.append(request.headers["Authorization"])
        assert request.url.path == "/openai/v1/audio/transcriptions"
        body = await request.aread()
        for part in (b'filename="audio.flac"', b'name="language"\r\n\r\nhi', b"verbose_json", b"fLaCfixture"):
            assert part in body
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "9"})
        return httpx.Response(200, json={"segments": [{"start": 0, "end": 1, "text": "Example"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        groq = Groq(client)
        assert (await groq.transcribe(path, "hi"))[0]["text"] == "Example"
        await groq.transcribe(path, "hi")
    assert calls == ["Bearer first", "Bearer second", "Bearer second"]
