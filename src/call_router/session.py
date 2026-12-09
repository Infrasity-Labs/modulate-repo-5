"""One screened call: audio in, Velma frames out, a decision on the live call.

Lifecycle:

    start()   open a Velma stream in the background (audio is buffered meanwhile)
    feed()    called for every 20 ms Twilio chunk
    finish()  the call ended: flush Velma, make the final decision, close the log row

A decision of review or block is final. The session then acts on the call
(through ``CallActions``), stops scoring and ignores further audio.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Callable

from .actions import ActionResult, CallActions
from .config import Settings
from .policy import Action, Decision, Evidence, FailureKind, Frame, Policy, Timeline
from .store import CallStore
from .velma import Done, StreamPool, VelmaError, VelmaStream, scrub

log = logging.getLogger("call_router.session")

_END = object()
BYTES_PER_MS = 8  # mu-law, 8 kHz, mono: one byte per sample
MAX_STORED_SEGMENTS = 600
PERSIST_EVERY_S = 0.5  # frames arrive about once a second, but overlap on busy calls

EventListener = Callable[[dict], None]


class CallSession:
    def __init__(
        self,
        *,
        call_sid: str,
        stream_sid: str,
        caller: str,
        settings: Settings,
        policy: Policy,
        pool: StreamPool,
        actions: CallActions,
        store: CallStore,
        listener: EventListener | None = None,
    ):
        self.call_sid = call_sid
        self.stream_sid = stream_sid
        self._caller = caller
        self._settings = settings
        self._policy = policy
        self._pool = pool
        self._actions = actions
        self._store = store
        self._listener = listener

        self.timeline = Timeline()
        self.decision = Decision(Action.PENDING, "collecting", "waiting for speech")
        self.unscreened = False
        self.action_status = ""
        self._events: list[dict] = []
        self._failure: Decision | None = None
        self._queue: asyncio.Queue = asyncio.Queue(maxsize=settings.max_buffered_chunks)
        self._task: asyncio.Task | None = None
        self._closed = False  # no more audio is wanted
        self._call_ended = False
        self._finalized = False
        self._backlog_full = False
        self._audio_ms = 0
        self._connected_at = 0.0
        self._last_frame_at = 0.0
        self._last_audio_at = 0.0
        self._last_persist_at = 0.0

    # ---- lifecycle -------------------------------------------------------

    def start(self) -> None:
        self._store.create(self.call_sid, stream_sid=self.stream_sid, caller=self._caller)
        self._emit("start")
        self._task = asyncio.create_task(self._run(), name=f"call-{self.call_sid}")

    def feed(self, audio: bytes) -> None:
        if self._closed or self._call_ended:
            return
        try:
            self._queue.put_nowait(audio)
        except asyncio.QueueFull:
            self._backlog_full = True

    async def finish(self) -> None:
        """The call ended. Flush Velma, then make the final decision."""
        self._call_ended = True
        if self._task is None:
            return
        if not self._closed:
            try:
                self._queue.put_nowait(_END)
            except asyncio.QueueFull:
                pass
        try:
            await asyncio.wait_for(asyncio.shield(self._task), self._settings.finish_timeout_s)
        except asyncio.TimeoutError:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            await self._fail(FailureKind.SCORING_STALL, "Velma did not finish after the call ended")
        await self._finalize()

    # ---- scoring ---------------------------------------------------------

    async def _run(self) -> None:
        slot = None
        try:
            slot = await self._pool.acquire()
            stream = VelmaStream(
                self._settings.velma_url, self._settings.velma_api_key, self._settings.velma_connect_timeout_s
            )
            async with stream:
                self._connected_at = self._last_frame_at = time.monotonic()
                await self._score(stream)
        except VelmaError as exc:
            await self._fail(exc.kind, scrub(str(exc), self._settings.velma_api_key))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # a bug must not leave a call unscored and unlogged
            # No traceback: it can carry a URL with the Velma key in it.
            log.error(
                "unexpected scoring error on %s: %s: %s",
                self.call_sid,
                type(exc).__name__,
                scrub(str(exc), self._settings.velma_api_key),
            )
            await self._fail(FailureKind.VELMA_UNAVAILABLE, f"internal error: {type(exc).__name__}")
        finally:
            if slot is not None:
                slot.release()

    async def _score(self, stream: VelmaStream) -> None:
        reader = asyncio.create_task(self._read(stream))
        tasks = {reader, asyncio.create_task(self._pump(stream)), asyncio.create_task(self._watchdog())}
        pending = set(tasks)
        try:
            while reader in pending:
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()  # re-raises VelmaError from any of the three
        finally:
            for task in pending:
                task.cancel()
            # Collect every task so a second failure is not reported as never retrieved.
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _pump(self, stream: VelmaStream) -> None:
        while True:
            chunk = await self._queue.get()
            if chunk is _END:
                await stream.end_audio()
                return
            self._audio_ms += len(chunk) // BYTES_PER_MS
            self._last_audio_at = time.monotonic()
            await stream.send_audio(chunk)

    async def _read(self, stream: VelmaStream) -> None:
        async for event in stream.events():
            if isinstance(event, Done):
                return
            self._on_frame(event)
            if self.decision.final:
                self._closed = True
                await self._act(self.decision)
                return

    async def _watchdog(self) -> None:
        """Fail fast when Velma stops answering, instead of leaving the call unscored."""
        limit = self._settings.stall_timeout_s
        while True:
            await asyncio.sleep(1.0)
            if self._backlog_full:
                raise VelmaError(FailureKind.SCORING_STALL, "audio backlog is full, Velma is not keeping up")
            progress = max(self._last_frame_at, self._connected_at)
            if self._last_audio_at > progress and time.monotonic() - progress > limit:
                raise VelmaError(FailureKind.SCORING_STALL, f"no frame from Velma for {limit:.0f}s while audio flows")

    # ---- decisions -------------------------------------------------------

    def _on_frame(self, frame: Frame) -> None:
        self._last_frame_at = time.monotonic()
        self.timeline.add(frame)
        evidence = self.timeline.evidence()
        decision = self._policy.evaluate(evidence)
        self._emit(
            "frame",
            frame={
                "start_ms": frame.start_ms,
                "end_ms": frame.end_ms,
                "verdict": frame.verdict,
                "confidence": frame.confidence,
            },
            share=round(evidence.share, 4),
            speech_ms=evidence.speech_ms,
            action=decision.action.value,
        )
        changed = self._set_decision(decision, at_ms=frame.end_ms)
        if changed or decision.final or time.monotonic() - self._last_persist_at >= PERSIST_EVERY_S:
            self._persist(evidence)

    def _set_decision(self, decision: Decision, at_ms: int | None = None) -> bool:
        changed = (decision.action, decision.reason) != (self.decision.action, self.decision.reason)
        self.decision = decision
        if changed:
            self._events.append(
                {
                    "at_ms": self._audio_ms if at_ms is None else at_ms,
                    "action": decision.action.value,
                    "reason": decision.reason,
                    "detail": decision.detail,
                }
            )
            self._emit("decision", action=decision.action.value, reason=decision.reason, detail=decision.detail)
        return changed

    async def _fail(self, kind: FailureKind, detail: str) -> None:
        if self._finalized:
            return
        decision = self._policy.on_failure(kind, detail)
        self._failure = decision
        self._closed = True
        if kind is not FailureKind.NO_SPEECH:
            self.unscreened = True
        log.warning("call %s: %s (%s) -> %s", self.call_sid, kind.value, detail, decision.action.value)
        self._set_decision(decision)
        self._emit("failure", kind=kind.value, detail=detail, action=decision.action.value)
        self._persist(self.timeline.evidence())
        if decision.final:
            await self._act(decision)

    async def _act(self, decision: Decision) -> None:
        if self._call_ended:
            result = ActionResult("skipped", "call had already ended")
        else:
            result = await self._actions.apply(self.call_sid, decision.action)
        self.action_status = result.status
        log.info("call %s: %s -> action %s", self.call_sid, decision.action.value, result.status)
        self._emit("action", action=decision.action.value, status=result.status)
        self._store.update(self.call_sid, action_status=result.status)

    async def _finalize(self) -> None:
        if self._finalized:
            return
        self._finalized = True
        self._closed = True
        evidence = self.timeline.evidence()
        if self._failure is None and not self.decision.final:
            final = self._policy.evaluate(evidence, call_ended=True)
            self._set_decision(final)
            if final.action in (Action.REVIEW, Action.BLOCK):
                await self._act(final)  # records "skipped": the call is over
            if final.failure is FailureKind.NO_SPEECH:
                self._failure = final
        self._persist(evidence)
        self._store.update(self.call_sid, status="completed", ended_at=time.time(), action_status=self.action_status)
        self._emit("end", action=self.decision.action.value, reason=self.decision.reason)

    # ---- bookkeeping -----------------------------------------------------

    def _persist(self, evidence: Evidence) -> None:
        self._last_persist_at = time.monotonic()
        segments = self.timeline.segments()[-MAX_STORED_SEGMENTS:]
        self._store.update(
            self.call_sid,
            decision=self.decision.action.value,
            reason=self.decision.reason,
            detail=self.decision.detail,
            unscreened=int(self.unscreened),
            speech_ms=evidence.speech_ms,
            synthetic_ms=evidence.synthetic_ms,
            share=round(evidence.share, 4),
            segments=segments,
            events=self._events,
        )

    def _emit(self, type_: str, **fields) -> None:
        if self._listener:
            self._listener({"type": type_, "call_sid": self.call_sid, **fields})
