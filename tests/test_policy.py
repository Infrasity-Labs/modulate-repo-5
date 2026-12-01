import pytest

from call_router.policy import (
    Action,
    Decision,
    FailureKind,
    Frame,
    Policy,
    Thresholds,
    Timeline,
)


def frame(start, end, verdict="synthetic", confidence=0.95):
    return Frame(start, end, verdict, confidence)


def timeline(*frames):
    t = Timeline()
    for f in frames:
        t.add(f)
    return t


class TestTimeline:
    def test_silence_is_not_speech(self):
        ev = timeline(frame(0, 4000, "no-content", 1.0), frame(4000, 8000, "synthetic")).evidence()
        assert ev.speech_ms == 4000
        assert ev.share == 1.0

    def test_share_is_weighted_by_duration_not_frame_count(self):
        # a full 4 s human window and a 1 s synthetic tail: 20 percent, not 50
        ev = timeline(frame(0, 4000, "non-synthetic"), frame(4000, 5000, "synthetic")).evidence()
        assert ev.share == pytest.approx(0.2)

    def test_no_speech_gives_zero_share(self):
        ev = timeline(frame(0, 4000, "no-content", 1.0)).evidence()
        assert ev.speech_ms == 0 and ev.share == 0.0

    def test_overlapping_windows_are_not_double_counted(self):
        # windows ending every second, each up to 4 s long, all synthetic
        t = timeline(*(frame(max(0, e - 4000), e) for e in range(1000, 9000, 1000)))
        ev = t.evidence()
        assert ev.speech_ms == 8000
        assert ev.synthetic_ms == 8000

    def test_newer_overlapping_frame_replaces_older_verdict(self):
        t = timeline(frame(0, 4000, "synthetic"), frame(2000, 6000, "non-synthetic"))
        assert t.segments() == [(0, 2000, "synthetic"), (2000, 6000, "non-synthetic")]
        assert t.evidence().synthetic_ms == 2000

    def test_new_frame_inside_old_one_splits_it(self):
        t = timeline(frame(0, 6000, "synthetic"), frame(2000, 3000, "non-synthetic"))
        assert t.segments() == [(0, 2000, "synthetic"), (2000, 3000, "non-synthetic"), (3000, 6000, "synthetic")]
        assert t.evidence().speech_ms == 6000
        assert t.evidence().synthetic_ms == 5000

    def test_new_frame_can_swallow_several_old_ones(self):
        t = timeline(frame(0, 1000), frame(1000, 2000, "non-synthetic"), frame(2000, 3000), frame(500, 2500, "non-synthetic"))
        assert t.segments() == [(0, 500, "synthetic"), (500, 2500, "non-synthetic"), (2500, 3000, "synthetic")]
        assert t.evidence().synthetic_ms == 1000

    def test_silence_never_erases_speech_judged_by_an_earlier_window(self):
        # seen live: a later window that ends in silence comes back no-content over audio already judged
        t = timeline(frame(0, 3500, "non-synthetic"), frame(500, 4500, "no-content", 1.0))
        assert t.segments() == [(0, 3500, "non-synthetic"), (3500, 4500, "no-content")]
        assert t.evidence().speech_ms == 3500

    def test_silence_fills_only_the_gaps_between_speech(self):
        t = timeline(frame(0, 1000), frame(2000, 3000), frame(0, 4000, "no-content", 1.0))
        assert t.segments() == [(0, 1000, "synthetic"), (1000, 2000, "no-content"), (2000, 3000, "synthetic"), (3000, 4000, "no-content")]
        assert t.evidence().speech_ms == 2000

    def test_touching_runs_with_the_same_verdict_are_merged(self):
        # live windows overlap, so the raw pieces are many and tiny
        t = timeline(*(frame(max(0, e - 4000), e) for e in range(1000, 9000, 1000)))
        assert t.segments() == [(0, 8000, "synthetic")]

    def test_speech_replaces_earlier_silence(self):
        t = timeline(frame(0, 4000, "no-content", 1.0), frame(1000, 3000))
        assert t.evidence().speech_ms == 2000

    def test_mean_confidence_is_over_synthetic_frames_only(self):
        ev = timeline(frame(0, 4000, "synthetic", 0.8), frame(4000, 8000, "non-synthetic", 0.99), frame(8000, 12000, "synthetic", 1.0)).evidence()
        assert ev.mean_synthetic_confidence == pytest.approx(0.9)


