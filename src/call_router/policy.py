"""Decision engine: turns Velma frame verdicts into allow, review or block.

Pure functions and small classes only. No network, no clock, no I/O, so every
rule can be tested with plain frames.

Velma returns one verdict per analysis window: ``synthetic``, ``non-synthetic``
or ``no-content`` (silence). The engine follows Modulate's fraud-screening
guide:

* drop ``no-content`` frames, they are silence and dilute the result;
* weight by duration, not by frame count;
* divide synthetic speech time by total speech time.

Frame timing is never assumed. The docs describe 4 second windows, and the
browser example shows overlapping windows arriving about every second. The
``Timeline`` below works with both: it keeps one verdict per millisecond of
audio and lets a newer frame replace an older one where they overlap.
"""

from __future__ import annotations

import enum
import math
from dataclasses import dataclass, field
from typing import Mapping

SYNTHETIC = "synthetic"
NON_SYNTHETIC = "non-synthetic"
NO_CONTENT = "no-content"
VERDICTS = (SYNTHETIC, NON_SYNTHETIC, NO_CONTENT)


class Action(str, enum.Enum):
    PENDING = "pending"  # not enough speech heard yet
    ALLOW = "allow"
    REVIEW = "review"
    BLOCK = "block"


class FailureKind(str, enum.Enum):
    """Every way scoring can fail. Each one has its own configurable action."""

    VELMA_UNAVAILABLE = "velma_unavailable"  # connect failed, 1011, dropped stream
    VELMA_AUTH = "velma_auth"  # 4001, 4003, 4004: key missing, invalid or no access
    VELMA_CAPACITY = "velma_capacity"  # 4030, or no free local stream slot
    VELMA_CREDITS = "velma_credits"  # 4029 out of credits, 4031 monthly limit
    BAD_AUDIO = "bad_audio"  # 1003, 4002: Velma rejected the audio
    SCORING_STALL = "scoring_stall"  # audio flows but no frame comes back
    NO_SPEECH = "no_speech"  # call ended before enough speech was heard


DEFAULT_FAILURE_ACTIONS: Mapping[FailureKind, Action] = {
    # Cannot score: send to a person rather than trust or reject blindly.
    FailureKind.VELMA_UNAVAILABLE: Action.REVIEW,
    FailureKind.VELMA_AUTH: Action.REVIEW,
    FailureKind.VELMA_CREDITS: Action.REVIEW,
    FailureKind.BAD_AUDIO: Action.REVIEW,
    FailureKind.SCORING_STALL: Action.REVIEW,
    # Expected under load. Routing every overflow call to review would flood
    # the queue, so overflow calls pass through and are logged as unscreened.
    FailureKind.VELMA_CAPACITY: Action.ALLOW,
    # Nothing was said, so there is nothing to flag.
    FailureKind.NO_SPEECH: Action.ALLOW,
}


@dataclass(frozen=True)
class Frame:
    start_ms: int
    end_ms: int
    verdict: str
    confidence: float

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    @classmethod
    def from_velma(cls, payload: Mapping) -> "Frame":
        """Parse the ``frame`` object of a Velma streaming message."""
        frame = cls(
            start_ms=int(payload["start_time_ms"]),
            end_ms=int(payload["end_time_ms"]),
            verdict=str(payload["verdict"]),
            confidence=float(payload["confidence"]),
        )
        if frame.verdict not in VERDICTS:
            raise ValueError(f"unknown verdict {frame.verdict!r}")
        if frame.end_ms <= frame.start_ms:
            raise ValueError("frame has no duration")
        return frame


@dataclass(frozen=True)
class Evidence:
    speech_ms: int
    synthetic_ms: int
    speech_frames: int  # frames received that held speech
    mean_synthetic_confidence: float  # duration-weighted, over synthetic speech still in the timeline; 0 if none

    @property
    def share(self) -> float:
        """Synthetic share of speech time, 0.0 when there is no speech."""
        return self.synthetic_ms / self.speech_ms if self.speech_ms else 0.0


