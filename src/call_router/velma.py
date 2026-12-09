"""Client for Velma's synthetic voice detection streaming endpoint.

Protocol (docs.modulate.ai/api-reference/svd/streaming):

1. Connect with ``api_key``, ``audio_format``, ``sample_rate``, ``num_channels``
   in the query string.
2. Send audio as binary frames of any size.
3. Receive ``{"type": "frame", "frame": {...}}`` messages as windows complete.
4. Send an empty text frame to end the audio.
5. Receive ``{"type": "done", "duration_ms", "frame_count"}``, then the server closes.

Twilio audio is mu-law, 8 kHz, mono. Velma accepts ``mulaw`` directly, so the
bytes are forwarded unchanged with no transcoding.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from typing import AsyncIterator
from urllib.parse import urlencode

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake

from .policy import FailureKind, Frame

AUDIO_PARAMS = {"audio_format": "mulaw", "sample_rate": 8000, "num_channels": 1}

# Close codes from the Velma docs.
_CLOSE_KINDS: dict[int, FailureKind] = {
    1003: FailureKind.BAD_AUDIO,
    4002: FailureKind.BAD_AUDIO,
    4001: FailureKind.VELMA_AUTH,
    4003: FailureKind.VELMA_AUTH,
    4004: FailureKind.VELMA_AUTH,
    4029: FailureKind.VELMA_CREDITS,
    4031: FailureKind.VELMA_CREDITS,
    4030: FailureKind.VELMA_CAPACITY,
    1011: FailureKind.VELMA_UNAVAILABLE,
}



class VelmaError(Exception):
    """A scoring failure with the policy bucket it belongs to."""

    def __init__(self, kind: FailureKind, message: str):
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class Done:
    duration_ms: int
    frame_count: int


def scrub(text: str, api_key: str) -> str:
    """Remove the key (and any api_key=... value) from text before it is logged or stored."""
    if api_key:
        text = text.replace(api_key, "***")
    return re.sub(r"api_key=[^&\s\"']*", "api_key=***", text)


class _ScrubFilter(logging.Filter):
    """The websockets library logs the request line, query string included, at DEBUG.

    Connection logs go through this logger instead of ``websockets.client``, and every
    record has ``api_key=...`` masked before any handler sees it.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if message.startswith(("> BINARY", "< BINARY")):
            return False  # the library logs the first bytes of every frame. Never log caller audio.
        record.msg = re.sub(r"api_key=[^&\s\"']*", "api_key=***", message)
        record.args = ()
        return True


_WS_LOGGER = logging.getLogger("call_router.velma.websocket")
_WS_LOGGER.addFilter(_ScrubFilter())


def build_url(base: str, api_key: str) -> str:
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}{urlencode({'api_key': api_key, **AUDIO_PARAMS})}"


class VelmaStream:
    """One scoring stream. Use as ``async with``."""

    def __init__(self, url: str, api_key: str, connect_timeout_s: float):
        self._url = build_url(url, api_key)
        self._api_key = api_key
        self._connect_timeout_s = connect_timeout_s
        self._ws: ClientConnection | None = None
        self._last_error: str | None = None

    async def __aenter__(self) -> "VelmaStream":
        try:
            self._ws = await connect(
                self._url,
                open_timeout=self._connect_timeout_s,
                logger=_WS_LOGGER,
                max_size=1 << 20,
                ping_interval=20,
                ping_timeout=20,
            )
        except (OSError, TimeoutError, InvalidHandshake, asyncio.TimeoutError) as exc:
            raise VelmaError(
                FailureKind.VELMA_UNAVAILABLE,
                scrub(f"could not connect to Velma: {type(exc).__name__}", self._api_key),
            ) from None
        return self

    async def __aexit__(self, *exc_info) -> None:
        if self._ws is not None:
            await self._ws.close()

    async def send_audio(self, chunk: bytes) -> None:
        assert self._ws is not None
        try:
            await self._ws.send(chunk)
        except ConnectionClosed:
            raise self._closed_error() from None

    async def end_audio(self) -> None:
        """Tell Velma the audio is over so it flushes the last frames."""
        assert self._ws is not None
        try:
            await self._ws.send("")
        except ConnectionClosed:
            raise self._closed_error() from None

    async def events(self) -> AsyncIterator[Frame | Done]:
        """Yield frames, then Done. Raises VelmaError on any failure."""
        assert self._ws is not None
        got_done = False
        try:
            async for raw in self._ws:
                if isinstance(raw, bytes):
                    continue
                try:
                    message = _loads(raw)
                except ValueError:
                    continue
                kind = message.get("type")
                if kind == "frame":
                    try:
                        yield Frame.from_velma(message["frame"])
                    except (KeyError, TypeError, ValueError):
                        continue  # one malformed frame is not worth failing a call
                elif kind == "done":
                    got_done = True
                    yield Done(int(message.get("duration_ms", 0)), int(message.get("frame_count", 0)))
                elif kind == "error":
                    self._last_error = str(message.get("error", ""))
        except ConnectionClosed:
            pass
        if got_done:
            return
        raise self._closed_error()

    def _closed_error(self) -> VelmaError:
        ws = self._ws
        code = ws.close_code if ws is not None else None
        kind = _CLOSE_KINDS.get(code or 0, FailureKind.VELMA_UNAVAILABLE)
        detail = scrub(self._last_error or "", self._api_key)
        suffix = f": {detail}" if detail else ""
        return VelmaError(kind, f"Velma closed the stream with code {code}{suffix}")


def _loads(raw: str) -> dict:
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("not an object")
    return value


class StreamPool:
    """Caps concurrent Velma streams. Velma's default is 3 per model.

    A call that cannot get a slot within ``wait_s`` gets VELMA_CAPACITY, so the
    capacity policy decides what happens instead of a silent queue on a live call.
    """

    def __init__(self, max_streams: int, wait_s: float):
        self._sem = asyncio.Semaphore(max_streams)
        self._wait_s = wait_s
        self.max_streams = max_streams
        self.in_use = 0

    async def acquire(self) -> "_Slot":
        try:
            await asyncio.wait_for(self._sem.acquire(), self._wait_s)
        except asyncio.TimeoutError:
            raise VelmaError(
                FailureKind.VELMA_CAPACITY,
                f"all {self.max_streams} Velma stream slots are busy",
            ) from None
        self.in_use += 1
        return _Slot(self)

    def _release(self) -> None:
        self.in_use -= 1
        self._sem.release()


class _Slot:
    def __init__(self, pool: StreamPool):
        self._pool = pool
        self._released = False

    def release(self) -> None:
        if not self._released:
            self._released = True
            self._pool._release()
