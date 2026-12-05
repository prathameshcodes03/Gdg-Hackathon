"""Tests for PHI/secret scrubbing before telemetry is persisted.

``agent.redaction`` is pure and has no I/O dependencies, so these tests run
offline. They pin the three behaviours the module promises:

  * credentials and patient identifiers never survive redaction;
  * phone numbers keep only their last four characters;
  * operational identifiers/timestamps and ordinary dates/ids are preserved so
    telemetry stays joinable.
"""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

AGENT_ROOT = Path(__file__).resolve().parents[1]
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

from agent.redaction import (  # noqa: E402
    REDACTED,
    redact_mapping,
    redact_text,
    redact_tool_args,
    redact_tool_result,
)

_SECRET_VALUES = "sk-live-super-secret-value"


# ---------------------------------------------------------------------------
# Credentials
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "key",
    [
        "token",
        "verification_token",
        "confirmation_ref",
        "authorization",
        "api_key",
        "secret",
        "password",
    ],
)
def test_known_secret_keys_are_replaced(key: str) -> None:
    out = redact_mapping({key: _SECRET_VALUES})
    assert out == {key: REDACTED}


@pytest.mark.parametrize(
    "key",
    ["refresh_token", "client_secret", "db_password", "x_api_key", "aws_credential"],
)
def test_secret_suffixed_keys_are_replaced(key: str) -> None:
    """Any key ending in a credential suffix is treated as a secret."""
    out = redact_mapping({key: _SECRET_VALUES})
    assert out == {key: REDACTED}


def test_secret_dict_and_list_values_are_replaced_wholesale() -> None:
    out = redact_mapping(
        {"token": {"nested": "x"}, "authorization": ["Bearer", "abc"]}
    )
    assert out == {"token": REDACTED, "authorization": REDACTED}


# ---------------------------------------------------------------------------
# Patient identifiers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "key",
    [
        "customer_name",
        "dob",
        "email",
        "address",
        "insurance",
        "policy",
    ],
)
def test_patient_identifiers_are_redacted(key: str) -> None:
    out = redact_mapping({key: "Asha Rao"})
    assert out == {key: REDACTED}


def test_keys_are_matched_case_insensitively_and_trimmed() -> None:
    out = redact_mapping({" TOKEN ": "x", " Customer_Name ": "Asha"})
    # The original key spelling is kept, but the value is scrubbed.
    assert out == {" TOKEN ": REDACTED, " Customer_Name ": REDACTED}


# ---------------------------------------------------------------------------
# Phones
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "value", "expected"),
    [
        ("phone", "9876543210", "******3210"),
        ("mobile", "5551234567", "******4567"),
        ("phone_number", "+1-555-123-4567", "***********4567"),
        ("telephone", 9876543210, "******3210"),
    ],
)
def test_phone_is_masked_to_last_four(key: str, value: object, expected: str) -> None:
    out = redact_mapping({key: value})
    assert out == {key: expected}
    assert out[key].endswith(str(value)[-4:])
    assert out[key].count("*") == len(str(value)) - 4


def test_short_phone_does_not_leak_any_digits() -> None:
    out = redact_mapping({"phone": "1234"})
    assert out == {"phone": "****"}
    assert "1" not in out["phone"]


# ---------------------------------------------------------------------------
# Operational fields
# ---------------------------------------------------------------------------


def test_operational_fields_are_preserved_verbatim() -> None:
    payload = {
        "customer_id": "CUST-123",
        "appointment_id": "APT-456",
        "service_id": "SVC-7",
        "slot_id": "SLOT-9",
        "starts_at": "2026-12-05T10:30:00+05:30",
        "status": "confirmed",
        "booking_reference": "BR-2026-0001",
        "ok": True,
        "verified": False,
        "handoff_required": True,
    }
    assert redact_mapping(payload) == payload


# ---------------------------------------------------------------------------
# Tool payloads
# ---------------------------------------------------------------------------


