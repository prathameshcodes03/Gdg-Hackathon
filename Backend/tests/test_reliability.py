import pytest
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.exceptions import UnavailableError
from app.models.appointment import Appointment
from app.services.appointment_service import book_appointment
from app.services.patient_service import create_patient
from app.schemas.patient import PatientCreate
from tests._helpers import dentist_id, future_date, svc_id


def test_failed_booking_rolls_back_no_partial_appointment(client, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    day = future_date(2)
    p, tok, _ = create_patient(db, PatientCreate(full_name="X", contact_number="+919876543260"))
    before = db.scalars(select(Appointment)).all()
    n_before = len(before)

    # occupied slot -> UnavailableError; must not create a partial appointment
    with pytest.raises(UnavailableError):
        book_appointment(db, patient_id=p.id, service_id=sid, dentist_id=did,
                         appointment_date=day, start_time="18:00",  # outside hours
                         idempotency_key="fail-1", patient_token=tok)

    after = db.scalars(select(Appointment)).all()
    assert len(after) == n_before
    # no idempotency record persisted for failed op
    from app.models.idempotency import IdempotencyRecord

    assert db.scalars(select(IdempotencyRecord).where(IdempotencyRecord.request_key == "fail-1")).first() is None


def test_database_error_returns_safe_500(client, db, monkeypatch):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    p, tok, _ = create_patient(db, PatientCreate(full_name="X", contact_number="+919876543261"))

    # force a DB error inside transaction
    def boom(*a, **k):
        raise SQLAlchemyError("simulated db failure")

    monkeypatch.setattr("app.services.appointment_service.is_slot_available", boom)

    r = client.post("/api/appointments", headers={"X-Patient-Token": tok}, json={
        "patient_id": p.id, "service_id": sid, "dentist_id": did,
        "appointment_date": future_date(2), "start_time": "09:00", "idempotency_key": "db-err",
    })
    # SQLAlchemyError -> safe 500; no internals leaked
    assert r.status_code == 500
    body = r.json()
    assert body["error"]["code"] in {"INTERNAL_ERROR", "DATABASE_ERROR"}
    assert "simulated db failure" not in r.text  # no internals leaked


def test_read_after_write_verification_present(client, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    p, tok, _ = create_patient(db, PatientCreate(full_name="X", contact_number="+919876543262"))
    r = client.post("/api/appointments", headers={"X-Patient-Token": tok}, json={
        "patient_id": p.id, "service_id": sid, "dentist_id": did,
        "appointment_date": future_date(2), "start_time": "09:00", "idempotency_key": "raw-1",
    })
    assert r.status_code == 201
    a = r.json()["appointment"]
    # persisted row matches returned
    row = db.get(Appointment, a["appointment_id"])
    assert row is not None and row.status == "CONFIRMED"
    assert row.booking_reference == a["booking_reference"]
    assert row.dentist_id == did