@dataclass
class _Segment:
    start: int
    end: int
    verdict: str
    confidence: float = 0.0


class Timeline:
    """One verdict per millisecond of audio. A newer speech frame replaces older verdicts."""

    def __init__(self) -> None:
        self._segments: list[_Segment] = []  # sorted, non-overlapping
        self._speech_ms = 0
        self._synthetic_ms = 0
        self._speech_frames = 0
        self._synthetic_conf_ms = 0.0  # sum of confidence x milliseconds over synthetic segments

    def _count(self, seg: _Segment, sign: int) -> None:
        if seg.verdict == NO_CONTENT:
            return
        length = seg.end - seg.start
        self._speech_ms += sign * length
        if seg.verdict == SYNTHETIC:
            self._synthetic_ms += sign * length
            self._synthetic_conf_ms += sign * length * seg.confidence

    def add(self, frame: Frame) -> None:
        """Record a frame. A speech verdict replaces older verdicts where windows overlap.

        ``no-content`` only fills time no earlier frame covered. Velma's windows
        overlap and grow, and a later window that ends in silence can come back
        ``no-content`` over audio an earlier window already judged as speech.
        Letting it win would erase real evidence.
        """
        if frame.verdict != NO_CONTENT:
            self._speech_frames += 1

        if frame.verdict != NO_CONTENT:
            self._put(frame.start_ms, frame.end_ms, frame.verdict, frame.confidence)
            return
        cursor = frame.start_ms
        for seg in list(self._segments):
            if seg.end <= cursor:
                continue
            if seg.start >= frame.end_ms:
                break
            if seg.start > cursor:
                self._put(cursor, seg.start, NO_CONTENT)
            cursor = max(cursor, seg.end)
        if cursor < frame.end_ms:
            self._put(cursor, frame.end_ms, NO_CONTENT)

    def _put(self, start: int, end: int, verdict: str, confidence: float = 0.0) -> None:
        # Frames arrive close to in order, so only the tail is touched.
        i = len(self._segments)
        while i > 0 and self._segments[i - 1].end > start:
            i -= 1
        kept_before = self._segments[:i]
        overlapping = self._segments[i:]
        rebuilt: list[_Segment] = []
        for seg in overlapping:
            self._count(seg, -1)
            if seg.start < start:  # left remainder survives
                left = _Segment(seg.start, start, seg.verdict, seg.confidence)
                self._count(left, +1)
                rebuilt.append(left)
        new = _Segment(start, end, verdict, confidence)
        self._count(new, +1)
        rebuilt.append(new)
        for seg in overlapping:
            if seg.end > end:  # right remainder survives
                right = _Segment(max(seg.start, end), seg.end, seg.verdict, seg.confidence)
                self._count(right, +1)
                rebuilt.append(right)
        self._segments = kept_before + rebuilt

    def evidence(self) -> Evidence:
        mean = self._synthetic_conf_ms / self._synthetic_ms if self._synthetic_ms > 0 else 0.0
        return Evidence(self._speech_ms, self._synthetic_ms, self._speech_frames, mean)

    def segments(self) -> list[tuple[int, int, str]]:
        """Verdict runs as (start_ms, end_ms, verdict). Touching runs with the same verdict are merged."""
        out: list[tuple[int, int, str]] = []
        for s in self._segments:
            if out and out[-1][2] == s.verdict and out[-1][1] == s.start:
                out[-1] = (out[-1][0], s.end, s.verdict)
            else:
                out.append((s.start, s.end, s.verdict))
        return out


