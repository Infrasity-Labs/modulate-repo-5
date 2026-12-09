import dataclasses
import xml.etree.ElementTree as ET

import pytest

from call_router.actions import STREAM_NAME, twiml_for, voice_twiml
from call_router.config import Settings
from call_router.policy import Action

SETTINGS = Settings(
    velma_api_key="k",
    twilio_auth_token="t",
    public_base_url="https://calls.example.com",
)


def parse(xml: str) -> ET.Element:
    return ET.fromstring(xml)  # raises if the TwiML is not well-formed


def stop_names(root: ET.Element) -> list[str]:
    return [s.get("name") for stop in root.iter("Stop") for s in stop.iter("Stream")]


def test_block_stops_the_stream_says_goodbye_and_hangs_up_in_that_order():
    root = parse(twiml_for(Action.BLOCK, SETTINGS))
    assert [child.tag for child in root] == ["Stop", "Say", "Hangup"]
    assert stop_names(root) == [STREAM_NAME]


def test_review_stops_the_stream_then_queues_or_dials():
    queued = parse(twiml_for(Action.REVIEW, SETTINGS))
    assert [c.tag for c in queued] == ["Stop", "Say", "Enqueue"] and queued.find("Enqueue").text == "voice-review"
    dialled = parse(twiml_for(Action.REVIEW, dataclasses.replace(SETTINGS, review_number="+14155550100")))
    assert [c.tag for c in dialled] == ["Stop", "Say", "Dial"] and dialled.find("Dial").text == "+14155550100"
    assert stop_names(queued) == stop_names(dialled) == [STREAM_NAME]


@pytest.mark.parametrize("action", [Action.ALLOW, Action.PENDING])
def test_no_twiml_for_actions_that_leave_the_call_alone(action):
    with pytest.raises(ValueError):
        twiml_for(action, SETTINGS)


def test_text_from_settings_cannot_break_out_of_the_xml():
    nasty = '</Say><Dial>+19999999999</Dial><Say>&"\''
    for action in (Action.BLOCK, Action.REVIEW):
        root = parse(twiml_for(action, dataclasses.replace(SETTINGS, block_message=nasty, review_message=nasty)))
        assert root.find("Dial") is None
        assert root.find("Say").text == nasty


def test_voice_twiml_names_the_stream_the_stop_verb_refers_to():
    root = parse(voice_twiml(SETTINGS, "tok"))
    (stream,) = root.iter("Stream")
    assert stream.get("name") == STREAM_NAME and stream.get("track") == "inbound_track"
    assert stream.get("url") == "wss://calls.example.com/media"


def test_voice_twiml_escapes_caller_token_and_greeting():
    settings = dataclasses.replace(SETTINGS, greeting='Hi <b>"you"</b> & co', protected_number="+1415<x>")
    root = parse(voice_twiml(settings, 'a"b<c>', caller='"><Hangup/>'))
    params = {p.get("name"): p.get("value") for p in root.iter("Parameter")}
    assert params == {"token": 'a"b<c>', "caller": '"><Hangup/>'}
    assert root.find("Hangup") is None
    assert root.find("Say").text == 'Hi <b>"you"</b> & co'
    assert root.find("Dial").text == "+1415<x>"


def test_voice_twiml_holds_the_caller_when_there_is_nowhere_to_send_them():
    root = parse(voice_twiml(dataclasses.replace(SETTINGS, hold_seconds=30, greeting=""), "tok"))
    assert root.find("Pause").get("length") == "30" and root.find("Say") is None
