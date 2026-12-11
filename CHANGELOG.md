# Changelog

## Unreleased

- `render.yaml` and a "Deploy to Render" button in the README.
- `PUBLIC_BASE_URL` falls back to `RENDER_EXTERNAL_URL` when it is not set.

## 0.2.1

- Config rejects a `VELMA_STREAM_URL` that is not `ws://` or `wss://`, `REVIEW_NUMBER` and `PROTECTED_NUMBER` that are not E.164, zero for `STALL_TIMEOUT_SECONDS`, `FINISH_TIMEOUT_SECONDS`, `START_TIMEOUT_SECONDS`, `VELMA_CONNECT_TIMEOUT_SECONDS` and `MIN_SPEECH_SECONDS`, and an unknown `LOG_LEVEL` (a readable error, not a traceback).
- An unexpected scoring error is logged with `log.error` and a scrubbed message, never `log.exception`, so a bad URL cannot print the Velma key in a traceback.
- At `LOG_LEVEL=debug`, the `< TEXT` and `< BINARY` frame lines uvicorn logs (audio fragments and the stream token) are dropped. `call-router` builds its server through `build_server`, which installs the filter.
- `.env` loading handles inline comments and `export KEY=value`.
- `.gitignore` covers `*.db-wal` and `*.db-shm`. README: badge text and test count, architecture diagram with the decision engine, failure policies and the `<Stop><Stream>` step. 143 tests.

## 0.2.0

**Behaviour change.** Block can now fire with the default settings. `BLOCK_MIN_SPEECH_SECONDS` defaults to 8, the same as review. Before, review fired at 8 s and was final, so block (16 s) was unreachable: an almost fully synthetic, confident call was only ever redirected. Now it is hung up on at 8 s, and a less certain one still goes to review. If your `.env` sets `BLOCK_MIN_SPEECH_SECONDS` above `REVIEW_MIN_SPEECH_SECONDS` while block is on, the router now refuses to start and says why. Set `BLOCK_SHARE=1.01` to turn block off.

- Review and block TwiML now begins with `<Stop><Stream name="voice-screening"/></Stop>`, and the stream is named, so Twilio stops sending audio after the redirect. Not yet seen on a live call.
- `mean_synthetic_confidence` is duration-weighted over the synthetic speech still in the timeline. Windows that a later window replaced no longer count.
- `/media`: a binary frame closes with 1003 instead of crashing the handler, and a socket that never sends `start` is closed after `START_TIMEOUT_SECONDS` (default 10).
- The Velma key no longer appears in connection logs at `LOG_LEVEL=debug`.
- The dashboard API takes its token in the `X-Dashboard-Token` header only. `?token=` is refused. The dashboard reads the token from the URL fragment (`/#token=...`), and the startup banner prints that form.
- Config validation rejects `BLOCK_MIN_CONFIDENCE` outside 0 to 1, `nan` and `inf`, and `PORT` outside 1 to 65535.
- Call log uses WAL with `synchronous=NORMAL`, and frame updates are written at most every 0.5 s (decision changes are always written).
- Docker image runs as a non-root user, has a `HEALTHCHECK`, and a `.dockerignore`.
- Dev dependencies moved to a `dev` dependency group, so `uv sync` installs pytest.
- Handshake failures are all `velma_unavailable`. The HTTP 401/403/429 mapping and close code `1013` are removed, since Velma's streaming docs list neither.
- `.env.example` lists every setting. README sample output matches what the replay prints.
- `call-router-replay --confidence` for the mock. 113 tests, up from 62.

## 0.1.0

First release.

- Twilio Media Streams ingest with webhook signature check and a per-call stream token.
- Velma deepfake detection streaming client. Audio is forwarded as `mulaw` 8 kHz with no transcoding.
- Decision engine: one verdict per millisecond of audio, duration-weighted synthetic share, separate review and block thresholds.
- Handles the overlapping window pattern the live API sends. A `no-content` window never erases earlier speech.
- Named policy (`allow`, `review`, `block`) for every failure: Velma unavailable, auth, credits, capacity, bad audio, scoring stall, no speech.
- Local cap on concurrent Velma streams (default 3).
- SQLite call log with masked caller numbers and no audio.
- Dashboard: call list, per-call timeline, share gauge, decision log. Light and dark.
- `call-router-replay` and a mock Velma server for running everything without keys.
