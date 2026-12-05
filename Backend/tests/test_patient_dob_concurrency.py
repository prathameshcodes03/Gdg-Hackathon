"""Independent-session concurrency regression for admin DOB enrollment.

``enroll_patient_date_of_birth`` is fill-only. Its NULL check and write must be
one atomic step: if two staff requests each open their own transaction, read
NULL, and write, the second silently overwrites the first and a second audit row
is produced. The service holds a row lock (``SELECT ... FOR UPDATE``) so exactly
one request enrolls and audits; the other re-reads the committed value and is
either an identical-value no-op or a 409 conflict.

These tests use real PostgreSQL, real threads, and a separate Session/connection
per thread, matching the production request-per-session path.
"""
import json
import threading
from datetime import date

from sqlalchemy import select

from app.core.database import make_session_factory
from app.core.exceptions import ConflictError
from app.models.audit_log import AuditLog
from app.models.patient import Patient
from app.services.patient_service import (
    AUDIT_ACTION_PATIENT_DOB_ENROLLED,
    enroll_patient_date_of_birth,
)


def _legacy_patient(db, *, name: str, phone: str) -> int:
    """A pre-0005 style record: no DOB, no normalized identity keys."""
    patient = Patient(
        full_name=name,
        contact_number=phone,
        access_token_hash="0" * 64,
    )
    db.add(patient)
    db.commit()
    return patient.id


def _race_enrollment(
    db, *, patient_id: int, dobs: list[date]
) -> tuple[list[tuple[date, bool]], list[tuple[date, BaseException]]]:
    """Call enrollment from one independent session/thread per DOB."""
    Session = make_session_factory(db.bind)
    barrier = threading.Barrier(len(dobs))
    results: list[tuple[date, bool]] = []
    errors: list[tuple[date, BaseException]] = []
    lock = threading.Lock()

    def attempt(dob: date) -> None:
        session = Session()
        try:
            # Release both threads into the service at (nearly) the same time so
            # the transaction interleaving is exercised rather than serialized
            # by thread start-up.
            barrier.wait(timeout=10)
            _, enrolled = enroll_patient_date_of_birth(
                session,
                patient_id=patient_id,
                date_of_birth=dob,
                admin_user_id=7,
            )
            with lock:
                results.append((dob, enrolled))
        except BaseException as exc:  # noqa: BLE001 - asserted below
            with lock:
                errors.append((dob, exc))
        finally:
            session.close()

    threads = [threading.Thread(target=attempt, args=(dob,)) for dob in dobs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive(), "enrollment thread did not finish"

    return results, errors


def _stored_dob(db, patient_id: int) -> date | None:
    db.expire_all()
    patient = db.get(Patient, patient_id)
    assert patient is not None
    return patient.date_of_birth


def _audits(db, patient_id: int) -> list[AuditLog]:
    db.expire_all()
    return list(
        db.scalars(
            select(AuditLog).where(
                AuditLog.patient_id == patient_id,
                AuditLog.action == AUDIT_ACTION_PATIENT_DOB_ENROLLED,
            )
        ).all()
    )


def test_concurrent_different_dobs_one_winner_one_audit(db):
    patient_id = _legacy_patient(
        db, name="Race Different", phone="+919876546001"
    )
    first, second = date(1987, 4, 12), date(1990, 1, 1)

    results, errors = _race_enrollment(
        db, patient_id=patient_id, dobs=[first, second]
    )

    assert len(results) == 1, results
    assert len(errors) == 1, errors
    winner, enrolled = results[0]
    assert enrolled is True
    assert isinstance(errors[0][1], ConflictError)

    # One winning value survives; the loser did not overwrite it.
    assert _stored_dob(db, patient_id) == winner

    # Exactly one DOB-free audit row for this patient.
    audits = _audits(db, patient_id)
    assert len(audits) == 1, audits
    assert audits[0].details == json.dumps({"enrolled": True})
    assert str(first) not in (audits[0].details or "")
    assert str(second) not in (audits[0].details or "")


def test_concurrent_identical_dobs_enroll_once(db):
    patient_id = _legacy_patient(
        db, name="Race Identical", phone="+919876546002"
    )
    dob = date(1987, 4, 12)

    results, errors = _race_enrollment(db, patient_id=patient_id, dobs=[dob, dob])

    assert not errors, errors
    assert len(results) == 2, results
    # One request wrote the value; the other observed it and no-op'd.
    assert sorted(enrolled for _, enrolled in results) == [False, True]
    assert _stored_dob(db, patient_id) == dob
    assert len(_audits(db, patient_id)) == 1
