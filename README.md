# deck

Deck turns a narration recording into a storyboard and a 16:9 MP4. The workspace, checkpoints, frames, and finished videos live on your machine. Groq transcribes audio, and a ChatGPT subscription supplies the planner, image renderer, and optional vision review.

## Start on Windows

Install Python 3.11+, Node.js 20.19+ or 22.12+, FFmpeg with libx264, and a Codex installation with ChatGPT sign-in. Run **Start Deck.cmd** to install the local dependencies on first launch and open the workspace. Add your Groq keys to a project-local .env using .env.example as a template, then restart Deck. Provider status at the top right shows whether Deck can find the local dependencies and credentials.

The manual setup uses the same local environment.

~~~powershell
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[test]"
npm.cmd --prefix web ci
npm.cmd --prefix web run build
.venv\Scripts\python.exe -m deck
~~~

Open [Deck on localhost](http://127.0.0.1:8000). For frontend development, keep Python running and run npm --prefix web run dev for the proxy on port 5173.

## Use Deck

- **flow** accepts audio and a visual style. English and Hindi transcription, transition, reasoning effort, parallel image workers, a creative note, and Vision QA are available before creation.
- **space** keeps the archive and exposes the MP4, transcript, plan, and frame inspector. Rerolling a frame keeps all other frame PNGs and re-encodes the affected video sections. Interrupted jobs resume on restart, and stopped jobs can be retried.
- **Channels** manages local profiles under youtube/&lt;slug&gt;/. Drop an MP3 named DD-MM-YY_1.mp3 (advancing the sequence for additional files) next to settings.json and run the batch. The batch date follows Asia/Kolkata. A verified MP4 appears under videos/ with the same stem. Put an optional watermark.png next to settings.json for a bottom-right overlay.
- **Genres** load from genres/*.md on request. Copy a genre file, change its filename and frontmatter id together, and write its visual grammar. Sessions retain a snapshot for consistent resume if the genre is edited later.

Deck stores local data under .deck/ by default. Back up that directory and the youtube/ folders to retain projects and channel deliveries. Keep .env and the Codex credential file local. DECK_OPENAI_AUTH_FILE can point Deck to an existing Codex grant. Codex-owned refresh and sign-in require the file to be named auth.json.

## Verify locally

Build the frontend, then run .venv\Scripts\python.exe -m pytest -q. Tests simulate provider responses and run the actual media pipeline against local FFmpeg. Provider access and usage limits depend on the signed-in account. Groq multipart uploads use its [speech-to-text API contract](https://console.groq.com/docs/speech-to-text).