@dataclass(frozen=True)
class Thresholds:
    # Below this much speech the engine says PENDING (or NO_SPEECH at call end).
    min_speech_ms: int = 4_000
    # Share of speech time marked synthetic that sends a call to review.
    review_share: float = 0.5
    # Speech needed before review fires on a live call. Two full windows.
    review_min_speech_ms: int = 8_000
    # Block is stricter on share and confidence. It needs the same speech as review,
    # because review is final: a call that has been redirected cannot reach a later,
    # higher bar. Set block_share above 1.0 to disable block.
    block_share: float = 0.9
    block_min_speech_ms: int = 8_000
    block_min_confidence: float = 0.9

    def validate(self) -> None:
        for name in ("review_share", "block_share", "block_min_confidence"):
            if not math.isfinite(getattr(self, name)):
                raise ValueError(f"{name} must be a finite number")
        if self.min_speech_ms <= 0:
            raise ValueError("min_speech_ms must be greater than 0")
        if not 0 < self.review_share <= 1:
            raise ValueError("review_share must be in (0, 1]")
        if not 0 <= self.block_min_confidence <= 1:
            raise ValueError("block_min_confidence must be in [0, 1]")
        if self.block_share < self.review_share:
            raise ValueError("block_share must not be below review_share")
        if self.review_min_speech_ms < self.min_speech_ms:
            raise ValueError("review_min_speech_ms must not be below min_speech_ms")
        if self.block_min_speech_ms < self.min_speech_ms:
            raise ValueError("block_min_speech_ms must not be below min_speech_ms")
        if self.block_share <= 1 and self.block_min_speech_ms > self.review_min_speech_ms:
            # Review is final. Any call that reaches the block share has already passed the
            # review share, so it is redirected at review_min_speech_ms and never gets further.
            raise ValueError(
                "block_min_speech_ms must not be above review_min_speech_ms, or block can never fire "
                "(set block_share above 1 to turn block off)"
            )


@dataclass(frozen=True)
class Decision:
    action: Action
    reason: str  # short machine-readable code
    detail: str  # one human-readable sentence
    final: bool = False  # True when the call has been (or must be) acted on
    failure: FailureKind | None = None


@dataclass
class Policy:
    thresholds: Thresholds = field(default_factory=Thresholds)
    failure_actions: Mapping[FailureKind, Action] = field(
        default_factory=lambda: dict(DEFAULT_FAILURE_ACTIONS)
    )

    def evaluate(self, ev: Evidence, *, call_ended: bool = False) -> Decision:
        """Decide from evidence. ``call_ended`` lowers the speech bar for review.

        A live call waits for ``review_min_speech_ms`` so one bad window cannot
        redirect it. After hang-up nothing can be redirected, so the call is
        flagged for the review queue from ``min_speech_ms`` upward.
        """
        t = self.thresholds
        if ev.speech_ms < t.min_speech_ms:
            if call_ended:
                return self.on_failure(
                    FailureKind.NO_SPEECH,
                    f"only {ev.speech_ms / 1000:.1f}s of speech heard, need {t.min_speech_ms / 1000:.1f}s",
                )
            return Decision(Action.PENDING, "collecting", f"{ev.speech_ms / 1000:.1f}s of speech so far")

        share = ev.share
        if (
            share >= t.block_share
            and ev.speech_ms >= t.block_min_speech_ms
            and ev.mean_synthetic_confidence >= t.block_min_confidence
        ):
            return Decision(
                Action.BLOCK,
                "synthetic_high",
                f"{share:.0%} of {ev.speech_ms / 1000:.1f}s speech marked synthetic, "
                f"mean confidence {ev.mean_synthetic_confidence:.2f}",
                final=True,
            )
        review_bar = t.min_speech_ms if call_ended else t.review_min_speech_ms
        if share >= t.review_share and ev.speech_ms >= review_bar:
            return Decision(
                Action.REVIEW,
                "synthetic_share",
                f"{share:.0%} of {ev.speech_ms / 1000:.1f}s speech marked synthetic "
                f"(review at {t.review_share:.0%})",
                final=True,
            )
        return Decision(
            Action.ALLOW,
            "below_threshold",
            f"{share:.0%} of {ev.speech_ms / 1000:.1f}s speech marked synthetic "
            f"(review at {t.review_share:.0%})",
            final=False,
        )

    def on_failure(self, kind: FailureKind, detail: str) -> Decision:
        action = self.failure_actions.get(kind, DEFAULT_FAILURE_ACTIONS[kind])
        return Decision(action, kind.value, detail, final=action in (Action.REVIEW, Action.BLOCK), failure=kind)
