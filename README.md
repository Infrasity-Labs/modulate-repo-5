<p align="center">
  <img src="docs/banner.png" alt="Velma synthetic voice call screening: screen live phone calls for AI-generated and cloned voices" width="100%">
</p>

<p align="center">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white">
  <img alt="For use with Twilio Media Streams" src="https://img.shields.io/badge/for%20use%20with-Twilio%20Media%20Streams-F22F46">
  <img alt="Modulate Velma" src="https://img.shields.io/badge/Modulate-Velma-E5483D">
  <img alt="150 tests" src="https://img.shields.io/badge/tests-150%20passing-1C9A68">
  <img alt="MIT licence" src="https://img.shields.io/badge/licence-MIT-lightgrey">
</p>

# Velma synthetic voice call screening

Screen live phone calls for AI-generated and cloned voices. This open-source Python service, for use with Twilio Media Streams, listens to the caller **while the call is still going**, checks the voice with [Modulate Velma](https://docs.modulate.ai/get-started/synthetic-voice-detection) streaming synthetic voice detection, and decides whether to let the call through, send it to a person, or hang up.

It is a reference app for support lines, banks and other businesses that get calls from voice-cloning scammers or AI robocalls. A caller dials your Twilio number. Twilio streams the caller's audio here. The router forwards it to Velma, turns the answers into **allow**, **review** or **block**, and acts on the live call. Every decision is logged and shown on a dashboard.

<p align="center">
  <img src="docs/dashboard.png" alt="Dashboard: call list on the left, the selected call judged second by second on the right" width="92%">
</p>

> **Demo only.** Scores are estimates, not proof. A synthetic voice is not evidence of wrongdoing: an AI assistant calling for a customer is synthetic and legitimate. That is why only an almost fully synthetic, confident voice is hung up on. Anything less goes to a person.

<p align="center">
  <a href="#try-it-in-two-minutes-no-keys">Try it</a> ·
  <a href="#run-it-on-real-calls">Real calls</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#how-a-call-becomes-a-decision">Decisions</a> ·
  <a href="#when-scoring-fails">Failures</a> ·
  <a href="#configuration">Configuration</a> ·
  <a href="#security">Security</a> ·
  <a href="#verification-status">Status</a>
</p>

## What it does

| The caller's voice | The router |
| - | - |
| Sounds like a real person | Leaves the call alone |
| Mostly AI-generated (default: at least 50% of 8 s of speech) | Moves the call to a person, or a Twilio queue |
| Almost entirely AI-generated, and Velma is very sure (default: 90% of 8 s, confidence 0.9) | Plays a message and hangs up (can be turned off with `BLOCK_SHARE=1.01`) |
| Cannot be checked (Velma down, out of credits, busy...) | Does whatever you chose for that failure. Nothing is silently dropped |

Under the hood: mu-law audio from Twilio goes to Velma unchanged, no transcoding. Frame verdicts are merged into one timeline per call, scored by how much of the speech was synthetic, and compared to thresholds you control.

## Common questions

### How do I detect AI voice clones on incoming Twilio calls?

Run this router, set your Twilio number's incoming-call webhook to `POST {PUBLIC_BASE_URL}/voice`, and every call is streamed to Velma and scored while it runs. See [Run it on real calls](#run-it-on-real-calls), or [try it without any keys](#try-it-in-two-minutes-no-keys) first.

### Can suspicious callers go to a person instead of being hung up on?

Yes, and that is the default for most of them. A call that is mostly synthetic goes to `REVIEW_NUMBER` or the Twilio queue `REVIEW_QUEUE`. Only an almost fully synthetic voice that Velma is very sure about is hung up on, and `BLOCK_SHARE=1.01` turns hanging up off.

### How fast does it decide?

With the defaults, after 8 seconds of the caller's speech. Velma sends its first verdict about half a second into the call and a new one every second after that. See [How a call becomes a decision](#how-a-call-becomes-a-decision).

### Will it hang up on a legitimate AI assistant?

It can, because a voice agent calling for a customer is synthetic too. That is why block needs 90% synthetic speech and a mean confidence of 0.9, and why you may prefer to send every flagged call to a person.

### What does screening cost?

Velma lists synthetic voice detection at $0.25 per hour of audio, with a minimum of $0.05 per API call ([pricing](https://www.modulate.ai/api-pricing), checked 2026-12-14). The router opens one Velma stream per screened call. Twilio bills the call and the media stream separately.

### Does it record calls?

No. No audio is stored. The call log keeps verdict segments, decisions and the last four digits of the caller's number.

### How is this different from Pindrop or Resemble AI?

This is an MIT-licensed app you run and change yourself on top of the Velma API. [Resemble AI](https://www.resemble.ai/integrations-and-partners/twilio) documents a Twilio integration for its own detection API, [Telnyx](https://telnyx.com/products/deepfake-detection) builds detection into its Voice API, and [Pindrop Pulse](https://www.pindrop.com/product/pindrop-pulse/) is a managed product. Test any of them on your own calls before you rely on it.

## Try it in two minutes, no keys

Needs Python 3.11+ and [uv](https://docs.astral.sh/uv/) (plain `pip` works too).

```bash
git clone https://github.com/Infrasity-Labs/modulate-repo-5.git
cd modulate-repo-5
uv sync            # also installs the dev group (pytest). Without uv: python -m venv .venv && .venv/bin/pip install -e . pytest pytest-asyncio

uv run call-router-replay fixtures/synthetic-1-8k-mulaw.wav
```

The replay plays a recorded call into the real router exactly the way Twilio would: signed webhook, media WebSocket, 20 ms chunks. A mock Velma answers, so no key, phone number or credits are needed.

```text
Mock Velma, scenario 'synthetic'. The mock returns scripted verdicts, it does not analyse the audio.
Replaying synthetic-1-8k-mulaw.wav: 9.3s of 8 kHz mu-law, 1 call(s)

[call] frame   0.0s-  4.0s  synthetic     conf 0.96  | synthetic share 100% of 4.0s speech  -> allow
[call] DECISION ALLOW  (below_threshold) 100% of 4.0s speech marked synthetic (review at 50%)
[call] frame   4.0s-  8.0s  synthetic     conf 0.96  | synthetic share 100% of 8.0s speech  -> block
[call] DECISION BLOCK  (synthetic_high) 100% of 8.0s speech marked synthetic, mean confidence 0.96
[call] ACTION   block on the live call: dry_run

Result
  call 1: BLOCK   reason=synthetic_high     synthetic share 100% of 8.0s speech  action=dry_run
          would send to Twilio: <Response><Stop><Stream name="voice-screening"/></Stop><Say>We are unable to complete this call. Goodbye.</Say><Hangup/></Response>
```

The first 4 seconds are not enough to act on a live call, so the first frame shows `allow` while the router waits. At 8 seconds the call is both over the review bar and, because the voice is almost fully synthetic and Velma is sure, over the block bar. A less certain voice goes to a person instead: adding `--confidence 0.7` (or `--scenario handoff`, a clean voice that a cloned one joins) ends in review.

<details>
<summary><b>More things to try</b></summary>

```bash
uv run call-router-replay fixtures/real-1-8k-mulaw.wav                          # human: allowed, left alone
uv run call-router-replay fixtures/synthetic-1-8k-mulaw.wav --scenario outage   # Velma fails mid-call
uv run call-router-replay fixtures/synthetic-1-8k-mulaw.wav --scenario credits  # out of credits
uv run call-router-replay fixtures/synthetic-1-8k-mulaw.wav --calls 5 --speed 4 # 5 calls, 3 Velma slots
uv run call-router-replay fixtures/synthetic-1-8k-mulaw.wav --confidence 0.7    # Velma unsure: goes to review, not block
uv run call-router-replay fixtures/synthetic-1-8k-mulaw.wav --hop-ms 1000       # overlapping windows, like the live API
uv run call-router-replay fixtures/synthetic-1-8k-mulaw.wav --velma live        # real Velma, spends credits
```

Mock scenarios: `human`, `synthetic`, `handoff` (a clean voice, then a synthetic one joins), `outage`, `credits`, `capacity`, `stall`. The mock picks verdicts from the scenario, never from the audio.

**Watch the dashboard fill up.** Run the real server against a standalone mock and replay at it:

```bash
uv run python -m call_router.mock_velma --scenario synthetic &       # port 9100
export VELMA_API_KEY=mock-key TWILIO_AUTH_TOKEN=demo PUBLIC_BASE_URL=http://127.0.0.1:8080 DASHBOARD_TOKEN=demo-dashboard-token
export VELMA_STREAM_URL=ws://127.0.0.1:9100/api/velma-2-synthetic-voice-detection-streaming
uv run call-router &                                                  # dashboard: http://127.0.0.1:8080/#token=demo-dashboard-token
uv run call-router-replay fixtures/synthetic-1-8k-mulaw.wav --router http://127.0.0.1:8080
```

</details>

<details>
<summary><b>Same clip against the real Velma API</b></summary>

`VELMA_API_KEY=... uv run call-router-replay fixtures/synthetic-1-8k-mulaw.wav --velma live --speed 1`

```text
[call] frame   0.0s-  0.5s  non-synthetic conf 0.51  | synthetic share 0% of 0.5s speech  -> pending
[call] frame   0.0s-  1.5s  synthetic     conf 0.97  | synthetic share 100% of 1.5s speech  -> pending
   ...
[call] frame   0.5s-  4.5s  synthetic     conf 0.97  | synthetic share 100% of 4.5s speech  -> allow
[call] DECISION ALLOW  (below_threshold) 100% of 4.5s speech marked synthetic (review at 50%)
   ...
[call] frame   4.5s-  8.5s  synthetic     conf 0.97  | synthetic share 100% of 8.5s speech  -> block
[call] DECISION BLOCK  (synthetic_high) 100% of 8.5s speech marked synthetic, mean confidence 0.97
[call] ACTION   block on the live call: dry_run
```

Note the window pattern: the live API sends overlapping windows that grow from the start of the call and then slide, not back-to-back 4 second windows. See [Frame timing](#frame-timing).

</details>

## Run it on real calls

You need a Velma API key from [platform.modulate.ai](https://platform.modulate.ai/signup-request), a Twilio account with a voice number, and a public HTTPS address for the router (ngrok, Render, Fly or similar).

```bash
cp .env.example .env     # fill in VELMA_API_KEY, TWILIO_AUTH_TOKEN, PUBLIC_BASE_URL
uv run call-router
```

1. The router prints the URLs it serves, including the dashboard link. The token sits after `#`, which browsers never send to a server, so it stays out of access logs.
2. In the Twilio console, set your number's **A call comes in** webhook to `POST {PUBLIC_BASE_URL}/voice`.
3. Call the number.

With `TWILIO_ACCOUNT_SID` empty the router runs in **dry run** (the dashboard shows "Practice mode"): decisions are made and logged, but review and block are not sent to the call. Set the SID to go live.

Docker: `docker build -t call-router . && docker run --env-file .env -p 8080:8080 -v calls:/data call-router`

### Deploy to Render

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/Infrasity-Labs/modulate-repo-5)

1. Click the button and sign in to Render. It builds the [`Dockerfile`](Dockerfile) and reads [`render.yaml`](render.yaml).
2. Paste your Velma API key and your Twilio Auth Token when Render asks.
3. Click **Apply**. When the deploy finishes, open the dashboard: `https://<your-service>.onrender.com/#token=<DASHBOARD_TOKEN>`. Render generates the token. Read it under **Environment** in the Render dashboard.
4. In the Twilio console, set your number's **A call comes in** webhook to `POST https://<your-service>.onrender.com/voice`.

The router takes its public address from the `RENDER_EXTERNAL_URL` variable that Render sets. Set `PUBLIC_BASE_URL` yourself to use a custom domain. `TWILIO_ACCOUNT_SID` is not in `render.yaml`, so the router starts in **dry run**: decisions are made and logged, and nothing is sent to the call. Add `TWILIO_ACCOUNT_SID` under Environment to go live.

The blueprint uses the `starter` plan with a 1 GB disk for the call log (`/data`), because Twilio waits only a few seconds for the webhook and the free plan sleeps when idle. That is a paid plan. Render's free web services also have no disk. Each Velma stream and every second of audio spends your credits.

## How it works

```mermaid
flowchart LR
    A["Caller"] -->|"phone call"| B["Twilio number"]
    B -->|"POST /voice<br/>signed"| C["Router"]
    C -->|"TwiML: start named stream<br/>+ signed token"| B
    B -->|"WebSocket /media<br/>mu-law 8 kHz, caller only"| C
    C -->|"same bytes, audio_format=mulaw"| D["Velma synthetic voice<br/>detection streaming"]
    D -->|"frame verdicts"| E["Timeline<br/>one verdict per ms"]
    E --> G{"Decision engine<br/>share, speech, confidence"}
    G -->|"below the bars"| H["allow: leave the call alone"]
    G -->|"share over 50%<br/>after 8 s"| I["review"]
    G -->|"over 90%, confidence 0.9<br/>after 8 s"| J["block"]
    D -.->|"error, close code, stall,<br/>backlog, no speech"| K{"Failure policy<br/>one per failure"}
    K -->|"allow"| H
    K -->|"review"| I
    K -->|"block"| J
    I --> L["Twilio call update:<br/>Stop the stream, then<br/>queue or dial a person"]
    J --> M["Twilio call update:<br/>Stop the stream, say goodbye,<br/>hang up"]
    L --> B
    M --> B
    C --> N[("Call log<br/>SQLite")] --> O["Dashboard"]
```

A decision of review or block is final. The `<Stop><Stream>` step is what makes "stops scoring" true on the wire: Twilio keeps a stream running until the call ends or a verb names it, so without it the caller's audio would keep arriving after the redirect.

1. **Webhook.** Twilio posts the incoming call to `/voice`. The router verifies `X-Twilio-Signature` and replies with TwiML that starts a `<Stream>` of the **inbound track only**, so Velma hears the caller and not your agent. Synthetic voice detection is described for single-speaker audio.
2. **Stream.** Twilio connects to `/media` and sends 20 ms mu-law chunks. Streams without the short-lived token from step 1 are refused.
3. **Scoring.** Audio is forwarded to Velma unchanged (`audio_format=mulaw`, 8000 Hz, mono). Each `frame` message (`synthetic`, `non-synthetic` or `no-content`, plus confidence) updates the call's timeline.
4. **Decision.** The engine compares the synthetic share of speech with your thresholds after every frame.
5. **Action.** On review or block the router replaces the call's TwiML through Twilio's call update API, adds `<Stop><Stream>` so Twilio stops sending the caller's audio, stops scoring and closes the Velma stream.
6. **Wrap-up.** When the call ends, the router sends Velma the end-of-audio frame, collects the last frames and writes the final decision.

## How a call becomes a decision

This follows [Modulate's fraud-screening guide](https://docs.modulate.ai/get-started/voice-fraud-screening): drop `no-content` frames, weight by duration instead of frame count, and divide synthetic speech time by total speech time.

| Rule | Default | Variable |
| - | - | - |
| Speech needed before any verdict | 4 s | `MIN_SPEECH_SECONDS` |
| Review at a synthetic share of at least | 50% | `REVIEW_SHARE` |
| ...once speech heard is at least | 8 s | `REVIEW_MIN_SPEECH_SECONDS` |
| Block at a synthetic share of at least | 90% | `BLOCK_SHARE` |
| ...once speech heard is at least | 8 s | `BLOCK_MIN_SPEECH_SECONDS` |
| ...and mean confidence of the synthetic speech is at least | 0.9 | `BLOCK_MIN_CONFIDENCE` |

- A live call waits for 8 s of speech before review, so one bad window cannot redirect it.
- After hang-up nothing can be redirected. A call with at least 4 s of speech and a share over the review bar is flagged `review` in the log with action `skipped`.
- **Review is final**, so block needs no more speech than review. A call that reaches the block share has already passed the review share, and it would be redirected at 8 s before a higher bar was ever reached. The router refuses to start if `BLOCK_MIN_SPEECH_SECONDS` is above `REVIEW_MIN_SPEECH_SECONDS` while block is on.
- Block is stricter on share (90% against 50%) and on confidence. Modulate recommends sending synthetic verdicts to a human who can read the transcript, so consider `BLOCK_SHARE=1.01` to turn block off. Then every call at or above the review share goes to a person.
- Confidence is the duration-weighted mean over the synthetic speech that is still in the timeline. A window that a later window replaced does not count.
- The API defines no thresholds. These are starting points. Tune them on your own labelled calls.

### Frame timing

The docs describe 4 second windows. The live API was observed to send **overlapping** windows: the first ends at 0.5 s, the next grow from the start of the call (0-1.5 s, 0-2.5 s, 0-3.5 s), then a 4 second window slides forward every second, and a last window ends at the end of the audio. The router depends on neither shape. It keeps one verdict per millisecond of audio from each frame's `start_time_ms` and `end_time_ms`:

- a newer speech frame replaces older verdicts where windows overlap, so nothing is double counted;
- a `no-content` frame only fills time no earlier frame covered. A later window that ends in silence can come back `no-content` over audio an earlier window already judged as speech, and it must not erase that evidence.

## When scoring fails

Every failure path has its own named policy: `allow`, `review` or `block`. Set it with `ON_<NAME>`.

| Failure | Triggered by | Default |
| - | - | - |
| `velma_unavailable` | Connect fails or times out, close `1011`, stream drops, any other failed handshake | review |
| `velma_auth` | Close `4001`, `4003` or `4004` | review |
| `velma_credits` | Close `4029` (out of credits) or `4031` (monthly limit) | review |
| `bad_audio` | Close `1003` or `4002` | review |
| `scoring_stall` | Audio flows but no frame returns for `STALL_TIMEOUT_SECONDS`, or the audio backlog fills | review |
| `velma_capacity` | Close `4030`, or no free local stream slot within `CAPACITY_WAIT_SECONDS` | allow |
| `no_speech` | Call ends with less than `MIN_SPEECH_SECONDS` of speech | allow |

Capacity defaults to `allow` because overflow is expected under load, and sending every overflow call to review would flood the queue. Those calls are marked **Not checked** on the dashboard.

Velma allows 3 concurrent streams per model by default. The router enforces `VELMA_MAX_STREAMS` (default 3) locally, so a fourth simultaneous call gets the capacity policy straight away instead of a rejected connection. Ask Modulate to raise your cap before raising this number.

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
| `DASHBOARD_TOKEN` | random | Sent as the `X-Dashboard-Token` header to `/api/calls`. At least 16 characters. A random one is printed at startup if it is unset or empty |
| `START_TIMEOUT_SECONDS` | `10` | A media socket that never sends Twilio's `start` message is closed after this long |
| `LOG_LEVEL` | `info` | One of `debug`, `info`, `warning`, `error`, `critical`. Safe at `debug`: the Velma key is masked, and the `< TEXT` and `< BINARY` frame lines that carry Twilio audio fragments and the stream token are dropped |
| `DB_PATH` | `calls.db` | SQLite call log |

Bad values stop startup with one readable list: a `VELMA_STREAM_URL` that is not `ws://` or `wss://`, `REVIEW_NUMBER` or `PROTECTED_NUMBER` that is not E.164 (`+14155550123`), zero for `STALL_TIMEOUT_SECONDS`, `FINISH_TIMEOUT_SECONDS`, `START_TIMEOUT_SECONDS`, `VELMA_CONNECT_TIMEOUT_SECONDS` or `MIN_SPEECH_SECONDS`, non-finite numbers, an unknown `LOG_LEVEL`. `.env` supports `export KEY=value` lines and `# comments` after a value. `HOLD_SECONDS` must be between 1 and 14400, a set `DASHBOARD_TOKEN` must be at least 16 characters, and `TWILIO_API_BASE` must be `https://`.

## Security

- **Velma key.** Lives in `.env` (gitignored) or the environment and never leaves the server. Velma's WebSocket URLs carry the key in the query string, so connection logs go through a logger that masks `api_key=` (checked at `LOG_LEVEL=debug` in the tests), and every error is scrubbed.
- **Webhook.** `/voice` rejects any request whose `X-Twilio-Signature` does not match. The signature code reproduces the worked example in Twilio's docs (`tests/test_twilio_auth.py`).
- **Media stream.** Twilio sends no form parameters on the WebSocket, so the signed `/voice` reply carries an HMAC token bound to the call SID with a 120 s lifetime. `/media` closes streams without a valid one.
- **Dashboard.** The API needs the token in the `X-Dashboard-Token` header. A token in the URL is refused, because query strings end up in access logs and browser history. The dashboard page reads it from the URL fragment (`/#token=...`), which is never sent to the server, and removes it from the address bar. A random one is generated when `DASHBOARD_TOKEN` is unset or empty, and a configured one must be at least 16 characters.
- **Idle sockets.** `/media` closes a socket that has not sent `start` within `START_TIMEOUT_SECONDS`, and a binary frame (Twilio only sends text) with code 1003.
- **Privacy.** No audio is stored. The log keeps verdict segments, decisions and the last four digits of the caller's number.
- Rotate any key that has been pasted into a chat, ticket or commit.

## Project layout

| File | Role |
| - | - |
| `src/call_router/policy.py` | Timeline, thresholds, decisions, failure policies. Pure code, no I/O |
| `src/call_router/velma.py` | Velma stream client, close-code mapping, concurrency pool |
| `src/call_router/session.py` | One call: audio queue, Velma stream, watchdog, actions |
| `src/call_router/app.py` | `/voice`, `/media`, `/api/calls`, dashboard |
| `src/call_router/twilio_auth.py` | Webhook signature and stream token |
| `src/call_router/actions.py` | TwiML for review and block, Twilio call update |
| `src/call_router/store.py` | SQLite call log |
| `src/call_router/dashboard.html` | The dashboard, one file, no build step |
| `src/call_router/config.py` | Every setting, read from the environment and validated |
| `src/call_router/__main__.py` | `call-router` entry point and `.env` loader |
| `src/call_router/mock_velma.py`, `replay.py` | Mock Velma and the Twilio replay |
| `docs/images/src/banner.html` | Source of the banner image |

## Tests

```bash
uv run pytest -q
```

150 tests in about 15 seconds, no network. They cover the timeline (including confidence of replaced windows), thresholds and their validation, config parsing (URLs, E.164 numbers, zero timeouts, log level, hold length, dashboard token length, an `https://` Twilio API base), the uvicorn frame-line filter against a real debug-level server, Twilio signing, TwiML and its XML escaping, `scrub` and the debug-log key check, the call log, the `.env` loader (inline comments, `export`), and end-to-end calls through the real HTTP and WebSocket stack against the mock Velma: human, synthetic with default thresholds (block), unsure synthetic (review), mid-call handoff, overlapping windows, early hang-up, outage, out of credits, concurrency limit, bad key, stall, silence, bad signature, bad token, dashboard auth, binary frames and idle sockets on `/media`.

## Verification status

| Verified | How |
| - | - |
| Decision rules, timeline math, failure policies, config, Twilio signature algorithm | Unit tests |
| Webhook, media stream, Velma client, actions, call log, dashboard, failure paths | End-to-end tests and replays against a **mock** Velma that follows the documented protocol, close codes and the observed window pattern |
| **Live Velma streaming** with `audio_format=mulaw`, 8000 Hz, mono, Twilio-sized 20 ms chunks | `call-router-replay <clip> --velma live` on three fixtures, 2026-12-01 and again on 2026-12-09 with the current defaults. The synthetic Piper clip: every speech window `synthetic` at 0.97, **blocked at 8.5 s** (it went to review at 8.5 s before the block thresholds were fixed). Both LibriVox clips: every speech window `non-synthetic` at 0.89 to 0.94, allowed. Velma also returns `no-content` frames for silence, so a quiet caller does not trip `scoring_stall` |

| Not yet verified | Why |
| - | - |
| A live Twilio call | The TwiML and call-update request follow Twilio's docs. No Twilio account was used. That includes `<Stop><Stream name=...>`: [Twilio documents](https://www.twilio.com/docs/voice/twiml/stream#stop-a-stream) stopping a named stream this way, but it was not seen working on a call |
| Accuracy on real phone calls | Three studio clips in a phone codec prove the pipeline, not detection quality. Test on your own labelled calls before trusting thresholds |
| Velma failure modes on the live API | Close codes follow the docs and are exercised against the mock only. Only the success path and a bad key (`4001`) were run live |

## Limits

- **Studio versus phone audio.** The fixtures are studio recordings converted to 8 kHz mu-law. Do not tune thresholds on them.
- **One speaker.** Only the caller's track is scored. Hold music or an IVR prompt on that track counts as speech.
- **Cost.** Every second of audio sent spends Velma credits. When credits run out, the `velma_credits` policy applies.
- **Review needs somewhere to go.** Without `REVIEW_NUMBER`, review calls wait in the Twilio queue `voice-review`, and someone has to answer it.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## Links

- [Velma docs](https://docs.modulate.ai) · [Synthetic Voice Detection](https://docs.modulate.ai/get-started/synthetic-voice-detection) · [Streaming API](https://docs.modulate.ai/api-reference/svd/streaming) · [Screen a call for voice fraud](https://docs.modulate.ai/get-started/voice-fraud-screening) · [Pricing](https://www.modulate.ai/api-pricing)
- [Modulate and Twilio](https://www.modulate.ai/blog/modulate-twilio) · [Twilio Media Streams](https://www.twilio.com/docs/voice/media-streams)
- Related Modulate repos: [velma-browser-streaming-example](https://github.com/modulate-ai/velma-browser-streaming-example) · [deepfake-detection-starter](https://github.com/modulate-ai/deepfake-detection-starter) · [velma-mcp](https://github.com/modulate-ai/velma-mcp)

## Licence

MIT. See [LICENSE](LICENSE). Velma is a trademark of Modulate. Twilio is a trademark of Twilio Inc. This project is not affiliated with or endorsed by Twilio Inc. Test clips are described in [fixtures/SOURCES.md](fixtures/SOURCES.md).
