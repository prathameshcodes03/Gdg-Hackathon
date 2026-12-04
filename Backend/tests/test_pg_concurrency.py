"""Concurrency against PostgreSQL. No SQLite. Real threads + real sessions."""
import threading

from sqlalchemy import select

from app.core.database import make_session_factory
from app.models.appointment import Appointment
from app.models.dentist import Dentist
from app.models.service import Service
from app.schemas.patient import PatientCreate
from app.services.appointment_service import book_appointment, reschedule_appointment
from app.services.patient_service import create_patient
from tests._helpers import future_date


def _setup(db):
    sid = db.scalars(select(Service).where(Service.name == "Dental consultation")).one().id
    did = db.scalars(select(Dentist).where(Dentist.full_name == "Dr. A")).one().id
    return sid, did


def test_simultaneous_booking_attempts_one_succeeds(db):
    sid, did = _setup(db)
    p, tok, _ = create_patient(db, PatientCreate(full_name="A", contact_number="+919876543291"))
    engine = db.bind
    Session = make_session_factory(engine)
    day = future_date(5)
    results = []; lock = threading.Lock()

    def attempt(i):
        s = Session()
        try:
            book_appointment(s, patient_id=p.id, service_id=sid, dentist_id=did,
                             appointment_date=day, start_time="09:00", idempotency_key=f"sb-{i}", patient_token=tok)
            out = "success"
        except Exception as exc:  # noqa: BLE001
            out = type(exc).__name__
        finally:
            s.close()
        with lock: results.append(out)

    ts = [threading.Thread(target=attempt, args=(i,)) for i in range(2)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert results.count("success") == 1, results


def test_concurrent_rescheduling_and_booking(db):
    sid, did = _setup(db)
    p1, t1, _ = create_patient(db, PatientCreate(full_name="A", contact_number="+919876543292"))
    p2, t2, _ = create_patient(db, PatientCreate(full_name="B", contact_number="+919876543293"))
    day = future_date(6); target_day = future_date(7)

    # existing appointment for p1 at 09:00 on `day`
    book_appointment(db, patient_id=p1.id, service_id=sid, dentist_id=did,
                     appointment_date=day, start_time="09:00", idempotency_key="cr-base", patient_token=t1)
    appt = db.scalars(select(Appointment)).first()
    engine = db.bind; Session = make_session_factory(engine)
    results = []; lock = threading.Lock()

    def reschedule():
        s = Session()
        try:
            reschedule_appointment(s, appointment_id=appt.id, appointment_date=target_day,
                                   start_time="11:00", dentist_id=did, patient_token=t1)
            out = "success"
        except Exception as exc:  # noqa: BLE001
            out = type(exc).__name__
        finally:
            s.close()
        with lock: results.append(out)

    def book():
        s = Session()
        try:
            book_appointment(s, patient_id=p2.id, service_id=sid, dentist_id=did,
                             appointment_date=target_day, start_time="11:00", idempotency_key="cr-book", patient_token=t2)
            out = "success"
        except Exception as exc:  # noqa: BLE001
            out = type(exc).__name__
        finally:
            s.close()
        with lock: results.append(out)

    t1_ = threading.Thread(target=reschedule); t2_ = threading.Thread(target=book)
    t1_.start(); t2_.start(); t1_.join(); t2_.join()

    assert results.count("success") == 1, results
    # no overlapping CONFIRMED appointments for dentist on target day
    rows = db.scalars(select(Appointment).where(Appointment.status == "CONFIRMED")).all()
    confirmed = sorted((r.start_dt_utc, r.end_dt_utc) for r in rows if r.appointment_date.isoformat() == target_day)
    for (s1, e1), (s2, e2) in zip(confirmed, confirmed[1:]):
        assert e1 <= s2


def test_concurrent_rescheduling_two_appointments(db):
    sid, did = _setup(db)
    p1, t1, _ = create_patient(db, PatientCreate(full_name="A", contact_number="+919876543294"))
    p2, t2, _ = create_patient(db, PatientCreate(full_name="B", contact_number="+919876543295"))
    day = future_date(8); target_day = future_date(9)

    book_appointment(db, patient_id=p1.id, service_id=sid, dentist_id=did, appointment_date=day, start_time="09:00", idempotency_key="a", patient_token=t1)
    book_appointment(db, patient_id=p2.id, service_id=sid, dentist_id=did, appointment_date=day, start_time="10:00", idempotency_key="b", patient_token=t2)
    appts = db.scalars(select(Appointment).order_by(Appointment.id)).all()
    a1, a2 = appts[0], appts[1]
    engine = db.bind; Session = make_session_factory(engine)
    results = []; lock = threading.Lock()

    def move(appt_id, tok, tag):
        s = Session()
        try:
            reschedule_appointment(s, appointment_id=appt_id, appointment_date=target_day, start_time="11:00", dentist_id=did, patient_token=tok)
            out = "success"
        except Exception as exc:  # noqa: BLE001
            out = type(exc).__name__
        finally:
            s.close()
        with lock: results.append((tag, out))

    threads = [threading.Thread(target=move, args=(a1.id, t1, "a")), threading.Thread(target=move, args=(a2.id, t2, "b"))]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert sum(1 for _, o in results if o == "success") == 1, results
