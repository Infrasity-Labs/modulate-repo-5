"""End to end: signed webhook, media WebSocket, router, mock Velma, call log."""

import asyncio
import json

import httpx
import pytest
import websockets

from call_router.policy import Action, FailureKind
from call_router.twilio_auth import compute_signature

from conftest import audio


async def test_human_call_is_allowed_and_left_alone(rig):
    async with rig("human") as r:
        row = await r.play(12)
    assert row["decision"] == "allow" and row["status"] == "completed"
    assert row["share"] == 0 and row["speech_ms"] == 12000
    assert r.applied == [] and row["action_status"] == ""
    assert row["caller"] == "***0123"  # full number is never stored


async def test_unsure_synthetic_call_is_redirected_to_review_while_still_live(rig):
    async with rig("synthetic", mock_args={"confidence": 0.7}) as r:
        row = await r.play(30)
    assert row["decision"] == "review" and row["reason"] == "synthetic_share"
    assert row["action_status"] == "dry_run"
    [(sid, action, twiml)] = r.applied
    assert action == "review" and "<Enqueue>voice-review</Enqueue>" in twiml
    # acted at 8 s of audio, so scoring stopped long before 30 s
    assert row["speech_ms"] == 8000


async def test_long_clean_stretch_then_cloned_voice_joins(rig):
    async with rig("handoff", mock_args={"switch_at_ms": 10_000}) as r:
        row = await r.play(60)
    assert row["decision"] == "review"
    review = [e for e in row["events"] if e["action"] == "review"]
    assert review and review[0]["at_ms"] == 24_000  # first moment share reaches 50 percent


async def test_confident_synthetic_call_is_hung_up_on_with_the_default_thresholds(rig):
    async with rig("synthetic", mock_args={"confidence": 0.98}) as r:
        row = await r.play(30)
    assert row["decision"] == "block" and row["reason"] == "synthetic_high"
    assert row["speech_ms"] == 8000  # same bar as review, so block is reached before review can pre-empt it
    assert r.applied[0][1] == "block" and "<Hangup/>" in r.applied[0][2]


async def test_overlapping_windows_reach_the_same_decision(rig):
    async with rig("synthetic", hop_ms=1000) as r:
        row = await r.play(20)
    assert row["decision"] == "block"
    assert row["speech_ms"] == 8500  # first moment 8 s of speech is covered; overlap is not double counted


async def test_call_ending_before_a_live_decision_is_flagged_after_hangup(rig):
    async with rig("synthetic") as r:
        row = await r.play(5)  # one full window plus a trailing second: under the live bar
    assert row["decision"] == "review" and row["action_status"] == "skipped"
    assert r.applied == []  # nothing is sent to a finished call


# ---- every failure path has a named policy --------------------------------


async def test_velma_outage_mid_call_routes_to_review(rig):
    async with rig("outage", mock_args={"fail_after_ms": 6000}) as r:
        row = await r.play(20)
    assert row["decision"] == "review" and row["reason"] == FailureKind.VELMA_UNAVAILABLE.value
    assert row["unscreened"] and r.applied[0][1] == "review"


async def test_out_of_credits_follows_its_own_policy(rig):
    async with rig("credits") as r:
        assert (await r.play(8))["reason"] == "velma_credits"
    async with rig("credits", failure_actions={**_defaults(), FailureKind.VELMA_CREDITS: Action.BLOCK}) as r:
        row = await r.play(8)
    assert row["decision"] == "block" and r.applied[0][1] == "block"


async def test_velma_concurrency_limit_lets_the_call_through_unscreened(rig):
    async with rig("capacity") as r:
        row = await r.play(8)
    assert row["decision"] == "allow" and row["reason"] == "velma_capacity"
    assert row["unscreened"] and r.applied == []


async def test_bad_velma_key_is_reported_without_leaking_the_key(rig):
    secret = "sk-this-must-never-be-logged"
    async with rig("human", api_key=secret) as r:
        row = await r.play(8)
    assert row["reason"] == "velma_auth" and row["decision"] == "review"
    assert secret not in json.dumps(row)


async def test_local_stream_cap_applies_the_capacity_policy_to_the_extra_call(rig):
    async with rig("human", velma_max_streams=1, capacity_wait_s=0.1) as r:
        first = asyncio.create_task(r.play(8, speed=4))  # holds the only slot for about 2 s
        await asyncio.sleep(0.5)
        second = await r.play(8, speed=0)
        first = await first
    assert first["decision"] == "allow" and not first["unscreened"]
    assert second["reason"] == "velma_capacity" and second["unscreened"]
    assert r.mock.peak_active == 1


async def test_velma_that_never_answers_trips_the_stall_watchdog(rig):
    async with rig("stall", stall_timeout_s=1.0, finish_timeout_s=2.0) as r:
        row = await r.play(8, speed=4)
    assert row["reason"] == "scoring_stall" and row["decision"] == "review"


async def test_silent_call_ends_with_the_no_speech_policy(rig):
    async with rig("human", mock_args={"silent_until_ms": 60_000}) as r:
        row = await r.play(12)
    assert row["decision"] == "allow" and row["reason"] == "no_speech" and not row["unscreened"]


# ---- the Twilio edge --------------------------------------------------------


