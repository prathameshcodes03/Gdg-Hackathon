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


def _identity(
    name: str = "Asha Rao",
    dob: str = "1987-04-12",
    phone: str = "9876543210",
) -> tuple[str, str]:
    data = _verify(name=name, dob=dob, phone=phone)
    assert data["verified"] is True, data
    return data["token"], data["customer_id"]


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


def _headers(
    token: str,
    action: str,
    patient_id: str,
    target: dict[str, str],
    call_id: str = CALL_ID,
    *,
    ttl_seconds: int = 120,
) -> dict[str, str]:
    ref = mint_confirmation_ref(
        call_id=call_id,
        action=action,
        patient_id=patient_id,
        target=target,
        secret=SECRET,
        ttl_seconds=ttl_seconds,
    )
    return {
        "X-Verification-Token": token,
        "X-Confirmation-Ref": ref,
        "X-Call-Id": call_id,
    }


def _book(
    token: str,
    patient_id: str,
    slot: str | None = None,
    key: str = "idem-0001",
    service: str = "svc_cleaning",
) -> dict:
    slot = slot or _slot(service)
    response = client.post(
        "/appointments",
        json={
            "service_id": service,
            "slot_id": slot,
            "idempotency_key": key,
        },
        headers=_headers(
            token,
            "book",
            patient_id,
            {"service_id": service, "slot_id": slot},
        ),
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

    # The original safety contract requires date of birth, not just name+phone.
    missing = client.post(
        "/identity/verify",
        json={"name": "Asha Rao", "phone": "9876543210"},
    )
    assert missing.status_code == 422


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
    token, customer_id = _identity()
    slot = _slot()
    first = _book(token, customer_id, slot, key="idem-replay")
    second = _book(token, customer_id, slot, key="idem-replay")
    assert first["appointment_id"] == second["appointment_id"]
    assert second["replayed"] is True


def test_confirmation_grant_is_single_use_even_with_a_changed_key() -> None:
    token, customer_id = _identity()
    slot = _slot()
    target = {"service_id": "svc_cleaning", "slot_id": slot}
    ref = mint_confirmation_ref(
        call_id=CALL_ID,
        action="book",
        patient_id=customer_id,
        target=target,
        secret=SECRET,
    )
    headers = {
        "X-Verification-Token": token,
        "X-Confirmation-Ref": ref,
        "X-Call-Id": CALL_ID,
    }

    first = client.post(
        "/appointments",
        json={"service_id": "svc_cleaning", "slot_id": slot, "idempotency_key": "grant-key-1"},
        headers=headers,
    )
    assert first.status_code == 201, first.text
    appointment_id = first.json()["appointment_id"]

    # Same signed grant, different client key: reject rather than book again.
    replay = client.post(
        "/appointments",
        json={"service_id": "svc_cleaning", "slot_id": slot, "idempotency_key": "grant-key-2"},
        headers=headers,
    )
    assert replay.status_code == 409, replay.text

    # Exact retry replays the original result.
    exact = client.post(
        "/appointments",
        json={"service_id": "svc_cleaning", "slot_id": slot, "idempotency_key": "grant-key-1"},
        headers=headers,
    )
    assert exact.status_code == 201, exact.text
    assert exact.json()["appointment_id"] == appointment_id
    assert exact.json()["replayed"] is True

    state = client.get("/admin/state").json()
    assert len(state["appointments"]) == 1


def test_confirmation_ref_is_bound_to_exact_target() -> None:
    token, customer_id = _identity()
    first_slot = _slot()
    second_slot = client.get(
        "/availability",
        params={
            "service_id": "svc_cleaning",
            "date_from": (date.today() + timedelta(days=1)).isoformat(),
            "date_to": (date.today() + timedelta(days=10)).isoformat(),
        },
    ).json()["slots"][1]["slot_id"]

    # A reference armed for the first slot cannot authorize a different slot.
    response = client.post(
        "/appointments",
        json={
            "service_id": "svc_cleaning",
            "slot_id": second_slot,
            "idempotency_key": "idem-wrong-target",
        },
        headers=_headers(
            token,
            "book",
            customer_id,
            {"service_id": "svc_cleaning", "slot_id": first_slot},
        ),
    )
    assert response.status_code == 403
    assert client.get("/appointments", headers={"X-Verification-Token": token}).json()[
        "appointments"
    ] == []


def test_confirmation_ref_is_bound_to_patient() -> None:
    asha_token, _ = _identity()
    _, rohan_id = _identity(name="Rohan Mehta", dob="1992-11-03", phone="9812345678")
    slot = _slot()
    response = client.post(
        "/appointments",
        json={"service_id": "svc_cleaning", "slot_id": slot, "idempotency_key": "idem-wrong-patient"},
        headers=_headers(
            asha_token,
            "book",
            rohan_id,
            {"service_id": "svc_cleaning", "slot_id": slot},
        ),
    )
    assert response.status_code == 403


def test_expired_confirmation_is_rejected() -> None:
    token, customer_id = _identity()
    slot = _slot()
    response = client.post(
        "/appointments",
        json={"service_id": "svc_cleaning", "slot_id": slot, "idempotency_key": "idem-expired"},
        headers=_headers(
            token,
            "book",
            customer_id,
            {"service_id": "svc_cleaning", "slot_id": slot},
            ttl_seconds=-1,
        ),
    )
    assert response.status_code == 403


def test_slot_race_returns_conflict() -> None:
    token, customer_id = _identity()
    slot = _slot()
    response = client.post(
        "/appointments",
        json={"service_id": "svc_cleaning", "slot_id": slot, "idempotency_key": "idem-race"},
        headers={
            **_headers(
                token,
                "book",
                customer_id,
                {"service_id": "svc_cleaning", "slot_id": slot},
            ),
            "x-fault": "slot_taken",
        },
    )
    assert response.status_code == 409
    assert "taken" in response.json()["detail"].lower()


def test_other_patient_cannot_read_appointment() -> None:
    asha, asha_id = _identity()
    appointment = _book(asha, asha_id)
    rohan = _identity(name="Rohan Mehta", dob="1992-11-03", phone="9812345678")[0]
    response = client.get(
        f"/appointments/{appointment['appointment_id']}",
        headers={"X-Verification-Token": rohan},
    )
    assert response.status_code == 404


def test_cancel_and_reschedule() -> None:
    token, customer_id = _identity()
    appointment = _book(token, customer_id)
    appointment_id = appointment["appointment_id"]
    second_slot = client.get(
        "/availability",
        params={
            "service_id": "svc_cleaning",
            "date_from": (date.today() + timedelta(days=1)).isoformat(),
            "date_to": (date.today() + timedelta(days=10)).isoformat(),
        },
    ).json()["slots"][1]["slot_id"]

    moved = client.post(
        f"/appointments/{appointment_id}/reschedule",
        json={"new_slot_id": second_slot, "idempotency_key": "idem-move"},
        headers=_headers(
            token,
            "reschedule",
            customer_id,
            {"appointment_id": appointment_id, "new_slot_id": second_slot},
        ),
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["starts_at"] == second_slot

    cancelled = client.post(
        f"/appointments/{appointment_id}/cancel",
        json={"idempotency_key": "idem-cancel"},
        headers=_headers(
            token,
            "cancel",
            customer_id,
            {"appointment_id": appointment_id},
        ),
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
