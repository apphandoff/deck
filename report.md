# Deck v1.0 project report

**As of 8 December 2026**

Deck is a local-first studio that turns narration into a storyboard and a verified 16:9 MP4. The rebuild lives in the Deck repository. The attached features and design specs in audio2video served as the source requirements because the copies named in the objective were absent from Deck. The legacy README identified the provider, FFmpeg, storage, and channel protocols to carry forward.

## What shipped

- **Intake and transcription** — Deck probes the recording with FFprobe, records its SHA-256, and converts audio to 16 kHz mono FLAC for Groq. Recordings up to ten minutes use one request. Longer recordings use silence-aware chunks of roughly two to five minutes. The adapter discovers numbered Groq keys, rotates keys, honors rate-limit headers, and supports English and Hindi. Timestamped transcription checkpoints let interrupted work resume.
- **Planning and genres** — Luna plans from the timestamped transcript, selected visual grammar, and optional creative note. The planner enforces contiguous time ranges, cadence, and declared entities. It allows up to two targeted repairs and carries continuity across windows for recordings longer than 40 minutes. Cinematic Storyboard, Education, and Stick Figure ship as standalone Markdown genres. Additional genres load from the same folder without application code changes.
- **Images and review** — Sunburst streams previews and generates frames concurrently. Continuity genres generate entity sheets and attach the relevant sheets to frame requests. Deck rejects invalid aspect ratios and normalizes accepted images to 1536 × 864 PNG. Optional Vision QA checks contact sheets and rerolls flagged frames up to twice. Manual reroll updates one frame and recompiles the affected video sections.
- **Storage and delivery** — SQLite in WAL mode stores sessions, frame hashes, replayable events, and channel jobs. Atomic writes and frame hashes support restart recovery. FFmpeg renders H.264 at 30 fps with AAC audio, applies transitions and an optional channel watermark, then verifies the MP4 with FFprobe. The local YouTube queue processes dated MP3 drops and delivers verified MP4s to each channel's videos folder.
- **Workspace** — React, Vite, Tailwind, and Lucide power Flow for intake and live progress, Space for search and project playback, the frame inspector for prompt edits and rerolls, and the Channels drawer for batch management. The provider indicator exposes local readiness and ChatGPT sign-in.
- **Runtime** — Start Deck.cmd sets up the local environment and opens the browser. The Python module serves the production UI and API on 127.0.0.1:8000. Vite development uses port 5173. See [README.md](README.md) for setup and configuration.

## Verification

| Check | Observed result |
| --- | --- |
| Backend tests | 13 passed. Coverage includes data-only genre discovery, timing and cadence, provider request and stream shapes, aspect ratio rejection, QA reroll, cancel and retry, channel deduplication, and real FFmpeg encoding. |
| Frontend build | The production Vite build passed. |
| Runtime | The module served the built UI, its JavaScript bundle, health, and genre endpoints on port 8000. |
| Browser | Chromium at 1440 × 900 and 390 × 844 exercised upload, live progress, frame reroll, archive search, and channel controls. The final run reported zero console or HTTP errors. |
| Forced restart | A fresh process resumed a run after termination, preserved the committed PNG bytes and timestamp, completed the remaining frames, and replayed an SSE event by ID. |

The browser check uncovered a preview timing issue. Deck now keeps the last preview available for browsers that fetch it after the final frame has arrived. The browser rerun passed. See [GATES.md](GATES.md) for the recorded acceptance evidence.

## Provider readiness

The runtime detected a ChatGPT credential and zero configured Groq keys. The workflow tests used simulated provider responses and real FFmpeg. The Codex app-server handshake also passed with an isolated credential directory. Live transcription, generation, and vision review depend on provider credentials and account access and remain unverified. Configure Groq using [.env.example](.env.example) before running a live project.
