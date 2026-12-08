# Gates: Deck v1.0

Scope: Verify the audio-to-video workflow, production bundle, local runtime, and browser interactions.

- [x] G1: Backend contracts, provider adapters, recovery, reroll, channel delivery, and actual FFmpeg encoding pass
  CHECK: .venv\Scripts\python.exe -m pytest -q
  EXPECT: /\b\d+ passed\b/
  EVIDENCE: exit=0; shell=C:\WINDOWS\system32\cmd.exe; cwd=C:\Users\hp\Documents\deck; path=724a2abcb6e2/42 entries; output=.............                                                            [100%] | 13 passed in 20.17s
- [x] G2: Vite bundles the production UI
  CHECK: npm.cmd --prefix web run build
  EXPECT: built in
  EVIDENCE: exit=0; shell=C:\WINDOWS\system32\cmd.exe; cwd=C:\Users\hp\Documents\deck; path=724a2abcb6e2/42 entries; output=dist/assets/index-DSr-lF7_.js       180.60 kB │ gzip: 57.21 kB | ✓ built in 7.10s
- [x] G3: Python module serves the required API routes and the built UI on port 8000
  CHECK: .venv\Scripts\python.exe tests\smoke_runtime.py
  EXPECT: Loopback API and built UI verified
  EVIDENCE: exit=0; shell=C:\WINDOWS\system32\cmd.exe; cwd=C:\Users\hp\Documents\deck; path=724a2abcb6e2/42 entries; output=Loopback API and built UI verified
- [x] G4: Browser layout and interactions pass on desktop and mobile
  EVIDENCE: Chromium at 1440 x 900 and 390 x 844; verified layout, settings, upload, live progress, inspector reroll, archive search, channel creation and batch. No console or HTTP errors.
- [x] G5: A forced process exit preserves a committed frame and resumes unfinished frames
  EVIDENCE: Windows process killed after first PNG commit; a new runner verified all three frames, preserved the first PNG bytes and timestamp, and replayed a real SSE event by id.
