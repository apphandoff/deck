import argparse
import threading
import time
import urllib.error
import urllib.request
import webbrowser

import uvicorn


def open_when_ready():
    url = "http://127.0.0.1:8000"
    for _ in range(100):
        try:
            with urllib.request.urlopen(url + "/api/health", timeout=0.4) as response:
                if response.status == 200:
                    webbrowser.open(url)
                    return
        except (OSError, urllib.error.URLError):
            time.sleep(0.3)


def main():
    parser = argparse.ArgumentParser(description="Start the Deck audio-to-video studio.")
    parser.add_argument("--open", action="store_true", help="Open the local workspace when ready.")
    if parser.parse_args().open:
        threading.Thread(target=open_when_ready, daemon=True).start()
    uvicorn.run("deck.api:create_app", factory=True, host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
