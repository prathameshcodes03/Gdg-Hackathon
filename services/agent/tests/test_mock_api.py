"""Contract and safety tests against the mock backend.

These run without LiveKit, provider keys, or Neon:
    cd services/agent && python -m pytest tests -q
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from agent.confirmation import mint_confirmation_ref
from services.mock_api.app import app

CALL_ID = "test-call"
SECRET = "dev-change-me"

client = TestClient(app)


@pytest.fixture(autouse=True)
def _reset() -> None:
    client.post("/admin/reset")


def _verify(
    name: str = "Asha Rao",
    dob: str = "1987-04-12",
    phone: str = "9876543210",
) -> dict:
    response = client.post(
        "/identity/verify",
        json={"name": name, "dob": dob, "phone": phone},
    )
    assert response.status_code == 200
    return response.json()


def _slot(service: str = "svc_cleaning") -> str:
    start = (date.today() + timedelta(days=1)).isoformat()
    end = (date.today() + timedelta(days=10)).isoformat()
    response = client.get(
        "/availability",
        params={"service_id": service, "date_from": start, "date_to": end},
    )
    assert response.status_code == 200
    slots = response.json()["slots"]
    assert slots, "expected at least one open slot"
    return slots[0]["slot_id"]


def _headers(token: str, action: str, call_id: str = CALL_ID) -> dict[str, str]:
    ref = mint_confirmation_ref(call_id=call_id, action=action, secret=SECRET)
    return {
        "X-Verification-Token": token,
        "X-Confirmation-Ref": ref,
        "X-Call-Id": call_id,
    }


def _book(token: str, slot: str | None = None, key: str = "idem-0001") -> dict:
    response = client.post(
        "/appointments",
        json={
            "service_id": "svc_cleaning",
            "slot_id": slot or _slot(),
            "idempotency_key": key,
        },
        headers=_headers(token, "book"),
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_identity_success_and_failure() -> None:
    ok = _verify()
    assert ok["verified"] is True
    assert ok["token"]

    bad = _verify(dob="2000-01-01")
    assert bad["verified"] is False
    assert "token" not in bad


def test_availability_is_grounded() -> None:
    response = client.get(
        "/availability",
        params={
            "service_id": "svc_cleaning",
            "date_from": (date.today() + timedelta(days=1)).isoformat(),
            "date_to": (date.today() + timedelta(days=7)).isoformat(),
        },
    )
    assert response.status_code == 200
    assert response.json()["service_id"] == "svc_cleaning"
    assert response.json()["slots"]


def test_booking_requires_identity() -> None:
    response = client.post(
        "/appointments",
        json={"service_id": "svc_cleaning", "slot_id": _slot(), "idempotency_key": "idem-0001"},
    )
    assert response.status_code == 401


def test_booking_requires_confirmation() -> None:
    token = _verify()["token"]
    response = client.post(
        "/appointments",
        json={"service_id": "svc_cleaning", "slot_id": _slot(), "idempotency_key": "idem-0001"},
        headers={"X-Verification-Token": token, "X-Call-Id": CALL_ID},
    )
    assert response.status_code == 403


def test_booking_is_idempotent() -> None:
    token = _verify()["token"]
    slot = _slot()
    first = _book(token, slot, key="idem-replay")
    second = _book(token, slot, key="idem-replay")
    assert first["appointment_id"] == second["appointment_id"]
    assert second["replayed"] is True


def test_slot_race_returns_conflict() -> None:
    token = _verify()["token"]
    response = client.post(
        "/appointments",
        json={"service_id": "svc_cleaning", "slot_id": _slot(), "idempotency_key": "idem-race"},
        headers={**_headers(token, "book"), "x-fault": "slot_taken"},
    )
    assert response.status_code == 409
    assert "taken" in response.json()["detail"].lower()


def test_other_patient_cannot_read_appointment() -> None:
    asha = _verify()["token"]
    appointment = _book(asha)
    rohan = _verify(name="Rohan Mehta", dob="1992-11-03", phone="9812345678")["token"]
    response = client.get(
        f"/appointments/{appointment['appointment_id']}",
        headers={"X-Verification-Token": rohan},
    )
    assert response.status_code == 404


def test_cancel_and_reschedule() -> None:
    token = _verify()["token"]
    appointment = _book(token)
    second_slot = client.get(
        "/availability",
        params={
            "service_id": "svc_cleaning",
            "date_from": (date.today() + timedelta(days=1)).isoformat(),
            "date_to": (date.today() + timedelta(days=10)).isoformat(),
        },
    ).json()["slots"][1]["slot_id"]

    moved = client.post(
        f"/appointments/{appointment['appointment_id']}/reschedule",
        json={"new_slot_id": second_slot, "idempotency_key": "idem-move"},
        headers=_headers(token, "reschedule"),
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["starts_at"] == second_slot

    cancelled = client.post(
        f"/appointments/{appointment['appointment_id']}/cancel",
        json={"idempotency_key": "idem-cancel"},
        headers=_headers(token, "cancel"),
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"

    listed = client.get("/appointments", headers={"X-Verification-Token": token}).json()
    assert listed["appointments"] == []


def test_handoff_ticket() -> None:
    response = client.post(
        "/handoffs",
        json={
            "call_id": CALL_ID,
            "reason": "caller_request",
            "summary": "Caller asked for a human about an insurance dispute.",
        },
    )
    assert response.status_code == 201
    state = client.get("/admin/state").json()
    assert len(state["tickets"]) == 1
    assert state["tickets"][0]["reason"] == "caller_request"


def test_fault_injection_500() -> None:
    response = client.get("/business", headers={"x-fault": "error500"})
    assert response.status_code == 500
