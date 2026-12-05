"""Regression tests for durable, single-use confirmation grants.

The signed confirmation reference carries a unique ``jti``. These tests prove
that one issued grant can authorize at most one committed mutation:

- replaying a booking grant after the slot was freed by cancellation, even with
  a changed client idempotency key, must not create a second appointment;
- replaying an old reschedule grant after a newer reschedule must not move the
  appointment back or add another audit row;
- concurrent same-grant retries commit exactly once.

They use real PostgreSQL (the shared test harness), the real gateway, and the
backend service layer. No SQLite.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import threading
import time
import uuid
from datetime import date, datetime

from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import make_session_factory
from app.models.appointment import Appointment
from app.models.audit_log import AuditLog
from app.models.confirmation_grant import ConfirmationGrant
from app.models.idempotency import IdempotencyRecord
from app.schemas.patient import PatientCreate
from app.services.appointment_service import book_appointment
from app.services.patient_service import create_patient
from tests._helpers import future_date, svc_id

SECRET = get_settings().confirmation_secret
CALLER = {"full_name": "Grant Tester", "date_of_birth": date(1987, 4, 12)}


# ── Helpers ────────────────────────────────────────────────────────
def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _mint_ref(
    call_id: str,
    action: str,
    patient_id: str,
    target: dict[str, str],
    *,
    ttl_seconds: int = 120,
    jti: str | None = None,
) -> str:
    payload = {
        "call_id": call_id,
        "action": action,
        "patient_id": str(patient_id),
        "target": {key: str(value).strip() for key, value in target.items()},
        "exp": int(time.time()) + ttl_seconds,
        "jti": jti or uuid.uuid4().hex,
    }
    body = _b64(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    )
    sig = hmac.new(SECRET.encode(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def _patient(db, phone: str):
    patient, token, _ = create_patient(
        db,
        PatientCreate(
            full_name=CALLER["full_name"],
            contact_number=phone,
            date_of_birth=CALLER["date_of_birth"],
        ),
    )
    return patient, token


def _identity(client, patient) -> str:
    response = client.post(
        "/api/agent/identity/verify",
        json={
            "name": patient.full_name,
            "phone": patient.contact_number,
            "dob": patient.date_of_birth.isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["verified"] is True, data
    return data["token"]


def _slots(client, service_id: int, count: int = 4) -> list[str]:
    response = client.get(
        "/api/agent/availability",
        params={
            "service_id": str(service_id),
            "date_from": future_date(1),
            "date_to": future_date(7),
        },
    )
    assert response.status_code == 200, response.text
    slots = [slot["slot_id"] for slot in response.json()["slots"]]
    assert len(slots) >= count, slots
    return slots[:count]


def _headers(token: str, call_id: str, ref: str) -> dict[str, str]:
    return {
        "X-Verification-Token": token,
        "X-Call-Id": call_id,
        "X-Confirmation-Ref": ref,
    }


def _book(client, token, call_id, patient_id, service_id, slot, key, ref):
    return client.post(
        "/api/agent/appointments",
        json={
            "service_id": str(service_id),
            "slot_id": slot,
            "idempotency_key": key,
        },
        headers=_headers(token, call_id, ref),
    )


def _reschedule(client, token, call_id, appointment_id, slot, key, ref):
    return client.post(
        f"/api/agent/appointments/{appointment_id}/reschedule",
        json={"new_slot_id": slot, "idempotency_key": key},
        headers=_headers(token, call_id, ref),
    )


def _cancel(client, token, call_id, appointment_id, key, ref):
    return client.post(
        f"/api/agent/appointments/{appointment_id}/cancel",
        json={"idempotency_key": key},
        headers=_headers(token, call_id, ref),
    )


def _audit_actions(db, appointment_id: int) -> list[str]:
    db.expire_all()
    return list(
        db.scalars(
            select(AuditLog.action)
            .where(AuditLog.appointment_id == appointment_id)
            .order_by(AuditLog.id)
        ).all()
    )


def _count(db, model, *criteria) -> int:
    db.expire_all()
    return len(db.scalars(select(model).where(*criteria)).all())


# ── Tests ──────────────────────────────────────────────────────────
def test_replayed_booking_grant_cannot_book_again_after_cancellation(client, db):
    service_id = svc_id(db, "Dental consultation")
    patient, _ = _patient(db, "+919876543301")
    token = _identity(client, patient)
    slot = _slots(client, service_id, 1)[0]
    call_id = f"call-{uuid.uuid4().hex}"
    target = {"service_id": str(service_id), "slot_id": slot}
    book_ref = _mint_ref(call_id, "book", patient.id, target)
    book_key = f"idem-{uuid.uuid4().hex}"

    booked = _book(
        client, token, call_id, patient.id, service_id, slot, book_key, book_ref
    )
    assert booked.status_code == 201, booked.text
    appointment_id = int(booked.json()["appointment_id"])
    assert booked.json()["replayed"] is False

    cancel_ref = _mint_ref(
        call_id, "cancel", patient.id, {"appointment_id": str(appointment_id)}
    )
    cancelled = _cancel(
        client,
        token,
        call_id,
        appointment_id,
        f"cancel-{uuid.uuid4().hex}",
        cancel_ref,
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"

    # The slot is free again. Replaying the original booking grant with a
    # *changed* client key must be rejected, not booked a second time.
    replay = _book(
        client,
        token,
        call_id,
        patient.id,
        service_id,
        slot,
        f"idem-{uuid.uuid4().hex}",
        book_ref,
    )
    assert replay.status_code == 409, replay.text
    assert replay.json()["error"]["code"] == "CONFLICT"

    # An exact retry (same key) is allowed and returns the original response,
    # still without a new row or audit event.
    exact = _book(
        client, token, call_id, patient.id, service_id, slot, book_key, book_ref
    )
    assert exact.status_code == 201, exact.text
    assert int(exact.json()["appointment_id"]) == appointment_id
    assert exact.json()["replayed"] is True

    assert _count(db, Appointment, Appointment.patient_id == patient.id) == 1
    assert _audit_actions(db, appointment_id) == [
        "APPOINTMENT_CREATED",
        "APPOINTMENT_CANCELLED",
    ]

    # A genuinely new caller confirmation (new grant) may perform a new
    # operation on the freed slot.
    fresh_ref = _mint_ref(call_id, "book", patient.id, target)
    fresh = _book(
        client,
        token,
        call_id,
        patient.id,
        service_id,
        slot,
        f"idem-{uuid.uuid4().hex}",
        fresh_ref,
    )
    assert fresh.status_code == 201, fresh.text
    assert int(fresh.json()["appointment_id"]) != appointment_id
    assert _count(db, Appointment, Appointment.patient_id == patient.id) == 2


def test_stale_reschedule_grant_cannot_undo_fresh_reschedule(client, db):
    service_id = svc_id(db, "Dental consultation")
    patient, _ = _patient(db, "+919876543302")
    token = _identity(client, patient)
    slots = _slots(client, service_id, 4)
    call_id = f"call-{uuid.uuid4().hex}"

    book_ref = _mint_ref(
        call_id,
        "book",
        patient.id,
        {"service_id": str(service_id), "slot_id": slots[0]},
    )
    booked = _book(
        client,
        token,
        call_id,
        patient.id,
        service_id,
        slots[0],
        f"idem-{uuid.uuid4().hex}",
        book_ref,
    )
    assert booked.status_code == 201, booked.text
    appointment_id = int(booked.json()["appointment_id"])

    first_ref = _mint_ref(
        call_id,
        "reschedule",
        patient.id,
        {"appointment_id": str(appointment_id), "new_slot_id": slots[1]},
    )
    first_key = f"move1-{uuid.uuid4().hex}"
    first = _reschedule(
        client, token, call_id, appointment_id, slots[1], first_key, first_ref
    )
    assert first.status_code == 200, first.text
    assert first.json()["starts_at"] == slots[1]

    second_ref = _mint_ref(
        call_id,
        "reschedule",
        patient.id,
        {"appointment_id": str(appointment_id), "new_slot_id": slots[2]},
    )
    second = _reschedule(
        client,
        token,
        call_id,
        appointment_id,
        slots[2],
        f"move2-{uuid.uuid4().hex}",
        second_ref,
    )
    assert second.status_code == 200, second.text
    assert second.json()["starts_at"] == slots[2]
    assert _audit_actions(db, appointment_id).count("APPOINTMENT_RESCHEDULED") == 2

    # A stale grant replayed with a changed key must not move the appointment
    # back to the old slot.
    stale = _reschedule(
        client,
        token,
        call_id,
        appointment_id,
        slots[1],
        f"move1-{uuid.uuid4().hex}",
        first_ref,
    )
    assert stale.status_code == 409, stale.text
    assert stale.json()["error"]["code"] == "CONFLICT"

    # An exact retry is allowed to return the original response, but it still
    # performs no mutation.
    exact = _reschedule(
        client, token, call_id, appointment_id, slots[1], first_key, first_ref
    )
    assert exact.status_code == 200, exact.text

    db.expire_all()
    row = db.get(Appointment, appointment_id)
    assert row.status == "CONFIRMED"
    assert row.start_time.strftime("%H:%M") == datetime.fromisoformat(slots[2]).strftime(
        "%H:%M"
    )
    assert _audit_actions(db, appointment_id).count("APPOINTMENT_RESCHEDULED") == 2

    # A fresh confirmation may move the appointment again.
    third_ref = _mint_ref(
        call_id,
        "reschedule",
        patient.id,
        {"appointment_id": str(appointment_id), "new_slot_id": slots[0]},
    )
    third = _reschedule(
        client,
        token,
        call_id,
        appointment_id,
        slots[0],
        f"move3-{uuid.uuid4().hex}",
        third_ref,
    )
    assert third.status_code == 200, third.text
    assert third.json()["starts_at"] == slots[0]
    assert _audit_actions(db, appointment_id).count("APPOINTMENT_RESCHEDULED") == 3


def test_same_grant_concurrent_booking_retries_commit_once(db, monkeypatch):
    class _NoLock:
        """Remove the in-process lock so the DB-level grant race is exercised."""

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

    monkeypatch.setattr(
        "app.services.appointment_service.booking_lock", _NoLock()
    )

    service_id = svc_id(db, "Dental consultation")
    patient, token = _patient(db, "+919876543303")
    confirmation_id = f"grant-{uuid.uuid4().hex}"
    idempotency_key = f"idem-{uuid.uuid4().hex}"
    day = future_date(2)

    Session = make_session_factory(db.bind)
    results: list[dict] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def attempt() -> None:
        session = Session()
        try:
            result = book_appointment(
                session,
                patient_id=patient.id,
                service_id=service_id,
                dentist_id=None,
                appointment_date=day,
                start_time="11:00",
                idempotency_key=idempotency_key,
                patient_token=token,
                confirmation_id=confirmation_id,
            )
            with lock:
                results.append(result)
        except BaseException as exc:  # noqa: BLE001 - surfaced below
            with lock:
                errors.append(exc)
        finally:
            session.close()

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert not errors, errors
    assert len(results) == 2, results
    appointment_ids = {
        int(result["appointment"]["appointment_id"]) for result in results
    }
    assert len(appointment_ids) == 1, results
    assert sorted(result["replayed"] for result in results) == [False, True]

    appointment_id = appointment_ids.pop()
    assert _count(db, Appointment, Appointment.patient_id == patient.id) == 1
    assert _count(
        db,
        AuditLog,
        AuditLog.appointment_id == appointment_id,
        AuditLog.action == "APPOINTMENT_CREATED",
    ) == 1
    assert _count(
        db,
        ConfirmationGrant,
        ConfirmationGrant.confirmation_id == confirmation_id,
    ) == 1
    assert _count(
        db, IdempotencyRecord, IdempotencyRecord.request_key == idempotency_key
    ) == 1
