OPERATION: Build Deck v1.0 in the requested repository from the attached design and feature contracts, with a complete local workflow from narration intake to verified video and archive. Completion requires passing backend contracts and offline end-to-end checks, the production frontend build, and an HTTP and browser smoke check.

STAGE 1: Backend foundation and providers

~~✅TODO 1: Implement schemas, genre loading, storage, and live provider adapters~~
~~Typed genre inputs, SQLite/artifact storage, and async provider adapters are in place.~~
~~Python modules compile and all three genre contracts load.~~

~~✅TODO 2: Implement media pipeline, supervision, YouTube folder queue and API~~
~~Pipeline, job recovery, channel delivery, and loopback API are implemented.~~
~~FastAPI starts, finds both media tools and serves the genre catalog.~~

NEXT FIRST ACTION
STAGE COMPLETE. Build the Flow composer and session timeline.
---
STAGE 2: Frontend

~~✅TODO 3: Implement flow, space, frame inspection, and Channels~~
~~Flow and archive, local channel controls, provider status, and the frame inspector call the real API.~~
~~Vite compiled the production UI successfully.~~

NEXT FIRST ACTION
STAGE COMPLETE. Verify the built workspace in Chromium.
---
STAGE 3: Release verification

~~✅TODO 4: Pass pytest, npm build, loopback runtime and browser checks~~
~~Thirteen tests, the Vite build, the loopback service, and desktop and mobile browser workflows passed.~~
~~A hard restart preserved a rendered PNG, and the SSE cursor replayed correctly. Five acceptance gates are met.~~

NEXT FIRST ACTION
STAGE COMPLETE.
---
