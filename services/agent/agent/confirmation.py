"""Signed, single-use confirmation references.

The agent process mints a reference only after its code (not the LLM) sees an
explicit caller confirmation. The MCP subprocess verifies the HMAC before it
forwards a destructive action to the backend, so a hallucinated or replayed
"yes" cannot mutate records.

A reference is bound to the **verified patient id** and the **exact target** of
the action, not just the action name:

- ``book``       -> ``{service_id, slot_id}``
- ``reschedule`` -> ``{appointment_id, new_slot_id}``
- ``cancel``     -> ``{appointment_id}``

Every reference also carries a unique ``jti`` (grant id). The backend persists
that grant together with the mutation in one transaction, so one issued
confirmation can authorize at most one committed write. Reusing the grant for a
retry of the *exact same* request is allowed and returns the original result;
changing the idempotency key (or replaying a stale reschedule) is rejected. A
genuinely new operation needs a new explicit caller confirmation and therefore a
new grant.

The backend gateway repeats the target check (defence in depth), so a reference
minted for one slot, appointment, or patient cannot authorize another.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import tempfile
import time
from pathlib import Path
from typing import Any

GRANT_ID_BYTES = 24

Action = str


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _canon(value: Any) -> str:
    return "" if value is None else str(value).strip()


def target_for(
    action: Action,
    *,
    service_id: Any = None,
    slot_id: Any = None,
    appointment_id: Any = None,
    new_slot_id: Any = None,
) -> dict[str, str]:
    """Canonical target binding for an action.

    ``backend/app/api/agent.py`` builds the same shape when it re-verifies. Keep
    them in sync.
    """
    if action == "book":
        return {"service_id": _canon(service_id), "slot_id": _canon(slot_id)}
    if action == "reschedule":
        return {
            "appointment_id": _canon(appointment_id),
            "new_slot_id": _canon(new_slot_id),
        }
    if action == "cancel":
        return {"appointment_id": _canon(appointment_id)}
    raise ValueError(f"unknown action {action!r}")


def _target_key(value: Any) -> dict[str, str] | None:
    if not isinstance(value, dict):
        return None
    return {str(key): _canon(item) for key, item in value.items()}


def _sign(secret: str, payload: dict) -> str:
    body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    sig = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def mint_confirmation_ref(
    *,
    call_id: str,
    action: Action,
    patient_id: Any,
    target: dict[str, str],
    secret: str,
    ttl_seconds: int = 120,
) -> str:
    if not patient_id or not target:
        raise ValueError("confirmation requires a verified patient id and exact target")
    return _sign(
        secret,
        {
            "call_id": call_id,
            "action": action,
            "patient_id": _canon(patient_id),
            "target": {str(key): _canon(value) for key, value in target.items()},
            "exp": int(time.time()) + ttl_seconds,
            # Unique, signed grant id. The backend ties durable idempotency to
            # this value, so one issued confirmation can authorize at most one
            # committed mutation even if the caller changes the client key.
            "jti": secrets.token_urlsafe(GRANT_ID_BYTES),
        },
    )


def _verified_payload(ref: str, secret: str) -> dict | None:
    if not ref or not secret:
        # Fail closed: an empty key must never validate an HMAC.
        return None
    try:
        body, sig = ref.rsplit(".", 1)
    except ValueError:
        return None
    expected = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        payload = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def confirmation_grant_id(*, ref: str, secret: str) -> str | None:
    """Return the signed grant id (``jti``), if the signature is valid."""
    payload = _verified_payload(ref, secret)
    if payload is None:
        return None
    grant_id = _canon(payload.get("jti"))
    return grant_id or None


def confirmation_state_dir() -> Path:
    """Directory shared by the agent process and its MCP subprocess.

    The minted reference is a 300+ character bearer token. Speech models
    routinely mangle it while copying it into a tool argument: the live worker
    minted 323 characters and the MCP received 313 or 325. Writing the token
    here and reading it in the subprocess removes the copy entirely.
    """
    configured = os.getenv("CONFIRMATION_STATE_DIR", "").strip()
    base = Path(configured) if configured else Path(tempfile.gettempdir()) / "dentora-confirmations"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _pending_ref_path(call_id: str) -> Path:
    safe = "".join(ch for ch in (call_id or "") if ch.isalnum() or ch in "-_") or "call"
    return confirmation_state_dir() / f"{safe}.ref"


def write_pending_ref(call_id: str, ref: str) -> None:
    path = _pending_ref_path(call_id)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(ref, encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def read_pending_ref(call_id: str) -> str:
    try:
        return _pending_ref_path(call_id).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def clear_pending_ref(call_id: str) -> None:
    try:
        _pending_ref_path(call_id).unlink()
    except OSError:
        pass


def confirmation_payload(ref: str, secret: str) -> dict | None:
    """Return the signed payload, or ``None`` when the signature is invalid.

    Diagnostics use this to name which binding failed. The payload is a bearer
    capability: never log the whole dict, only the field that was compared.
    """
    return _verified_payload(ref, secret)


def confirmation_patient_id(*, ref: str, secret: str) -> str | None:
    """Return the signed patient binding, if the signature is valid.

    The MCP subprocess uses this to require a patient-bound reference. The
    backend gateway is still the authority that compares it to the identity
    token, so the agent cannot redirect a reference to another patient.
    """
    payload = _verified_payload(ref, secret)
    if payload is None:
        return None
    patient_id = _canon(payload.get("patient_id"))
    return patient_id or None


def verify_confirmation_ref(
    *,
    ref: str,
    call_id: str,
    action: Action,
    patient_id: Any,
    target: dict[str, str],
    secret: str,
) -> bool:
    payload = _verified_payload(ref, secret)
    if payload is None:
        return False
    try:
        not_expired = int(payload.get("exp", 0)) >= int(time.time())
    except (TypeError, ValueError):
        return False
    return (
        payload.get("call_id") == call_id
        and payload.get("action") == action
        and _canon(payload.get("patient_id")) == _canon(patient_id)
        and _target_key(payload.get("target")) == _target_key(target)
        and bool(_canon(payload.get("jti")))
        and not_expired
    )
