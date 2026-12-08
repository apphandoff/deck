"""Verify an already running local Deck production server."""

from html.parser import HTMLParser

import httpx


class EntryPoint(HTMLParser):
    script = ""

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.script = dict(attrs).get("src", self.script)


def main():
    with httpx.Client(base_url="http://127.0.0.1:8000", timeout=5, trust_env=False) as client:
        health = client.get("/api/health").raise_for_status().json()
        assert health["ffmpeg"] and "groq_key_count" in health and "codex" in health
        catalog = client.get("/api/genres").raise_for_status().json()
        assert {"cinematic-storyboard", "education", "stick-figure"} <= {row["id"] for row in catalog["genres"]}
        entry = EntryPoint()
        entry.feed(client.get("/").raise_for_status().text)
        assert entry.script.startswith("/assets/")
        script = client.get(entry.script).raise_for_status()
        assert script.content and "javascript" in script.headers["content-type"]
    print("Loopback API and built UI verified")


if __name__ == "__main__":
    main()
