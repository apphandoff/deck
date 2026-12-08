import asyncio
import os
import re
import time
from collections import deque
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

from .codex import ProviderError

BASE = "https://api.groq.com/openai/v1"
MODEL = "whisper-large-v3-turbo"
FILE_LIMIT = 25_000_000


def keys_from_env():
    keys = re.split(r"[\s,;]+", os.environ.get("GROQ_API_KEYS", "").strip())
    for name in sorted(os.environ):
        if re.fullmatch(r"GROQ_API_KEY(?:_?\d+)?", name):
            keys.append(os.environ[name].strip())
    return tuple(dict.fromkeys(key for key in keys if key))


def seconds(value):
    if not value:
        return 0
    try:
        return max(0, float(value))
    except ValueError:
        pass
    units = {"h": 3600, "m": 60, "s": 1, "ms": 0.001}
    pieces = re.findall(r"(\d+(?:\.\d+)?)(ms|h|m|s)", value)
    if pieces:
        return sum(float(number) * units[unit] for number, unit in pieces)
    try:
        return max(0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
    except (ValueError, TypeError):
        return 0


class Groq:
    def __init__(self, client):
        self.client = client
        self.keys = deque(keys_from_env())
        self.wait_until = {}
        self.rejected = set()

    @property
    def count(self):
        return len(self.keys)

    async def transcribe(self, path, language):
        if not self.keys:
            raise ProviderError("Add GROQ_API_KEY to .env, then restart Deck.", code="auth")
        if path.stat().st_size >= FILE_LIMIT:
            raise ProviderError("This audio chunk exceeds the Groq upload limit.", code="file_too_large")
        deadline = time.monotonic() + 120
        for _ in range(max(3, len(self.keys) * 2)):
            viable = [key for key in self.keys if key not in self.rejected]
            if not viable:
                raise ProviderError("Groq rejected all configured keys.", code="auth")
            key = min(viable, key=lambda k: max(0, self.wait_until.get(k, 0) - time.monotonic()))
            wait = self.wait_until.get(key, 0) - time.monotonic()
            if time.monotonic() + wait > deadline:
                break
            if wait > 0:
                await asyncio.sleep(wait)
            self.keys.remove(key)
            self.keys.append(key)
            try:
                with path.open("rb") as source:
                    res = await self.client.post(
                        BASE + "/audio/transcriptions", headers={"Authorization": f"Bearer {key}"},
                        files={"file": (path.name, source, "audio/flac")},
                        data={"model": MODEL, "language": language, "temperature": "0",
                              "response_format": "verbose_json", "timestamp_granularities[]": "segment"},
                        timeout=90)
            except httpx.TransportError:
                self.wait_until[key] = time.monotonic() + 2
                continue
            cooldown = max((seconds(res.headers.get(f"x-ratelimit-reset-{name}"))
                            for name in ("requests", "tokens", "audio-seconds")
                            if res.headers.get(f"x-ratelimit-remaining-{name}") == "0"), default=0)
            if res.status_code == 429:
                cooldown = max(cooldown, seconds(res.headers.get("retry-after")), 1)
                self.wait_until[key] = time.monotonic() + cooldown
                continue
            if res.status_code in {401, 403}:
                self.rejected.add(key)
                continue
            if res.status_code >= 500:
                self.wait_until[key] = time.monotonic() + 2
                continue
            if res.status_code >= 400:
                code = {404: "model_unavailable", 413: "file_too_large"}.get(res.status_code, "request")
                raise ProviderError(f"Groq transcription returned HTTP {res.status_code}.", code=code)
            self.wait_until[key] = time.monotonic() + cooldown
            try:
                result = res.json()
                if not isinstance(result["segments"], list):
                    raise TypeError
                return result["segments"]
            except (ValueError, TypeError, KeyError):
                raise ProviderError("Groq returned invalid timestamped transcription data.") from None
        raise ProviderError("Groq is rate-limited or temporarily unavailable. Retry this session shortly.", code="rate_limit")
