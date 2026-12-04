"""PostgreSQL-level constraints. No SQLite. Runs against real PostgreSQL."""
from datetime import time, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models.appointment import STATUS_CONFIRMED, Appointment
from app.models.dentist import Dentist
from app.models.service import Service
from app.services.appointment_service import book_appointment
from app.services.patient_service import create_patient
from app.schemas.patient import PatientCreate
from app.utils.datetime_utils import local_to_utc, parse_iso_date
from tests._helpers import future_date


def _ids(db):
    did = db.scalars(select(Dentist).where(Dentist.full_name == "Dr. A")).one().id
    sid = db.scalars(select(Service).where(Service.name == "Dental consultation")).one().id
    p, tok, _ = create_patient(db, PatientCreate(full_name="C", contact_number="+919876543290"))
    return p.id, did, sid, tok


def _mk_appointment(dentist_id, patient_id, service_id, start_utc, end_utc, ref, status=STATUS_CONFIRMED):
    day = start_utc.astimezone(timezone.utc).date()
    return Appointment(
        patient_id=patient_id, dentist_id=dentist_id, service_id=service_id,
        appointment_date=day, start_time=time(9, 0), end_time=time(9, 30),
        start_dt_utc=start_utc, end_dt_utc=end_utc, status=status, booking_reference=ref,
    )


def test_db_exclusion_constraint_blocks_overlapping_confirmed(db):
    pid, did, sid, _ = _ids(db)
    day = parse_iso_date(future_date(2))
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Asia/Kolkata")
    s1 = local_to_utc(day, time(9, 0), tz)
    e1 = local_to_utc(day, time(9, 30), tz)
    s2 = local_to_utc(day, time(9, 15), tz)  # partial overlap
    e2 = local_to_utc(day, time(9, 45), tz)

    db.add(_mk_appointment(did, pid, sid, s1, e1, "X-1"))
    db.commit()
    db.add(_mk_appointment(did, pid, sid, s2, e2, "X-2"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    # rolled back; only first persists
    assert len(db.scalars(select(Appointment)).all()) == 1


def test_adjacent_non_overlapping_allowed(db):
    pid, did, sid, _ = _ids(db)
    day = parse_iso_date(future_date(2))
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Asia/Kolkata")
    s1 = local_to_utc(day, time(9, 0), tz); e1 = local_to_utc(day, time(9, 30), tz)
    s2 = local_to_utc(day, time(9, 30), tz); e2 = local_to_utc(day, time(10, 0), tz)
    db.add(_mk_appointment(did, pid, sid, s1, e1, "A-1")); db.commit()
    db.add(_mk_appointment(did, pid, sid, s2, e2, "A-2")); db.commit()  # half-open [) no overlap
    assert len(db.scalars(select(Appointment)).all()) == 2


def test_cancelled_does_not_block_overlap(db):
    pid, did, sid, _ = _ids(db)
    day = parse_iso_date(future_date(2))
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Asia/Kolkata")
    s1 = local_to_utc(day, time(9, 0), tz); e1 = local_to_utc(day, time(9, 30), tz)
    db.add(_mk_appointment(did, pid, sid, s1, e1, "C-1", status="CANCELLED")); db.commit()
    db.add(_mk_appointment(did, pid, sid, s1, e1, "C-2", status=STATUS_CONFIRMED)); db.commit()  # cancelled excluded
    assert len(db.scalars(select(Appointment)).all()) == 2


def test_unique_booking_reference(db):
    pid, did, sid, _ = _ids(db)
    day = parse_iso_date(future_date(2))
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Asia/Kolkata")
    s1 = local_to_utc(day, time(9, 0), tz); e1 = local_to_utc(day, time(9, 30), tz)
    s2 = local_to_utc(day, time(10, 0), tz); e2 = local_to_utc(day, time(10, 30), tz)
    db.add(_mk_appointment(did, pid, sid, s1, e1, "DUP")); db.commit()
    db.add(_mk_appointment(did, pid, sid, s2, e2, "DUP"))  # same ref, no overlap
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_successful_booking_persisted_verified(db):
    pid, did, sid, tok = _ids(db)
    res = book_appointment(db, patient_id=pid, service_id=sid, dentist_id=did,
                           appointment_date=future_date(3), start_time="09:00",
                           idempotency_key="pg-ok", patient_token=tok)
    assert res["verified"] is True
    aid = res["appointment"]["appointment_id"]
    row = db.get(Appointment, aid)
    assert row is not None and row.status == STATUS_CONFIRMED and row.dentist_id == did