async def test_webhook_with_bad_signature_is_refused(rig):
    async with rig("human") as r:
        async with httpx.AsyncClient() as c:
            res = await c.post(
                f"{r.harness.base_url}/voice", data={"CallSid": "CA1"}, headers={"X-Twilio-Signature": "nope"}
            )
            missing = await c.post(f"{r.harness.base_url}/voice", data={"CallSid": "CA1"})
        assert res.status_code == 403 and missing.status_code == 403
        assert r.harness.app.state.store.recent() == []


async def test_webhook_twiml_starts_a_signed_inbound_stream(rig):
    async with rig("human", protected_number="+14155550199") as r:
        form = {"CallSid": "CA9", "From": "+14155550123"}
        sig = compute_signature(r.harness.settings.twilio_auth_token, f"{r.harness.base_url}/voice", form)
        async with httpx.AsyncClient() as c:
            res = await c.post(f"{r.harness.base_url}/voice", data=form, headers={"X-Twilio-Signature": sig})
    assert res.status_code == 200 and res.headers["content-type"].startswith("application/xml")
    assert 'track="inbound_track"' in res.text and "<Dial>+14155550199</Dial>" in res.text
    assert f'url="ws://127.0.0.1:{r.harness.port}/media"' in res.text


async def test_media_stream_without_a_valid_token_is_closed(rig):
    async with rig("human") as r:
        async with websockets.connect(f"ws://127.0.0.1:{r.harness.port}/media") as ws:
            await ws.send(json.dumps({"event": "start", "start": {"callSid": "CA1", "customParameters": {"token": "1.bad"}}}))
            with pytest.raises(websockets.ConnectionClosed) as closed:
                await asyncio.wait_for(ws.recv(), 3)
        assert closed.value.rcvd.code == 1008
        assert r.harness.app.state.store.recent() == [] and r.mock.connections == 0


async def test_binary_frame_on_the_media_socket_is_refused_cleanly(rig, caplog):
    async with rig("human") as r:
        async with websockets.connect(f"ws://127.0.0.1:{r.harness.port}/media") as ws:
            await ws.send(b"\x00\x01\x02")
            with pytest.raises(websockets.ConnectionClosed) as closed:
                await asyncio.wait_for(ws.recv(), 3)
    assert closed.value.rcvd.code == 1003  # not 1011: the handler must not crash
    assert "KeyError" not in caplog.text and "Traceback" not in caplog.text


async def test_media_socket_that_never_sends_start_is_closed(rig):
    async with rig("human", start_timeout_s=0.4) as r:
        async with websockets.connect(f"ws://127.0.0.1:{r.harness.port}/media") as ws:
            with pytest.raises(websockets.ConnectionClosed) as closed:
                await asyncio.wait_for(ws.recv(), 3)
    assert closed.value.rcvd.code == 1008


async def test_start_deadline_is_not_extended_by_traffic_that_is_not_start(rig):
    async with rig("human", start_timeout_s=0.6) as r:
        async with websockets.connect(f"ws://127.0.0.1:{r.harness.port}/media") as ws:
            async def chatter():
                while True:
                    await ws.send(json.dumps({"event": "connected"}))
                    await asyncio.sleep(0.1)

            task = asyncio.create_task(chatter())
            try:
                with pytest.raises(websockets.ConnectionClosed) as closed:
                    await asyncio.wait_for(ws.recv(), 3)
            finally:
                task.cancel()
    assert closed.value.rcvd.code == 1008


async def test_a_started_stream_is_not_subject_to_the_start_deadline(rig):
    async with rig("human", start_timeout_s=0.3) as r:
        row = await r.play(8, speed=4)  # takes about 2 s, far longer than the deadline
    assert row["decision"] == "allow"


async def test_an_unexpected_scoring_error_is_logged_without_traceback_or_key(rig, monkeypatch, caplog):
    from call_router import session

    key = "sk-must-not-appear-0123456789"

    async def boom(self):
        raise RuntimeError(f"cannot reach wss://x/y?api_key={key}")

    monkeypatch.setattr(session.VelmaStream, "__aenter__", boom)
    caplog.set_level("DEBUG")
    async with rig("human", api_key=key) as r:
        row = await r.play(8)
    assert row["decision"] == "review" and row["unscreened"]  # the failure policy still applies
    ours = [x for x in caplog.records if x.name == "call_router.session" and "unexpected" in x.getMessage()]
    assert ours and all(x.exc_info is None for x in ours)
    assert key not in caplog.text


async def test_dashboard_api_needs_the_token(rig):
    async with rig("human") as r:
        await r.play(8)
        base = r.harness.base_url
        token = r.harness.settings.dashboard_token
        async with httpx.AsyncClient() as c:
            assert (await c.get(f"{base}/api/calls")).status_code == 401
            assert (await c.get(f"{base}/api/calls", headers={"X-Dashboard-Token": "wrong"})).status_code == 401
            in_url = await c.get(f"{base}/api/calls", params={"token": token})  # the URL is not an accepted channel
            ok = await c.get(f"{base}/api/calls", headers={"X-Dashboard-Token": token})
            page = await c.get(f"{base}/")
    assert in_url.status_code == 401
    assert ok.status_code == 200 and len(ok.json()["calls"]) == 1
    assert page.status_code == 200 and "Call Screening" in page.text


def _defaults():
    from call_router.policy import DEFAULT_FAILURE_ACTIONS

    return dict(DEFAULT_FAILURE_ACTIONS)
