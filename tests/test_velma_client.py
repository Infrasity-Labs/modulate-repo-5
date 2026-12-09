import logging

from call_router.mock_velma import MockVelma
from call_router.velma import VelmaStream, scrub

KEY = "sk-live-0123456789abcdef"


def test_scrub_removes_the_key_and_any_api_key_parameter():
    text = f"failed wss://h/p?api_key={KEY}&x=1 and again {KEY}"
    clean = scrub(text, KEY)
    assert KEY not in clean and "api_key=***" in clean and "x=1" in clean
    assert "other-secret" not in scrub("api_key=other-secret", "")  # even when the key itself is unknown


def test_scrub_leaves_ordinary_text_alone():
    assert scrub("connection closed with code 1011", KEY) == "connection closed with code 1011"


async def test_the_key_never_reaches_a_log_handler_even_at_debug(caplog):
    caplog.set_level(logging.DEBUG)
    mock = await MockVelma(api_key=KEY).start()
    try:
        async with VelmaStream(mock.url, KEY, 5.0) as stream:
            await stream.send_audio(b"\xff" * 1600)
            await stream.end_audio()
            async for _ in stream.events():
                pass
    finally:
        await mock.stop()
    # Only the router's own connection is checked. The mock Velma server in this process logs its side too.
    ours = [r for r in caplog.records if r.name.startswith("call_router")]
    handshake = [r for r in ours if "GET" in r.getMessage()]
    assert handshake, "the websocket library logged no request line, so this test proves nothing"
    assert not any(KEY in r.getMessage() for r in ours)
    assert any("api_key=***" in r.getMessage() for r in handshake)
    assert not any("BINARY" in r.getMessage() for r in ours)  # caller audio bytes are not logged either
