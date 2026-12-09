"""Replay a recorded call through the real router, the way Twilio would send it.

    call-router-replay fixtures/synthetic-1-8k-mulaw.wav
    call-router-replay fixtures/real-1-8k-mulaw.wav --scenario human
    call-router-replay fixtures/synthetic-1-8k-mulaw.wav --calls 5     # more calls than Velma slots

The replay starts the router and, by default, a mock Velma server in this
process. It then acts as Twilio: it signs and posts the /voice webhook, reads
the TwiML, opens the media WebSocket and streams the file as 20 ms mu-law
chunks with ``start`` and ``stop`` events. Actions the router would send to
Twilio are printed instead (dry run).

With ``--velma live`` the audio goes to the real Velma API (needs VELMA_API_KEY,
spends credits) and the verdicts come from the real model.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import dataclasses
import json
import os
import socket
import struct
import sys
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx
import uvicorn
import websockets

from .actions import CallActions
from .app import create_app
from .config import VELMA_STREAM_URL, Settings
from .mock_velma import SCENARIOS, MockVelma
from .store import CallStore
from .twilio_auth import compute_signature

CHUNK_BYTES = 160  # 20 ms of 8 kHz mu-law, what Twilio sends per media message
DEMO_AUTH_TOKEN = "replay-demo-auth-token"
WAVE_FORMAT_MULAW = 7


def read_mulaw(path: Path) -> bytes:
    """Raw mu-law bytes from a .wav (mu-law, 8 kHz, mono) or a headerless file."""
    data = path.read_bytes()
    if data[:4] != b"RIFF":
        return data
    pos = 12
    fmt: tuple[int, int, int] | None = None
    while pos + 8 <= len(data):
        chunk_id, size = data[pos : pos + 4], struct.unpack("<I", data[pos + 4 : pos + 8])[0]
        body = data[pos + 8 : pos + 8 + size]
        if chunk_id == b"fmt ":
            tag, channels, rate = struct.unpack("<HHI", body[:8])
            fmt = (tag, channels, rate)
        elif chunk_id == b"data":
            if fmt != (WAVE_FORMAT_MULAW, 1, 8000):
                raise ValueError(
                    f"{path.name} is not 8 kHz mono mu-law. Convert it with:\n"
                    f"  ffmpeg -i {path.name} -ac 1 -ar 8000 -c:a pcm_mulaw out.wav"
                )
            return body
        pos += 8 + size + (size & 1)
    raise ValueError(f"{path.name} has no audio data")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _parse_twiml(twiml: str) -> tuple[str, dict[str, str]]:
    root = ET.fromstring(twiml)
    stream = root.find("./Start/Stream")
    if stream is None:
        raise ValueError("the /voice TwiML has no <Start><Stream>")
    return stream.attrib["url"], {p.attrib["name"]: p.attrib["value"] for p in stream.findall("Parameter")}


async def run_call(
    app,
    settings: Settings,
    audio: bytes,
    *,
    call_sid: str,
    base_url: str,
    speed: float = 1.0,
    caller: str = "+14155550123",
    hang_up_on_action: bool = True,
    dashboard_token: str = "",
) -> dict:
    """Play one call. Returns the stored call row once the router has finished it.

    ``app`` is the in-process router (and gives access to events and the store). Pass
    ``None`` to drive a router that is already running at ``base_url``; the call row is
    then read through its dashboard API with ``dashboard_token``.
    """
    form = {"CallSid": call_sid, "From": caller, "To": "+14155550100", "CallStatus": "ringing"}
    signature = compute_signature(settings.twilio_auth_token, f"{settings.public_base_url}/voice", form)
    async with httpx.AsyncClient() as client:
        response = await client.post(f"{base_url}/voice", data=form, headers={"X-Twilio-Signature": signature})
    response.raise_for_status()
    stream_url, params = _parse_twiml(response.text)

    acted = asyncio.Event()

    def on_event(event: dict) -> None:
        if event["call_sid"] == call_sid and event["type"] == "action":
            acted.set()

    if app is not None:
        app.state.listeners.append(on_event)
    delay = 0.02 / speed if speed > 0 else 0
    stream_sid = "MZ" + call_sid[2:]
    try:
        async with websockets.connect(stream_url) as ws:
            await ws.send(json.dumps({"event": "connected", "protocol": "Call", "version": "1.0.0"}))
            await ws.send(
                json.dumps(
                    {
                        "event": "start",
                        "sequenceNumber": "1",
                        "streamSid": stream_sid,
                        "start": {
                            "streamSid": stream_sid,
                            "callSid": call_sid,
                            "tracks": ["inbound"],
                            "mediaFormat": {"encoding": "audio/x-mulaw", "sampleRate": 8000, "channels": 1},
                            "customParameters": params,
                        },
                    }
                )
            )
            for i, offset in enumerate(range(0, len(audio), CHUNK_BYTES)):
                if hang_up_on_action and acted.is_set():
                    break  # the router redirected or ended the call, Twilio stops the stream
                chunk = audio[offset : offset + CHUNK_BYTES]
                await ws.send(
                    json.dumps(
                        {
                            "event": "media",
                            "streamSid": stream_sid,
                            "media": {
                                "track": "inbound",
                                "chunk": str(i + 1),
                                "timestamp": str(i * 20),
                                "payload": base64.b64encode(chunk).decode(),
                            },
                        }
                    )
                )
                await (asyncio.sleep(delay) if delay else asyncio.sleep(0))
            await ws.send(json.dumps({"event": "stop", "streamSid": stream_sid, "stop": {"callSid": call_sid}}))
    finally:
        if app is not None:
            app.state.listeners.remove(on_event)

    async with httpx.AsyncClient() as client:
        for _ in range(600):
            if app is not None:
                row = app.state.store.get(call_sid)
            else:
                res = await client.get(
                    f"{base_url}/api/calls/{call_sid}", headers={"X-Dashboard-Token": dashboard_token}
                )
                row = res.json() if res.status_code == 200 else None
            if row and row["status"] == "completed":
                return row
            await asyncio.sleep(0.05)
    raise TimeoutError(f"call {call_sid} did not complete")


class RouterHarness:
    """The router (and optionally a mock Velma) running in this process."""

    def __init__(self, settings: Settings, mock: MockVelma | None = None, *, api_key: str | None = None):
        self._base_settings = settings
        self.mock = mock
        self._api_key = api_key  # override the key sent to the mock, to test auth failures
        self.port = _free_port()
        self.applied: list[tuple[str, str, str]] = []
        self._server: uvicorn.Server | None = None
        self._task: asyncio.Task | None = None

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    async def __aenter__(self) -> "RouterHarness":
        settings = self._base_settings
        if self.mock:
            await self.mock.start()
            settings = dataclasses.replace(settings, velma_url=self.mock.url, velma_api_key=self._api_key or self.mock.api_key)
        self.settings = dataclasses.replace(
            settings,
            public_base_url=self.base_url,
            twilio_auth_token=settings.twilio_auth_token or DEMO_AUTH_TOKEN,
            twilio_account_sid="",  # replay never calls Twilio
        )
        actions = CallActions(self.settings)
        actions.on_dry_run = lambda sid, action, twiml: self.applied.append((sid, action.value, twiml))
        self.app = create_app(self.settings, store=CallStore(self.settings.db_path), actions=actions)
        config = uvicorn.Config(
            self.app,
            host="127.0.0.1",
            port=self.port,
            log_level="warning",
            ws_max_size=self.settings.max_message_bytes,
            lifespan="on",
        )
        self._server = uvicorn.Server(config)
        self._task = asyncio.create_task(self._server.serve())
        while not self._server.started:
            if self._task.done():
                self._task.result()
            await asyncio.sleep(0.02)
        return self

    async def __aexit__(self, *exc_info) -> None:
        assert self._server is not None and self._task is not None
        self._server.should_exit = True
        await self._task
        if self.mock:
            await self.mock.stop()


def _fmt_s(ms: int) -> str:
    return f"{ms / 1000:5.1f}s"


def _printer(label: str, call_sid: str):
    def on_event(event: dict) -> None:
        if event["call_sid"] != call_sid:
            return
        kind = event["type"]
        if kind == "frame":
            f = event["frame"]
            print(
                f"{label} frame {_fmt_s(f['start_ms'])}-{_fmt_s(f['end_ms'])}  {f['verdict']:<13} "
                f"conf {f['confidence']:.2f}  | synthetic share {event['share']:.0%} of {event['speech_ms'] / 1000:.1f}s speech"
                f"  -> {event['action']}"
            )
        elif kind == "decision":
            print(f"{label} DECISION {event['action'].upper()}  ({event['reason']}) {event['detail']}")
        elif kind == "failure":
            print(f"{label} FAILURE  {event['kind']}: {event['detail']}  -> policy {event['action'].upper()}")
        elif kind == "action":
            print(f"{label} ACTION   {event['action']} on the live call: {event['status']}")

    return on_event


def _infer_scenario(path: Path) -> str:
    name = path.name.lower()
    return "synthetic" if "synthetic" in name else "human"


def _print_results(results: list[dict], applied: list[tuple[str, str, str]]) -> None:
    print("\nResult")
    for n, row in enumerate(results):
        print(
            f"  call {n + 1}: {row['decision'].upper():<7} reason={row['reason']:<18} "
            f"synthetic share {row['share']:.0%} of {row['speech_ms'] / 1000:.1f}s speech"
            f"{'  UNSCREENED' if row['unscreened'] else ''}  action={row['action_status'] or 'none'}"
        )
        for sid, _, twiml in applied:
            if sid == row["call_sid"]:
                print(f"          would send to Twilio: {twiml}")


async def _remote(args: argparse.Namespace, audio: bytes) -> int:
    """Drive a router that is already running, so its dashboard fills up."""
    auth_token = os.environ.get("TWILIO_AUTH_TOKEN", "")
    dashboard_token = os.environ.get("DASHBOARD_TOKEN", "")
    if not auth_token or not dashboard_token:
        print("Set TWILIO_AUTH_TOKEN and DASHBOARD_TOKEN to the router's values.", file=sys.stderr)
        return 2
    settings = Settings(
        velma_api_key="unused",
        public_base_url=os.environ.get("PUBLIC_BASE_URL", args.router).rstrip("/"),
        twilio_auth_token=auth_token,
    )
    speed = args.speed if args.speed is not None else 1.0
    print(f"Replaying {len(audio) / 8000:.1f}s of audio to {args.router}, {args.calls} call(s), speed {speed}x")
    runs = [
        run_call(
            None,
            settings,
            audio,
            call_sid=f"CA{uuid.uuid4().hex}",
            base_url=args.router.rstrip("/"),
            speed=speed,
            dashboard_token=dashboard_token,
        )
        for _ in range(args.calls)
    ]
    _print_results(await asyncio.gather(*runs), [])
    return 0


async def _main(args: argparse.Namespace) -> int:
    path = Path(args.audio)
    audio = read_mulaw(path)
    if args.router:
        return await _remote(args, audio)
    base = Settings(
        velma_api_key=os.environ.get("VELMA_API_KEY", ""),
        velma_url=os.environ.get("VELMA_STREAM_URL", VELMA_STREAM_URL),
        velma_max_streams=args.max_streams,
        db_path=":memory:",
        stall_timeout_s=args.stall_timeout,
        finish_timeout_s=args.finish_timeout,
    )
    if args.velma == "live":
        if not base.velma_api_key:
            print("VELMA_API_KEY is not set. Live replay needs a real key.", file=sys.stderr)
            return 2
        print("Live mode: audio goes to the real Velma API and spends credits.")
        mock = None
        speed = args.speed if args.speed is not None else 1.0
    else:
        scenario = _infer_scenario(path) if args.scenario == "auto" else args.scenario
        mock = MockVelma(scenario=scenario, hop_ms=args.hop_ms, confidence=args.confidence)
        speed = args.speed if args.speed is not None else 20.0
        print(
            f"Mock Velma, scenario '{scenario}'. The mock returns scripted verdicts, it does not analyse the audio."
        )

    async with RouterHarness(base, mock) as harness:
        print(f"Replaying {path.name}: {len(audio) / 8000:.1f}s of 8 kHz mu-law, {args.calls} call(s)\n")
        tasks = []
        for n in range(args.calls):
            sid = f"CA{n + 1:032x}"
            label = f"[call {n + 1}]" if args.calls > 1 else "[call]"
            harness.app.state.listeners.append(_printer(label, sid))
            tasks.append(
                run_call(
                    harness.app,
                    harness.settings,
                    audio,
                    call_sid=sid,
                    base_url=harness.base_url,
                    speed=speed,
                )
            )
        results = await asyncio.gather(*tasks)

    _print_results(results, harness.applied)
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Replay a recorded call through the router.")
    parser.add_argument("audio", help="8 kHz mono mu-law .wav, or a raw .ulaw file")
    parser.add_argument("--velma", choices=("mock", "live"), default="mock")
    parser.add_argument("--scenario", choices=("auto", *SCENARIOS), default="auto", help="mock only")
    parser.add_argument("--hop-ms", type=int, default=None, help="mock only: overlapping windows every N ms")
    parser.add_argument("--confidence", type=float, default=0.96, help="mock only: confidence of every speech window")
    parser.add_argument("--speed", type=float, default=None, help="playback speed, 1 is real time (default 20 mock, 1 live)")
    parser.add_argument("--router", metavar="URL", help="drive a router that is already running (needs TWILIO_AUTH_TOKEN, DASHBOARD_TOKEN)")
    parser.add_argument("--calls", type=int, default=1, help="play this many copies at once")
    parser.add_argument("--max-streams", type=int, default=3, help="Velma stream slots the router may use")
    parser.add_argument("--stall-timeout", type=float, default=20.0)
    parser.add_argument("--finish-timeout", type=float, default=10.0)
    args = parser.parse_args()
    try:
        raise SystemExit(asyncio.run(_main(args)))
    except (ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2)


if __name__ == "__main__":
    main()
