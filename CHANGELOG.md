# Changelog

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
