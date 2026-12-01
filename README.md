# Synthetic voice call router

A small Python service that screens live phone calls for synthetic voices. A caller dials a Twilio number, Twilio streams the caller's audio to the router while the call stays up, the router forwards it to [Modulate Velma](https://docs.modulate.ai/get-started/deepfake) deepfake detection streaming, and every call ends up as **allow**, **review** or **block**. Review and block act on the live call. Every decision lands in a call log and on a dashboard.

<p align="center">
  <img src="docs/dashboard.png" alt="Dashboard: call list on the left, the selected call judged second by second on the right" width="85%">
</p>

The screenshot shows four calls replayed through the router against the real Velma API: two human clips, a synthetic clip, and a human clip followed by a synthetic one. Nothing was sent to a real phone call (dry run).

> Demo only. Scores are estimates and are not proof. A synthetic voice is not evidence of wrongdoing: an AI assistant calling for a customer is synthetic and legitimate.

## Table of contents

- [Try it in two minutes, no keys](#try-it-in-two-minutes-no-keys)
- [Run it on real calls](#run-it-on-real-calls)
- [How it works](#how-it-works)
- [How a call becomes a decision](#how-a-call-becomes-a-decision)
- [What happens when scoring fails](#what-happens-when-scoring-fails)
- [Configuration](#configuration)
- [Limits](#limits)
- [Security notes](#security-notes)
- [Tests](#tests)
- [What is verified](#what-is-verified)
- [Links](#links)

## Try it in two minutes, no keys

You need Python 3.11 or newer and [uv](https://docs.astral.sh/uv/) (or plain `pip`).

```bash
git clone https://github.com/modulate-ai/synthetic-voice-call-router.git
cd synthetic-voice-call-router
uv sync            # or: python -m venv .venv && .venv/bin/pip install -e '.[dev]'

uv run call-router-replay fixtures/synthetic-1-8k-mulaw.wav
```

The replay acts as Twilio. It signs and posts the `/voice` webhook, opens the media WebSocket and streams the clip as 20 ms mu-law chunks. By default a mock Velma server answers, so no key, phone number or credits are needed:

```text
Mock Velma, scenario 'synthetic'. The mock returns scripted verdicts, it does not analyse the audio.
Replaying synthetic-1-8k-mulaw.wav: 9.3s of 8 kHz mu-law, 1 call(s)

[call] frame   0.0s-  4.0s  synthetic     conf 0.96  | synthetic share 100% of 4.0s speech  -> allow
[call] DECISION ALLOW  (below_threshold) 100% of 4.0s speech marked synthetic (review at 50%)
[call] frame   4.0s-  8.0s  synthetic     conf 0.96  | synthetic share 100% of 8.0s speech  -> review
[call] DECISION REVIEW  (synthetic_share) 100% of 8.0s speech marked synthetic (review at 50%)
[call] ACTION   review on the live call: dry_run

Result
  call 1: REVIEW  reason=synthetic_share    synthetic share 100% of 8.0s speech  action=dry_run
          would send to Twilio: <Response><Say>Please hold while we connect you to a team member.</Say><Enqueue>voice-review</Enqueue></Response>
```

More scenarios:

```bash
uv run call-router-replay fixtures/real-1-8k-mulaw.wav                          # human: allowed, left alone
uv run call-router-replay fixtures/synthetic-1-8k-mulaw.wav --scenario outage   # Velma fails mid-call
uv run call-router-replay fixtures/synthetic-1-8k-mulaw.wav --scenario credits  # out of credits
uv run call-router-replay fixtures/synthetic-1-8k-mulaw.wav --calls 5 --speed 4 # 5 calls, 3 Velma slots
uv run call-router-replay fixtures/synthetic-1-8k-mulaw.wav --hop-ms 1000       # overlapping windows, like the live API
uv run call-router-replay fixtures/synthetic-1-8k-mulaw.wav --velma live        # real Velma, spends credits
```

Scenarios: `human`, `synthetic`, `handoff` (clean voice, then a synthetic one joins), `outage`, `credits`, `capacity`, `stall`. The mock picks verdicts from the scenario, never from the audio.

To see the dashboard fill up, run the real server against a standalone mock and replay at it:

```bash
uv run python -m call_router.mock_velma --scenario synthetic &       # port 9100
export VELMA_API_KEY=mock-key TWILIO_AUTH_TOKEN=demo PUBLIC_BASE_URL=http://127.0.0.1:8080 DASHBOARD_TOKEN=demo
export VELMA_STREAM_URL=ws://127.0.0.1:9100/api/velma-2-synthetic-voice-detection-streaming
uv run call-router &                                                  # http://127.0.0.1:8080/?token=demo
uv run call-router-replay fixtures/synthetic-1-8k-mulaw.wav --router http://127.0.0.1:8080
```

## Run it on real calls

You need a Velma API key from [platform.modulate.ai](https://platform.modulate.ai/signup-request), a Twilio account with a voice number, and a public HTTPS address for the router (ngrok, Render, Fly or similar).

```bash
cp .env.example .env     # fill in VELMA_API_KEY, TWILIO_AUTH_TOKEN, PUBLIC_BASE_URL
uv run call-router
```

The router prints the URLs it serves, including the dashboard link with its token. Then, in the Twilio console, set your number's **A call comes in** webhook to `POST {PUBLIC_BASE_URL}/voice`.

With `TWILIO_ACCOUNT_SID` empty the router runs in **dry run**: decisions are made and logged but review and block are not sent to the call. Set the SID to go live. Docker: `docker build -t call-router . && docker run --env-file .env -p 8080:8080 -v calls:/data call-router`.

## How it works

```mermaid
flowchart LR
    A["Caller"] -->|"phone call"| B["Twilio number"]
    B -->|"POST /voice<br/>signed"| C["Router"]
    C -->|"TwiML: start stream<br/>+ signed token"| B
    B -->|"WebSocket /media<br/>mu-law 8 kHz, caller only"| C
    C -->|"same bytes, audio_format=mulaw"| D["Velma deepfake<br/>detection streaming"]
    D -->|"frame verdicts"| C
    C -->|"review or block:<br/>update call with new TwiML"| B
    C --> E[("Call log<br/>SQLite")] --> F["Dashboard"]
```

1. Twilio posts the incoming call to `/voice`. The router checks `X-Twilio-Signature` and answers with TwiML that starts a `<Stream>` of the **inbound track only**, so Velma sees the caller and not the agent. Deepfake detection is described for single-speaker audio.
2. Twilio connects to `/media` and sends 20 ms mu-law chunks. The router refuses any stream that lacks the short-lived token minted in step 1.
3. Audio is forwarded to Velma **unchanged**. Velma accepts `audio_format=mulaw` at 8000 Hz, so there is no transcoding.
4. Each `frame` message (`synthetic`, `non-synthetic` or `no-content`, plus confidence) updates a per-call timeline and the decision engine runs.
5. On review or block the router replaces the call's TwiML through Twilio's call update API, stops scoring and closes the Velma stream.
6. When the call ends the router sends Velma the end-of-audio frame, takes the last frames and writes the final decision.

### Layout

| File | Role |
| - | - |
| `src/call_router/policy.py` | Timeline, thresholds, decisions, failure policies. Pure code, no I/O |
| `src/call_router/velma.py` | Velma stream client, close-code mapping, concurrency pool |
| `src/call_router/session.py` | One call: audio queue, Velma stream, watchdog, actions |
| `src/call_router/app.py` | `/voice`, `/media`, `/api/calls`, dashboard |
| `src/call_router/twilio_auth.py` | Webhook signature and stream token |
| `src/call_router/actions.py` | TwiML for review and block, Twilio call update |
| `src/call_router/store.py` | SQLite call log |
| `src/call_router/mock_velma.py`, `replay.py` | Mock Velma and the Twilio replay |

## How a call becomes a decision

Following [Modulate's fraud-screening guide](https://docs.modulate.ai/get-started/voice-fraud-screening): drop `no-content` frames, weight by duration instead of frame count, and divide synthetic speech time by total speech time.

**Frame timing.** The docs describe 4 second windows. The live API was observed to send overlapping windows instead: the first ends at 0.5 s, the next ones grow from the start of the call (0-1.5 s, 0-2.5 s, 0-3.5 s), then a 4 second window slides forward every second, and a last window ends at the end of the audio. The router does not depend on either shape. It keeps one verdict per millisecond of audio from each frame's `start_time_ms` and `end_time_ms`:

- a newer speech frame replaces older verdicts where windows overlap, so nothing is double counted;
- a `no-content` frame only fills time that no earlier frame covered. A later window that ends in silence can come back `no-content` over audio an earlier window already judged as speech, and it must not erase that evidence.

| Rule | Default | Variable |
| - | - | - |
| Speech needed before any verdict | 4 s | `MIN_SPEECH_SECONDS` |
| Review when synthetic share is at least | 50% | `REVIEW_SHARE` |
| ...and speech heard is at least | 8 s | `REVIEW_MIN_SPEECH_SECONDS` |
| Block when synthetic share is at least | 90% | `BLOCK_SHARE` |
| ...and speech heard is at least | 16 s | `BLOCK_MIN_SPEECH_SECONDS` |
| ...and mean confidence of synthetic frames is at least | 0.9 | `BLOCK_MIN_CONFIDENCE` |

- A live call waits for 8 s of speech before review, so one bad window cannot redirect it.
- After hang-up nothing can be redirected, so a call with at least 4 s of speech and a share over the review bar is flagged `review` in the log with action `skipped`.
- Block is stricter on every axis. Modulate recommends routing synthetic verdicts to a human who sees the transcript instead of an automatic block, so consider `BLOCK_SHARE=1.01` to turn block off.
- The thresholds are starting points. The API defines none. Tune them on your own labelled calls.

## What happens when scoring fails

Every failure path has its own named policy: `allow`, `review` or `block`. Set it with `ON_<NAME>`.

| Failure | Triggered by | Default |
| - | - | - |
| `velma_unavailable` | Connect fails or times out, close `1011` or `1013`, stream drops | review |
| `velma_auth` | Close `4001`, `4003`, `4004`, or HTTP 401/403 | review |
| `velma_credits` | Close `4029` (out of credits) or `4031` (monthly limit) | review |
| `bad_audio` | Close `1003` or `4002` | review |
| `scoring_stall` | Audio flows but no frame returns for `STALL_TIMEOUT_SECONDS`, or the audio backlog fills | review |
| `velma_capacity` | Close `4030`, or no free local stream slot within `CAPACITY_WAIT_SECONDS` | allow |
| `no_speech` | Call ends with less than `MIN_SPEECH_SECONDS` of speech | allow |

Capacity defaults to `allow` because overflow is expected under load and routing every overflow call to review would flood the queue. Those calls are marked **Unscreened** in the log and dashboard. Failures never include the API key: it is scrubbed from every message before it is logged or stored.

Velma allows 3 concurrent streams per model by default. The router enforces `VELMA_MAX_STREAMS` (default 3) locally, so a fourth simultaneous call gets the capacity policy right away instead of a rejected connection. Ask Modulate to raise your cap before raising this number.

## Configuration

Everything is an environment variable. [`.env.example`](.env.example) lists them all. The main ones:

| Variable | Default | Purpose |
| - | - | - |
| `VELMA_API_KEY` | required | Velma key |
| `TWILIO_AUTH_TOKEN` | required | Verifies webhooks, signs stream tokens |
| `PUBLIC_BASE_URL` | required | Public address Twilio calls. Must match exactly or signatures fail |
| `TWILIO_ACCOUNT_SID` | empty | Empty means dry run |
| `PROTECTED_NUMBER` | empty | Where a screened call is connected. Empty holds the caller on a silent pause |
| `REVIEW_NUMBER` / `REVIEW_QUEUE` | empty / `voice-review` | Where review calls go: a number, or a Twilio queue |
| `DASHBOARD_TOKEN` | random | Needed for `/api/calls`. A random one is printed at startup if unset |
| `DB_PATH` | `calls.db` | SQLite call log |

## Limits

- **Studio versus phone audio.** The fixtures are studio recordings converted to 8 kHz mu-law. Results on real phone calls may differ. Do not tune thresholds on the fixtures.
- **One speaker.** Only the caller's track is scored. If the caller is put on hold music or an IVR prompt, those frames count as speech.
- **Cost.** Every second of audio sent spends Velma credits. When credits run out the `velma_credits` policy applies.
- **No audio is stored.** The log keeps verdict segments, decisions and the last four digits of the caller's number.
- **Review needs somewhere to go.** Without `REVIEW_NUMBER`, review calls are placed in the Twilio queue `voice-review`, and someone has to answer it.

## Security notes

- The Velma key lives in `.env` (gitignored) or the environment and never leaves the server. Velma's WebSocket URLs carry the key in the query string, so the router never logs URLs and scrubs `api_key=` values from every error.
- `/voice` rejects any request whose `X-Twilio-Signature` does not match. The signature code reproduces the worked example in Twilio's docs (see `tests/test_twilio_auth.py`).
- Twilio sends no form parameters on the media WebSocket, so the signed `/voice` response carries an HMAC token (bound to the call SID, 120 s lifetime) as a stream parameter. `/media` closes streams without a valid one.
- The dashboard API requires a token. It is generated when `DASHBOARD_TOKEN` is unset, and an empty configured token denies everything.
- Rotate any key that has been pasted into a chat, ticket or commit.

## Tests

```bash
uv run pytest -q
```

61 tests, about 8 seconds, no network. They cover the timeline and thresholds, config parsing, Twilio signing, and end-to-end calls through the real HTTP and WebSocket stack against the mock Velma: human, synthetic, mid-call handoff, block, overlapping windows, early hang-up, outage, out of credits, concurrency limit, bad key, stall, silence, bad signature, bad token, dashboard auth.

## What is verified

| Verified | How |
| - | - |
| Decision rules, timeline math, failure policies, config, Twilio signature algorithm | Unit tests |
| Webhook, media stream, Velma client, actions, call log, dashboard, failure paths | End-to-end tests and replays against a **mock** Velma that follows the documented protocol, close codes and the observed overlapping window pattern |
| **Live Velma streaming** with `audio_format=mulaw`, 8000 Hz, mono, Twilio-sized 20 ms chunks | `call-router-replay <clip> --velma live` on three fixtures, 2026-12-01. The synthetic Piper clip: every speech window `synthetic` at 0.97 confidence, call goes to review at 8.5 s. Both LibriVox clips: every speech window `non-synthetic` at 0.89 to 0.94, call allowed. Velma also returns `no-content` frames for silence, so a quiet caller does not trip `scoring_stall` |

| Not yet verified | Why |
| - | - |
| A live Twilio call | The TwiML and call-update request follow Twilio's docs. No Twilio account was used |
| Accuracy on real phone calls | Three studio clips in a phone codec prove the pipeline, not detection quality. Test on your own labelled calls before trusting thresholds |
| Velma failure modes on the live API | The close codes follow the docs and are exercised against the mock only. Only the success path was run live |

## Links

- [Velma docs](https://docs.modulate.ai), [Deepfake Detection](https://docs.modulate.ai/get-started/deepfake), [streaming API](https://docs.modulate.ai/api-reference/svd/streaming)
- [Screen a call for voice fraud](https://docs.modulate.ai/get-started/voice-fraud-screening)
- [Twilio Media Streams](https://www.twilio.com/docs/voice/media-streams)
- Related Modulate repos: [velma-browser-streaming-example](https://github.com/modulate-ai/velma-browser-streaming-example), [deepfake-detection-starter](https://github.com/modulate-ai/deepfake-detection-starter), [velma-mcp](https://github.com/modulate-ai/velma-mcp)

## Licence

MIT. See `LICENSE`. Velma is a trademark of Modulate. Test clips are described in `fixtures/SOURCES.md`.
