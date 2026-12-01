"""A local server that speaks Velma's synthetic voice detection streaming protocol.

It exists so the router can be run and tested without a Velma key, a phone call
or credits. **It is not a detector.** Verdicts come from a scenario you pick,
never from the audio. Message shapes and close codes follow the Velma docs.

Scenarios:

    human      every speech window is non-synthetic
    synthetic  every speech window is synthetic
    handoff    non-synthetic until ``switch_at_ms``, then synthetic (a cloned voice joins mid-call)
    outage     the server closes with 1011 after ``fail_after_ms`` of audio
    credits    the server closes with 4029 right after connecting
    capacity   the server closes with 4030 right after connecting
    stall      the server accepts audio and never answers

``hop_ms`` selects window timing: ``None`` gives back-to-back 4 second windows
(the documented shape). A number reproduces what the live API was observed to
send: a first window ending at 0.5 s, then one ending every ``hop_ms`` that grows
from the start of the call to 4 seconds and then slides (0-0.5, 0-1.5, ... 0-3.5,
0.5-4.5, 1.5-5.5 ...), plus a final window ending at the end of the audio.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed

BYTES_PER_MS = 8  # mu-law, 8 kHz, mono
WINDOW_MS = 4000
SCENARIOS = ("human", "synthetic", "handoff", "outage", "credits", "capacity", "stall")
_CLOSE_ERRORS = {
    "credits": (4029, "Insufficient credits."),
    "capacity": (4030, "Concurrent request limit reached."),
}


@dataclass
class MockVelma:
    api_key: str = "mock-key"
    scenario: str = "human"
    hop_ms: int | None = None
    switch_at_ms: int = 10_000
    fail_after_ms: int = 6_000
    confidence: float = 0.96
    silent_until_ms: int = 0  # emit no-content windows before this point

    server: Server | None = None
    connections: int = 0
    active: int = 0
    peak_active: int = 0
    received_bytes: int = 0

    def __post_init__(self) -> None:
        if self.scenario not in SCENARIOS:
            raise ValueError(f"scenario must be one of {SCENARIOS}")

    @property
    def url(self) -> str:
        assert self.server is not None, "call start() first"
        port = self.server.sockets[0].getsockname()[1]
        return f"ws://127.0.0.1:{port}/api/velma-2-synthetic-voice-detection-streaming"

    async def start(self) -> "MockVelma":
        self.server = await serve(self._handle, "127.0.0.1", 0)
        return self

    async def stop(self) -> None:
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()

    def _window_start(self, end_ms: int) -> int:
        return max(0, end_ms - WINDOW_MS)

    def _verdict(self, start_ms: int, end_ms: int) -> str:
        if end_ms <= self.silent_until_ms:
            return "no-content"
        if self.scenario == "synthetic":
            return "synthetic"
        if self.scenario == "handoff":
            return "synthetic" if start_ms >= self.switch_at_ms else "non-synthetic"
        return "non-synthetic"

    async def _handle(self, ws: ServerConnection) -> None:
        self.connections += 1
        self.active += 1
        self.peak_active = max(self.peak_active, self.active)
        try:
            await self._serve(ws)
        except ConnectionClosed:
            pass
        finally:
            self.active -= 1

    async def _serve(self, ws: ServerConnection) -> None:
        query = parse_qs(urlsplit(ws.request.path).query)
        if query.get("api_key", [""])[0] != self.api_key:
            await ws.send(json.dumps({"type": "error", "error": "Invalid API key."}))
            await ws.close(4001)
            return
        if query.get("audio_format", [""])[0] != "mulaw" or query.get("sample_rate", [""])[0] != "8000":
            await ws.send(json.dumps({"type": "error", "error": "Unexpected audio parameters."}))
            await ws.close(1003)
            return
        if self.scenario in _CLOSE_ERRORS:
            code, text = _CLOSE_ERRORS[self.scenario]
            await ws.send(json.dumps({"type": "error", "error": text}))
            await ws.close(code)
            return

        received = 0
        next_end = 500 if self.hop_ms else WINDOW_MS
        frames = 0

        async def emit(start_ms: int, end_ms: int) -> None:
            nonlocal frames
            verdict = self._verdict(start_ms, end_ms)
            frames += 1
            await ws.send(
                json.dumps(
                    {
                        "type": "frame",
                        "frame": {
                            "start_time_ms": start_ms,
                            "end_time_ms": end_ms,
                            "verdict": verdict,
                            "confidence": 1.0 if verdict == "no-content" else self.confidence,
                        },
                    }
                )
            )

        async for message in ws:
            if isinstance(message, bytes):
                received += len(message)
                self.received_bytes += len(message)
                if self.scenario == "stall":
                    continue
                if self.scenario == "outage" and received // BYTES_PER_MS >= self.fail_after_ms:
                    await ws.send(json.dumps({"type": "error", "error": "Internal server error"}))
                    await ws.close(1011)
                    return
                while received // BYTES_PER_MS >= next_end:
                    await emit(self._window_start(next_end), next_end)
                    next_end += self.hop_ms or WINDOW_MS
                continue
            if message == "":
                if self.scenario == "stall":
                    continue
                duration_ms = received // BYTES_PER_MS
                last_end = next_end - (self.hop_ms or WINDOW_MS)
                if duration_ms > last_end:  # flush the trailing partial window
                    await emit(last_end if not self.hop_ms else max(0, duration_ms - WINDOW_MS), duration_ms)
                await ws.send(json.dumps({"type": "done", "duration_ms": duration_ms, "frame_count": frames}))
                await ws.close(1000)
                return


async def run_forever(host: str, port: int, mock: "MockVelma") -> None:
    mock.server = await serve(mock._handle, host, port)
    print(
        f"mock Velma ({mock.scenario}) on ws://{host}:{port}/api/velma-2-synthetic-voice-detection-streaming "
        f"api_key={mock.api_key}",
        flush=True,
    )
    await asyncio.Future()


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Run a mock Velma streaming server. Not a detector.")
    parser.add_argument("--port", type=int, default=9100)
    parser.add_argument("--scenario", choices=SCENARIOS, default="human")
    parser.add_argument("--api-key", default="mock-key")
    parser.add_argument("--hop-ms", type=int, default=None)
    args = parser.parse_args()
    try:
        asyncio.run(run_forever("127.0.0.1", args.port, MockVelma(args.api_key, args.scenario, args.hop_ms)))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
