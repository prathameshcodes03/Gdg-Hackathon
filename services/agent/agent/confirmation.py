"""Signed, single-use confirmation references.

The agent process mints a reference only after its code (not the LLM) sees an
explicit caller confirmation. The MCP subprocess verifies the HMAC before it
forwards a destructive action to the backend, so a hallucinated or replayed
"yes" cannot mutate records.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _sign(secret: str, payload: dict) -> str:
    body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    sig = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def mint_confirmation_ref(
    *,
    call_id: str,
    action: str,
    secret: str,
    ttl_seconds: int = 120,
) -> str:
    return _sign(
        secret,
        {
            "call_id": call_id,
            "action": action,
            "exp": int(time.time()) + ttl_seconds,
        },
    )


def verify_confirmation_ref(
    *,
    ref: str,
    call_id: str,
    action: str,
    secret: str,
) -> bool:
    try:
        body, sig = ref.rsplit(".", 1)
    except ValueError:
        return False
    expected = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return False
    try:
        payload = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError):
        return False
    return (
        payload.get("call_id") == call_id
        and payload.get("action") == action
        and int(payload.get("exp", 0)) >= int(time.time())
    )
