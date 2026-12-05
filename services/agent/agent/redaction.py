"""Redact PHI and bearer secrets before telemetry is persisted.

The agent writes call transcripts and tool audit trails to Postgres. Those
tables must not become a second copy of the medical record, and a verification
token in an audit row is as dangerous as one in a log line. This module is the
single place that scrubs those payloads.

It is pure and deterministic: no I/O, no logging, no mutation of the caller's
objects. Both helpers accept arbitrary JSON-shaped values and always return a
new value of the same broad shape.

Identifying structures are redacted by key (names, DOB, insurance numbers),
phone numbers keep their last four digits for support, and free text is scanned
for payment-card, PAN, and Aadhaar-like patterns. Operational identifiers and
timestamps are deliberately preserved so telemetry stays joinable.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

REDACTED = "[redacted]"

# Credentials: never persist these under any circumstance.
_SECRET_KEYS = frozenset(
    {
        "token",
        "verification_token",
        "confirmation_ref",
        "authorization",
        "api_key",
        "secret",
        "password",
    }
)
_SECRET_SUFFIXES = ("_token", "_secret", "_password", "_api_key", "_credential")

# Patient identifiers: replace wholesale.
_PATIENT_REDACT_KEYS = frozenset(
    {
        "customer_name",
        "name",
        "patient_name",
        "full_name",
        "first_name",
        "last_name",
        "dob",
        "date_of_birth",
        "birth_date",
        "email",
        "email_address",
        "address",
        "home_address",
        "street_address",
        "insurance",
        "insurance_id",
        "insurance_number",
        "insurance_policy",
        "policy",
        "policy_id",
        "policy_no",
        "policy_number",
    }
)

# Phone numbers: keep the last four digits only.
_PHONE_KEYS = frozenset(
    {"phone", "phone_number", "mobile", "mobile_number", "contact_phone", "telephone"}
)

# Operational values that must survive redaction untouched. These are either
# join keys, canonical statuses, or agent signals the dashboard relies on.
_PRESERVE_KEYS = frozenset(
    {
        "customer_id",
        "appointment_id",
        "service_id",
        "slot_id",
        "call_id",
        "patient_id",
        "tool_name",
        "starts_at",
        "ends_at",
        "status",
        "booking_reference",
        "ok",
        "error",
        "reason",
        "verified",
        "handoff_required",
    }
)

# 13-19 digits, optionally grouped with single spaces or hyphens. Applied
# before the other patterns so a full card number is consumed whole.
_CARD_RE = re.compile(r"\b\d(?:[ -]?\d){12,18}\b")
# Indian PAN: five letters, four digits, one letter.
_PAN_RE = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
# Aadhaar-like 4-4-4 grouping. Ungrouped 12-digit runs are left alone so
# ordinary numeric identifiers are not swept up as PHI.
_AADHAAR_RE = re.compile(r"\b\d{4}[ -]\d{4}[ -]\d{4}\b")


def redact_text(text: str) -> str:
    """Scrub card / PAN / Aadhaar-like sequences out of free text."""
    if not isinstance(text, str) or not text:
        return text
    cleaned = _CARD_RE.sub(REDACTED, text)
    cleaned = _PAN_RE.sub(REDACTED, cleaned)
    cleaned = _AADHAAR_RE.sub(REDACTED, cleaned)
    return cleaned


def _normalize_key(key: object) -> str | None:
    return key.strip().lower() if isinstance(key, str) else None


def _is_secret(key: str) -> bool:
    return key in _SECRET_KEYS or key.endswith(_SECRET_SUFFIXES)


def _preserve_verbatim(key: str | None) -> bool:
    if key is None:
        return False
    return (
        key in _PRESERVE_KEYS
        or key.endswith("_id")
        or key.endswith("_at")
        or key == "id"
    )


def _mask_phone(value: object) -> str | None:
    if value is None:
        return None
    text = str(value)
    if len(text) <= 4:
        return "*" * len(text)
    return "*" * (len(text) - 4) + text[-4:]


def _redact(key: str | None, value: object) -> object:
    if key is not None:
        if _is_secret(key):
            return REDACTED
        if key in _PATIENT_REDACT_KEYS:
            return REDACTED
        if key in _PHONE_KEYS:
            return _mask_phone(value)

    if isinstance(value, Mapping):
        return {k: _redact(_normalize_key(k), v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(None, item) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact(None, item) for item in value)
    if isinstance(value, str):
        return value if _preserve_verbatim(key) else redact_text(value)
    return value


def redact_mapping(value: object) -> object:
    """Recursively redact a JSON-shaped value by key, then by free text."""
    return _redact(None, value)


def redact_tool_args(tool_name: str, args: object) -> object:
    """Redact a tool-call argument payload before it is persisted."""
    # ``tool_name`` is kept in the signature so callers read symmetrically with
    # ``redact_tool_result``; the generic mapping rules cover every tool.
    return redact_mapping(args)


def redact_tool_result(tool_name: str, result: object) -> object:
    """Redact a tool-call result payload before it is persisted.

    For ``verify_identity`` this removes the verification token and the
    caller's name while preserving ``customer_id``, ``verified``,
    ``handoff_required``, and ``reason`` for operational use.
    """
    return redact_mapping(result)
