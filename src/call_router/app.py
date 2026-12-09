"""HTTP and WebSocket surface: Twilio webhook, media stream, call log API, dashboard."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
from base64 import b64decode
from binascii import Error as Base64Error
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qsl

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, Response

from .actions import CallActions, voice_twiml
from .config import Settings
from .session import CallSession, EventListener
from .store import CallStore
from .twilio_auth import make_stream_token, valid_signature, valid_stream_token
from .velma import StreamPool

log = logging.getLogger("call_router.app")

MAX_WEBHOOK_BYTES = 16 * 1024
DASHBOARD_HTML = Path(__file__).with_name("dashboard.html")


def create_app(
    settings: Settings,
    *,
    store: CallStore | None = None,
    actions: CallActions | None = None,
) -> FastAPI:
    store = store or CallStore(settings.db_path)
    actions = actions or CallActions(settings)
    pool = StreamPool(settings.velma_max_streams, settings.capacity_wait_s)
    policy = settings.policy()
    listeners: list[EventListener] = []

    def fan_out(event: dict) -> None:
        for listener in listeners:
            listener(event)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        await actions.aclose()
        store.close()

    app = FastAPI(title="synthetic-voice-call-router", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.store = store
    app.state.actions = actions
    app.state.pool = pool
    app.state.listeners = listeners

    def require_dashboard_token(request: Request) -> None:
        # Header only. A token in the URL would be written to access logs and browser history.
        supplied = request.headers.get("x-dashboard-token", "")
        if not settings.dashboard_token or not hmac.compare_digest(supplied, settings.dashboard_token):
            raise HTTPException(status_code=401, detail="dashboard token required")

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"ok": True, "velma_streams_in_use": pool.in_use, "velma_streams_max": pool.max_streams}

    @app.post("/voice")
    async def voice(request: Request) -> Response:
        body = await request.body()
        if len(body) > MAX_WEBHOOK_BYTES:
            raise HTTPException(status_code=413, detail="request too large")
        params = dict(parse_qsl(body.decode("utf-8", "replace"), keep_blank_values=True))
        query = f"?{request.url.query}" if request.url.query else ""
        url = f"{settings.public_base_url.rstrip('/')}/voice{query}"
        signature = request.headers.get("x-twilio-signature", "")
        if not valid_signature(settings.twilio_auth_token, url, params, signature):
            log.warning("rejected /voice request with a bad Twilio signature")
            raise HTTPException(status_code=403, detail="invalid Twilio signature")
        call_sid = params.get("CallSid", "")
        if not call_sid:
            raise HTTPException(status_code=400, detail="CallSid is required")
        token = make_stream_token(settings.twilio_auth_token, call_sid, settings.stream_token_ttl_s)
        twiml = voice_twiml(settings, token, params.get("From", ""))
        return Response(content=twiml, media_type="application/xml")

    @app.websocket("/media")
    async def media(ws: WebSocket) -> None:
        await ws.accept()
        session: CallSession | None = None
        loop = asyncio.get_running_loop()
        start_deadline = loop.time() + settings.start_timeout_s
        try:
            while True:
                # Until Twilio's start message arrives the socket has a hard deadline,
                # so idle connections cannot be held open.
                wait = None if session is not None else max(0.0, start_deadline - loop.time())
                try:
                    frame = await asyncio.wait_for(ws.receive(), wait)
                except asyncio.TimeoutError:
                    log.warning("closed a media stream that never sent start")
                    await ws.close(code=1008)
                    return
                if frame["type"] == "websocket.disconnect":
                    return
                raw = frame.get("text")
                if raw is None:  # Twilio sends JSON text frames only
                    await ws.close(code=1003)
                    return
                if len(raw) > settings.max_message_bytes:
                    await ws.close(code=1009)
                    return
                try:
                    message = json.loads(raw)
                    event = message["event"]
                except (ValueError, KeyError, TypeError):
                    await ws.close(code=1003)
                    return

                if event == "start":
                    if session is not None:
                        continue
                    start = message.get("start") or {}
                    call_sid = str(start.get("callSid", ""))
                    params = start.get("customParameters") or {}
                    if not valid_stream_token(settings.twilio_auth_token, call_sid, str(params.get("token", ""))):
                        log.warning("rejected media stream with a missing or invalid token")
                        await ws.close(code=1008)
                        return
                    session = CallSession(
                        call_sid=call_sid,
                        stream_sid=str(start.get("streamSid", "")),
                        caller=str(params.get("caller", "")),
                        settings=settings,
                        policy=policy,
                        pool=pool,
                        actions=actions,
                        store=store,
                        listener=fan_out,
                    )
                    session.start()
                elif event == "media":
                    if session is None:
                        continue
                    payload = message.get("media") or {}
                    if payload.get("track", "inbound") != "inbound":
                        continue
                    try:
                        session.feed(b64decode(payload.get("payload", ""), validate=True))
                    except (Base64Error, ValueError):
                        continue
                elif event == "stop":
                    return
        except WebSocketDisconnect:
            pass
        finally:
            if session is not None:
                await session.finish()

    @app.get("/api/calls")
    async def api_calls(request: Request, limit: int = 100) -> JSONResponse:
        require_dashboard_token(request)
        return JSONResponse(
            {
                "calls": store.recent(max(1, min(limit, 500))),
                "counts": store.counts(),
                "velma_streams_in_use": pool.in_use,
                "velma_streams_max": pool.max_streams,
                "dry_run": settings.dry_run,
                "thresholds": {
                    "review_share": settings.thresholds.review_share,
                    "block_share": settings.thresholds.block_share,
                },
            }
        )

    @app.get("/api/calls/{call_sid}")
    async def api_call(call_sid: str, request: Request) -> JSONResponse:
        require_dashboard_token(request)
        call = store.get(call_sid)
        if call is None:
            raise HTTPException(status_code=404, detail="no such call")
        return JSONResponse(call)

    @app.get("/", response_class=HTMLResponse)
    async def dashboard() -> HTMLResponse:
        return HTMLResponse(DASHBOARD_HTML.read_text(encoding="utf-8"))

    return app