class TestFrameParsing:
    def test_velma_payload(self):
        f = Frame.from_velma({"start_time_ms": 0, "end_time_ms": 4000, "verdict": "synthetic", "confidence": 0.9732})
        assert f == Frame(0, 4000, "synthetic", 0.9732)

    @pytest.mark.parametrize(
        "payload",
        [
            {"start_time_ms": 0, "end_time_ms": 4000, "verdict": "maybe", "confidence": 0.5},
            {"start_time_ms": 4000, "end_time_ms": 4000, "verdict": "synthetic", "confidence": 0.5},
            {"start_time_ms": 0, "verdict": "synthetic", "confidence": 0.5},
        ],
    )
    def test_bad_payloads_are_rejected(self, payload):
        with pytest.raises((ValueError, KeyError)):
            Frame.from_velma(payload)


def evidence(*frames):
    return timeline(*frames).evidence()


class TestDecisions:
    policy = Policy()

    def test_pending_until_minimum_speech(self):
        d = self.policy.evaluate(evidence(frame(0, 3000)))
        assert d.action is Action.PENDING and not d.final

    def test_human_speech_is_allowed_but_not_final(self):
        d = self.policy.evaluate(evidence(frame(0, 4000, "non-synthetic"), frame(4000, 8000, "non-synthetic")))
        assert d.action is Action.ALLOW and not d.final

    def test_one_synthetic_window_does_not_redirect_a_live_call(self):
        d = self.policy.evaluate(evidence(frame(0, 4000, "synthetic")))
        assert d.action is Action.ALLOW and not d.final

    def test_review_needs_review_min_speech_and_share(self):
        d = self.policy.evaluate(evidence(frame(0, 4000), frame(4000, 8000)))
        assert d.action is Action.REVIEW and d.final

    def test_share_just_below_threshold_is_allowed(self):
        # 8 s speech, 3.9 s synthetic = 48.75 percent
        d = self.policy.evaluate(evidence(frame(0, 3900), frame(3900, 8000, "non-synthetic")))
        assert d.action is Action.ALLOW

    def test_block_needs_share_speech_and_confidence(self):
        long_synthetic = [frame(i * 4000, (i + 1) * 4000, "synthetic", 0.97) for i in range(4)]
        d = self.policy.evaluate(evidence(*long_synthetic))
        assert d.action is Action.BLOCK and d.final

    def test_high_share_with_low_confidence_is_review_not_block(self):
        frames = [frame(i * 4000, (i + 1) * 4000, "synthetic", 0.7) for i in range(4)]
        assert self.policy.evaluate(evidence(*frames)).action is Action.REVIEW

    def test_high_share_with_short_speech_is_review_not_block(self):
        frames = [frame(i * 4000, (i + 1) * 4000, "synthetic", 0.99) for i in range(3)]
        assert self.policy.evaluate(evidence(*frames)).action is Action.REVIEW

    def test_block_can_be_disabled_with_share_above_one(self):
        policy = Policy(Thresholds(block_share=1.01))
        frames = [frame(i * 4000, (i + 1) * 4000, "synthetic", 0.99) for i in range(6)]
        assert policy.evaluate(evidence(*frames)).action is Action.REVIEW

    def test_after_hangup_a_single_synthetic_window_is_flagged_for_review(self):
        d = self.policy.evaluate(evidence(frame(0, 4000, "synthetic")), call_ended=True)
        assert d.action is Action.REVIEW

    def test_after_hangup_too_little_speech_uses_the_no_speech_policy(self):
        d = self.policy.evaluate(evidence(frame(0, 2000, "synthetic")), call_ended=True)
        assert d.failure is FailureKind.NO_SPEECH and d.action is Action.ALLOW


class TestFailurePolicies:
    def test_every_failure_kind_has_a_default(self):
        policy = Policy()
        for kind in FailureKind:
            assert isinstance(policy.on_failure(kind, "x"), Decision)

    def test_overflow_calls_pass_through_by_default_and_outages_go_to_review(self):
        policy = Policy()
        assert policy.on_failure(FailureKind.VELMA_CAPACITY, "").action is Action.ALLOW
        outage = policy.on_failure(FailureKind.VELMA_UNAVAILABLE, "")
        assert outage.action is Action.REVIEW and outage.final

    def test_failure_actions_are_configurable_per_kind(self):
        policy = Policy(failure_actions={FailureKind.VELMA_CREDITS: Action.BLOCK})
        assert policy.on_failure(FailureKind.VELMA_CREDITS, "").action is Action.BLOCK
        assert policy.on_failure(FailureKind.VELMA_UNAVAILABLE, "").action is Action.REVIEW  # default kept


class TestThresholdValidation:
    @pytest.mark.parametrize(
        "kwargs",
        [
            {"review_share": 0},
            {"review_share": 0.8, "block_share": 0.7},
            {"min_speech_ms": 9000, "review_min_speech_ms": 8000},
            {"review_min_speech_ms": 20000, "block_min_speech_ms": 16000},
        ],
    )
    def test_inconsistent_thresholds_are_rejected(self, kwargs):
        with pytest.raises(ValueError):
            Thresholds(**kwargs).validate()
