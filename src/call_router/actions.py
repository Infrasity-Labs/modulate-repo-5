"""Acting on a live call: redirect it to review, or hang it up.

Both go through Twilio's call update API, which replaces the TwiML the call is
executing. With no Twilio account SID configured the router runs in dry-run
mode: the action is recorded and logged but nothing is sent.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable
from xml.sax.saxutils import escape, quoteattr

import httpx

from .config import Settings
from .policy import Action

log = logging.getLogger("call_router.actions")

# Twilio keeps a <Start><Stream> running until the call ends or a <Stop><Stream> names it.
STREAM_NAME = "voice-screening"
_STOP_STREAM = f'<Stop><Stream name="{STREAM_NAME}"/></Stop>'


@dataclass(frozen=True)
class ActionResult:
    status: str  # sent | dry_run | failed
    detail: str = ""


def twiml_for(action: Action, settings: Settings) -> str:
    if action is Action.BLOCK:
        return f"<Response>{_STOP_STREAM}<Say>{escape(settings.block_message)}</Say><Hangup/></Response>"
    if action is Action.REVIEW:
        say = f"<Say>{escape(settings.review_message)}</Say>"
        if settings.review_number:
            return f"<Response>{_STOP_STREAM}{say}<Dial>{escape(settings.review_number)}</Dial></Response>"
        return f"<Response>{_STOP_STREAM}{say}<Enqueue>{escape(settings.review_queue)}</Enqueue></Response>"
    raise ValueError(f"no TwiML for {action}")


def voice_twiml(settings: Settings, token: str, caller: str = "") -> str:
    """TwiML for the incoming call: start the media stream, then handle the caller."""
    stream = (
        f"<Start><Stream name={quoteattr(STREAM_NAME)} url={quoteattr(settings.stream_url)} track=\"inbound_track\">"
        f"<Parameter name=\"token\" value={quoteattr(token)}/>"
        f"<Parameter name=\"caller\" value={quoteattr(caller)}/></Stream></Start>"
    )
    greeting = f"<Say>{escape(settings.greeting)}</Say>" if settings.greeting else ""
    if settings.protected_number:
        body = f"<Dial>{escape(settings.protected_number)}</Dial>"
    else:
        body = f"<Pause length=\"{settings.hold_seconds}\"/>"
    return f"<Response>{stream}{greeting}{body}</Response>"


class CallActions:
    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None):
        self._settings = settings
        self._client = client or httpx.AsyncClient(timeout=10.0)
        self.on_dry_run: Callable[[str, Action, str], None] | None = None

    async def apply(self, call_sid: str, action: Action) -> ActionResult:
        twiml = twiml_for(action, self._settings)
        if self._settings.dry_run:
            log.info("dry run: would apply %s to %s", action.value, call_sid)
            if self.on_dry_run:
                self.on_dry_run(call_sid, action, twiml)
            return ActionResult("dry_run", twiml)
        url = (
            f"{self._settings.twilio_api_base}/2010-04-01/Accounts/"
            f"{self._settings.twilio_account_sid}/Calls/{call_sid}.json"
        )
        try:
            response = await self._client.post(
                url,
                data={"Twiml": twiml},
                auth=(self._settings.twilio_account_sid, self._settings.twilio_auth_token),
            )
        except httpx.HTTPError as exc:
            log.error("twilio update failed for %s: %s", call_sid, type(exc).__name__)
            return ActionResult("failed", type(exc).__name__)
        if response.status_code >= 300:
            log.error("twilio update failed for %s: HTTP %s", call_sid, response.status_code)
            return ActionResult("failed", f"HTTP {response.status_code}")
        return ActionResult("sent")

    async def aclose(self) -> None:
        await self._client.aclose()
