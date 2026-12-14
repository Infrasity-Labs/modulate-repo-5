"""All settings, read from environment variables. See .env.example."""

from __future__ import annotations

import math
import re
import secrets
from dataclasses import dataclass, field
from typing import Mapping
from urllib.parse import urlsplit

from .policy import DEFAULT_FAILURE_ACTIONS, Action, FailureKind, Policy, Thresholds

VELMA_STREAM_URL = "wss://platform.modulate.ai/api/velma-2-synthetic-voice-detection-streaming"


LOG_LEVELS = ("debug", "info", "warning", "error", "critical")
_E164 = re.compile(r"^\+[1-9]\d{1,14}$")
MAX_HOLD_SECONDS = 14_400


class ConfigError(ValueError):
    """Raised with every problem found, one per line."""


@dataclass(frozen=True)
class Settings:
    # Velma
    velma_api_key: str
    velma_url: str = VELMA_STREAM_URL
    # Velma's default is 3 concurrent streams per model. Raise it only after
    # Modulate raises the cap on your key.
    velma_max_streams: int = 3
    velma_connect_timeout_s: float = 10.0
    # A call waits this long for a free stream slot before the capacity policy applies.
    capacity_wait_s: float = 1.0
    # After the call ends, wait this long for Velma's final frames.
    finish_timeout_s: float = 10.0
    # Audio is flowing but no frame has come back for this long: scoring stall.
    stall_timeout_s: float = 20.0
    # Audio held while Velma connects or lags. 20 ms per Twilio chunk, so 1500 is 30 s.
    max_buffered_chunks: int = 1500
    # A media socket that connects and never sends Twilio's start message is closed after this long.
    start_timeout_s: float = 10.0

    # Twilio
    public_base_url: str = ""
    twilio_auth_token: str = ""
    twilio_account_sid: str = ""  # empty: actions are logged, not sent (dry run)
    twilio_api_base: str = "https://api.twilio.com"
    stream_token_ttl_s: int = 120

    # Call handling
    greeting: str = "Thanks for calling. This call may be screened for security."
    protected_number: str = ""  # E.164. Empty: the caller is held on a silent pause
    hold_seconds: int = 600
    review_number: str = ""  # E.164. Empty: review calls go to a Twilio queue
    review_queue: str = "voice-review"
    review_message: str = "Please hold while we connect you to a team member."
    block_message: str = "We are unable to complete this call. Goodbye."

    # Decisions
    thresholds: Thresholds = field(default_factory=Thresholds)
    failure_actions: Mapping[FailureKind, Action] = field(
        default_factory=lambda: dict(DEFAULT_FAILURE_ACTIONS)
    )

    # Service
    host: str = "127.0.0.1"
    port: int = 8080
    db_path: str = "calls.db"
    dashboard_token: str = ""
    max_message_bytes: int = 64 * 1024
    log_level: str = "info"

    def policy(self) -> Policy:
        return Policy(self.thresholds, dict(self.failure_actions))

    @property
    def stream_url(self) -> str:
        """Public wss:// address Twilio connects to."""
        base = self.public_base_url.rstrip("/")
        scheme, _, rest = base.partition("://")
        return f"{'wss' if scheme == 'https' else 'ws'}://{rest}/media"

    @property
    def dry_run(self) -> bool:
        return not self.twilio_account_sid

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "Settings":
        problems: list[str] = []

        def text(name: str, default: str = "") -> str:
            return env.get(name, default).strip()

        def num(name: str, default, cast, *, positive: bool = False):
            raw = text(name)
            if not raw:
                return default
            try:
                value = cast(raw)
            except ValueError:
                problems.append(f"{name}={raw!r} is not a valid {cast.__name__}")
                return default
            if cast is float and not math.isfinite(value):
                problems.append(f"{name}={raw!r} must be a finite number")
                return default
            if value < 0:
                problems.append(f"{name} must not be negative")
            elif positive and value == 0:
                problems.append(f"{name} must be greater than 0")
            return value

        defaults = Thresholds()
        thresholds = Thresholds(
            min_speech_ms=int(num("MIN_SPEECH_SECONDS", defaults.min_speech_ms / 1000, float, positive=True) * 1000),
            review_share=num("REVIEW_SHARE", defaults.review_share, float),
            review_min_speech_ms=int(
                num("REVIEW_MIN_SPEECH_SECONDS", defaults.review_min_speech_ms / 1000, float) * 1000
            ),
            block_share=num("BLOCK_SHARE", defaults.block_share, float),
            block_min_speech_ms=int(
                num("BLOCK_MIN_SPEECH_SECONDS", defaults.block_min_speech_ms / 1000, float) * 1000
            ),
            block_min_confidence=num("BLOCK_MIN_CONFIDENCE", defaults.block_min_confidence, float),
        )
        try:
            thresholds.validate()
        except ValueError as exc:
            problems.append(str(exc))

        failure_actions: dict[FailureKind, Action] = {}
        for kind in FailureKind:
            raw = text(f"ON_{kind.name}")
            if not raw:
                failure_actions[kind] = DEFAULT_FAILURE_ACTIONS[kind]
                continue
            try:
                action = Action(raw.lower())
            except ValueError:
                problems.append(f"ON_{kind.name}={raw!r} must be allow, review or block")
                continue
            if action is Action.PENDING:
                problems.append(f"ON_{kind.name} must be allow, review or block")
                continue
            failure_actions[kind] = action

        api_key = text("VELMA_API_KEY")
        if not api_key:
            problems.append("VELMA_API_KEY is not set")
        auth_token = text("TWILIO_AUTH_TOKEN")
        if not auth_token:
            problems.append("TWILIO_AUTH_TOKEN is not set (it signs and verifies every Twilio request)")
        # Render sets RENDER_EXTERNAL_URL to the service's public address, so a one-click deploy needs no second step.
        base_url = text("PUBLIC_BASE_URL") or text("RENDER_EXTERNAL_URL")
        if not base_url.startswith(("https://", "http://")):
            problems.append("PUBLIC_BASE_URL must start with https:// (or http:// for local tests)")

        velma_url = text("VELMA_STREAM_URL", VELMA_STREAM_URL)
        parts = urlsplit(velma_url)
        if parts.scheme not in ("ws", "wss") or not parts.netloc:
            problems.append("VELMA_STREAM_URL must be a ws:// or wss:// URL")
        review_number = text("REVIEW_NUMBER")
        protected_number = text("PROTECTED_NUMBER")
        for name, number in (("REVIEW_NUMBER", review_number), ("PROTECTED_NUMBER", protected_number)):
            if number and not _E164.match(number):
                problems.append(f"{name}={number!r} must be an E.164 number such as +14155550123")
        log_level = text("LOG_LEVEL", "info").lower()
        if log_level not in LOG_LEVELS:
            problems.append(f"LOG_LEVEL must be one of {', '.join(LOG_LEVELS)}")
            log_level = "info"
        # The account SID and auth token travel to this host, so it must be HTTPS.
        twilio_api_base = text("TWILIO_API_BASE", "https://api.twilio.com").rstrip("/")
        api_parts = urlsplit(twilio_api_base)
        if api_parts.scheme != "https" or not api_parts.netloc:
            problems.append("TWILIO_API_BASE must be an https:// URL")
        hold_seconds = num("HOLD_SECONDS", 600, int)
        if not 1 <= hold_seconds <= MAX_HOLD_SECONDS:
            problems.append(f"HOLD_SECONDS must be between 1 and {MAX_HOLD_SECONDS} (4 hours)")
        dashboard_token = text("DASHBOARD_TOKEN")
        if dashboard_token and len(dashboard_token) < 16:
            problems.append(
                "DASHBOARD_TOKEN must be at least 16 characters, or empty for a random one. "
                "Make one with: python -c 'import secrets; print(secrets.token_urlsafe(24))'"
            )

        settings = cls(
            velma_api_key=api_key,
            velma_url=velma_url,
            velma_max_streams=max(1, num("VELMA_MAX_STREAMS", 3, int)),
            velma_connect_timeout_s=num("VELMA_CONNECT_TIMEOUT_SECONDS", 10.0, float, positive=True),
            capacity_wait_s=num("CAPACITY_WAIT_SECONDS", 1.0, float),
            finish_timeout_s=num("FINISH_TIMEOUT_SECONDS", 10.0, float, positive=True),
            stall_timeout_s=num("STALL_TIMEOUT_SECONDS", 20.0, float, positive=True),
            start_timeout_s=num("START_TIMEOUT_SECONDS", 10.0, float, positive=True),
            public_base_url=base_url,
            twilio_auth_token=auth_token,
            twilio_account_sid=text("TWILIO_ACCOUNT_SID"),
            twilio_api_base=twilio_api_base,
            greeting=text("GREETING", cls.greeting),
            protected_number=protected_number,
            hold_seconds=hold_seconds,
            review_number=review_number,
            review_queue=text("REVIEW_QUEUE", "voice-review"),
            review_message=text("REVIEW_MESSAGE", cls.review_message),
            block_message=text("BLOCK_MESSAGE", cls.block_message),
            thresholds=thresholds,
            failure_actions=failure_actions,
            host=text("HOST", "127.0.0.1"),
            port=num("PORT", 8080, int),
            db_path=text("DB_PATH", "calls.db"),
            dashboard_token=dashboard_token or secrets.token_urlsafe(18),
            log_level=log_level,
        )
        if not 1 <= settings.port <= 65535:
            problems.append("PORT must be between 1 and 65535")
        if problems:
            raise ConfigError("\n".join(problems))
        return settings
