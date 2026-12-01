"""Twilio request signing and the per-call stream token.

Webhook requests (POST /voice) carry ``X-Twilio-Signature``: base64 of
HMAC-SHA1 over the full URL followed by every POST parameter name and value,
sorted by name, keyed with the account auth token.

The media WebSocket cannot be verified that way, because Twilio sends no
form parameters on it. Instead the signed /voice response puts a short-lived
HMAC token into the stream as a custom parameter. Twilio hands it back in the
``start`` message, and the router refuses any stream without a valid one for
that call SID.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
from typing import Mapping


def compute_signature(auth_token: str, url: str, params: Mapping[str, str]) -> str:
    data = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    digest = hmac.new(auth_token.encode(), data.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def valid_signature(auth_token: str, url: str, params: Mapping[str, str], signature: str) -> bool:
    if not signature:
        return False
    return hmac.compare_digest(compute_signature(auth_token, url, params), signature)


def _token_mac(secret: str, call_sid: str, expires: int) -> str:
    msg = f"stream:{call_sid}:{expires}".encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def make_stream_token(secret: str, call_sid: str, ttl_s: int, now: float | None = None) -> str:
    expires = int((time.time() if now is None else now) + ttl_s)
    return f"{expires}.{_token_mac(secret, call_sid, expires)}"


def valid_stream_token(secret: str, call_sid: str, token: str, now: float | None = None) -> bool:
    expires_text, _, mac = (token or "").partition(".")
    if not expires_text.isdigit() or not mac:
        return False
    expires = int(expires_text)
    if (time.time() if now is None else now) > expires:
        return False
    return hmac.compare_digest(_token_mac(secret, call_sid, expires), mac)