def test_verify_identity_result_drops_token_and_customer_name() -> None:
    result = redact_tool_result(
        "verify_identity",
        {
            "ok": True,
            "verified": True,
            "handoff_required": False,
            "reason": "matched",
            "token": "eyJhbGciOi.signed.token",
            "customer_name": "Asha Rao",
            "customer_id": "CUST-1",
        },
    )
    assert result == {
        "ok": True,
        "verified": True,
        "handoff_required": False,
        "reason": "matched",
        "token": REDACTED,
        "customer_name": REDACTED,
        "customer_id": "CUST-1",
    }


def test_tool_args_redact_credentials_and_phi() -> None:
    result = redact_tool_args(
        "book_appointment",
        {
            "token": "abc",
            "customer_name": "Asha",
            "service_id": "SVC-1",
            "starts_at": "2026-12-05T10:30:00+05:30",
        },
    )
    assert result == {
        "token": REDACTED,
        "customer_name": REDACTED,
        "service_id": "SVC-1",
        "starts_at": "2026-12-05T10:30:00+05:30",
    }


# ---------------------------------------------------------------------------
# Free-text patterns
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "card 4111 1111 1111 1111 on file",
        "card 4111111111111111 on file",
    ],
)
def test_card_numbers_are_redacted(text: str) -> None:
    out = redact_text(text)
    assert "4111" not in out
    assert REDACTED in out


@pytest.mark.parametrize(
    "text",
    [
        "PAN ABCDE1234F",
        "pan number is ABCDE1234F for the patient",
    ],
)
def test_pan_numbers_are_redacted(text: str) -> None:
    out = redact_text(text)
    assert "ABCDE1234F" not in out
    assert REDACTED in out


@pytest.mark.parametrize(
    "text",
    [
        "aadhaar 1234 5678 9012",
        "aadhaar 1234-5678-9012",
    ],
)
def test_aadhaar_like_numbers_are_redacted(text: str) -> None:
    out = redact_text(text)
    assert "1234" not in out
    assert REDACTED in out


@pytest.mark.parametrize(
    "text",
    [
        "visit 2024-01-15 at 10:30",
        "reference ORD-2024-001",
        "phone-free id 123456789012",
        "started 2026-12-05T10:30:00+05:30",
    ],
)
def test_ordinary_dates_and_ids_are_not_redacted(text: str) -> None:
    assert redact_text(text) == text


def test_free_text_scanning_applies_inside_non_operational_values() -> None:
    out = redact_mapping({"note": "pay with 4111 1111 1111 1111"})
    assert out == {"note": f"pay with {REDACTED}"}


# ---------------------------------------------------------------------------
# Recursion and purity
# ---------------------------------------------------------------------------


def test_recurses_through_dicts_lists_and_tuples() -> None:
    payload = {
        "customer": {
            "customer_name": "Asha",
            "phone": "9876543210",
            "dob": "1985-04-12",
        },
        "events": [
            {"token": "abc", "name": "Asha", "customer_id": "C1"},
            ("4111 1111 1111 1111", {"secret": "s"}),
        ],
    }
    out = redact_mapping(payload)

    assert out["customer"] == {
        "customer_name": REDACTED,
        "phone": "******3210",
        "dob": REDACTED,
    }
    first, second = out["events"]
    assert first == {"token": REDACTED, "name": REDACTED, "customer_id": "C1"}
    assert second == (REDACTED, {"secret": REDACTED})
    assert isinstance(second, tuple)


def test_recursion_into_a_top_level_list() -> None:
    out = redact_mapping(["4111 1111 1111 1111", {"token": "t"}])
    assert out == [REDACTED, {"token": REDACTED}]


def test_redact_mapping_does_not_mutate_its_input() -> None:
    payload = {
        "customer_name": "Asha",
        "phone": "9876543210",
        "events": [{"token": "abc"}],
    }
    snapshot = copy.deepcopy(payload)
    redact_mapping(payload)
    assert payload == snapshot


def test_redact_text_is_pure_and_deterministic() -> None:
    text = "card 4111 1111 1111 1111 pan ABCDE1234F"
    first = redact_text(text)
    second = redact_text(text)
    assert first == second
    assert text == "card 4111 1111 1111 1111 pan ABCDE1234F"


def test_redact_text_passes_through_empty_and_non_string_values() -> None:
    assert redact_text("") == ""
    assert redact_text(None) is None  # type: ignore[arg-type]
    assert redact_text(123) == 123  # type: ignore[arg-type]
