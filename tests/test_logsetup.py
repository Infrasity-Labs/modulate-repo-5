import asyncio
import dataclasses
import json
import logging

import pytest
import websockets

from call_router import logsetup
from call_router.__main__ import build_server
from call_router.replay import _free_port

from conftest import make_settings

TOKEN_IN_START = "1999999999.deadbeefdeadbeefdeadbeefdeadbeef"


@pytest.fixture(autouse=True)
def clean_filters():
    logsetup.remove_log_filters()
    yield
    logsetup.remove_log_filters()


def record(msg: str) -> logging.LogRecord:
    return logging.LogRecord("uvicorn.error", logging.DEBUG, __file__, 1, msg, (), None)


@pytest.mark.parametrize("line", ["< TEXT '{\"event\": \"media\"}' [20 bytes]", "< BINARY ff ff ff [3 bytes]"])
def test_frame_lines_are_dropped(line):
    assert logsetup.DropFrameLines().filter(record(line)) is False


@pytest.mark.parametrize("line", ["Started server process [1]", "connection open", "> TEXT '{}' [2 bytes]", "= connection is OPEN"])
def test_other_lines_pass(line):
    assert logsetup.DropFrameLines().filter(record(line)) is True


def test_install_is_idempotent_and_removable():
    logsetup.install_log_filters()
    logsetup.install_log_filters()
    for name in logsetup.LOGGERS:
        assert logging.getLogger(name).filters.count(logsetup._FILTER) == 1
    logsetup.remove_log_filters()
    assert all(logsetup._FILTER not in logging.getLogger(n).filters for n in logsetup.LOGGERS)


async def debug_server_lines(install: bool, monkeypatch) -> list[str]:
    """Run the server main() builds at LOG_LEVEL=debug, send Twilio-style frames, return what handlers saw."""
    if not install:
        monkeypatch.setattr("call_router.__main__.install_log_filters", lambda: None)
    port = _free_port()
    settings = dataclasses.replace(make_settings(), host="127.0.0.1", port=port, log_level="debug")
    server = build_server(settings)
    seen: list[str] = []
    handler = logging.Handler()
    handler.emit = lambda r: seen.append(r.getMessage())
    logging.getLogger("uvicorn.error").addHandler(handler)  # after build_server, which resets uvicorn's handlers
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.02)
        async with websockets.connect(f"ws://127.0.0.1:{port}/media") as ws:
            await ws.send(json.dumps({"event": "connected"}))
            await ws.send(json.dumps({"event": "start", "start": {"callSid": "CA1", "customParameters": {"token": TOKEN_IN_START}}}))
            try:
                await asyncio.wait_for(ws.recv(), 3)
            except websockets.ConnectionClosed:
                pass
        await asyncio.sleep(0.1)
    finally:
        logging.getLogger("uvicorn.error").removeHandler(handler)
        server.should_exit = True
        await task
    return seen


async def test_the_server_main_builds_never_logs_frames_that_carry_the_stream_token(monkeypatch):
    seen = await debug_server_lines(True, monkeypatch)
    assert seen, "uvicorn logged nothing at debug, so this test proves nothing"
    assert not any(line.startswith(("< TEXT", "< BINARY")) for line in seen)
    assert TOKEN_IN_START[-12:] not in "\n".join(seen)


async def test_without_the_filter_the_same_run_does_leak_the_token(monkeypatch):
    seen = await debug_server_lines(False, monkeypatch)
    # the control: the websocket layer prints the head and tail of every frame, so the end of the token shows
    assert TOKEN_IN_START[-12:] in "\n".join(seen)
