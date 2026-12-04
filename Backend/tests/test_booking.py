import threading

from fastapi.testclient import TestClient

from tests._helpers import dentist_id, future_date, make_patient, svc_id


def _book(client, pid, tok, sid, day, start, key, dentist=None):
    payload = {
        "patient_id": pid, "service_id": sid, "appointment_date": day,
        "start_time": start, "idempotency_key": key,
    }
    if dentist is not None:
        payload["dentist_id"] = dentist
    return client.post("/api/appointments", headers={"X-Patient-Token": tok}, json=payload)


def test_successful_booking_verified(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    day = future_date(2)
    pid, tok = make_patient(db, phone="+919876543220")

    r = _book(client, pid, tok, sid, day, "09:00", "k1", dentist=did)
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["verified"] is True and b["replayed"] is False
    a = b["appointment"]
    assert a["status"] == "CONFIRMED"
    assert a["booking_reference"].startswith("DCL-")
    assert a["dentist"]["id"] == did
    assert a["service"]["id"] == sid
    assert a["appointment_date"] == day
    assert a["start_time"] == "09:00" and a["end_time"] == "09:30"
    assert a["appointment_id"] > 0

    # retrieval verified
    r2 = client.get(f"/api/appointments/{a['appointment_id']}", headers={"X-Patient-Token": tok})
    assert r2.status_code == 200
    assert r2.json()["booking_reference"] == a["booking_reference"]


def test_auto_assignment(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    day = future_date(2)
    pid, tok = make_patient(db, phone="+919876543221")
    r = _book(client, pid, tok, sid, day, "09:00", "k-auto", dentist=None)
    assert r.status_code == 201, r.text
    a = r.json()["appointment"]
    assert a["dentist"]["id"] in {dentist_id(db, "Dr. A"), dentist_id(db, "Dr. B")}
    assert a["dentist"]["full_name"]  # assigned dentist returned


def test_invalid_patient(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    r = _book(client, 9999, "x", sid, future_date(2), "09:00", "k", dentist=dentist_id(db, "Dr. A"))
    assert r.status_code == 404


def test_invalid_dentist(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    pid, tok = make_patient(db, phone="+919876543222")
    r = _book(client, pid, tok, sid, future_date(2), "09:00", "k", dentist=9999)
    assert r.status_code == 404


def test_invalid_service(client: TestClient, db):
    pid, tok = make_patient(db, phone="+919876543223")
    r = _book(client, pid, tok, 9999, future_date(2), "09:00", "k", dentist=dentist_id(db, "Dr. A"))
    assert r.status_code == 404


def test_inactive_service_rejected(client: TestClient, db):
    sid = svc_id(db, "Inactive service")
    pid, tok = make_patient(db, phone="+919876543224")
    r = _book(client, pid, tok, sid, future_date(2), "09:00", "k", dentist=dentist_id(db, "Dr. A"))
    assert r.status_code == 404


def test_dentist_not_qualified(client: TestClient, db):
    sid = svc_id(db, "Braces consultation")
    pid, tok = make_patient(db, phone="+919876543225")
    r = _book(client, pid, tok, sid, future_date(2), "10:00", "k", dentist=dentist_id(db, "Dr. A"))
    assert r.status_code == 400


def test_double_booking_same_slot(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    day = future_date(2)
    p1, t1 = make_patient(db, name="A", phone="+919876543226")
    p2, t2 = make_patient(db, name="B", phone="+919876543227")
    r1 = _book(client, p1, t1, sid, day, "09:00", "k-a", dentist=did)
    assert r1.status_code == 201
    r2 = _book(client, p2, t2, sid, day, "09:00", "k-b", dentist=did)
    assert r2.status_code == 409
    assert r2.json()["error"]["code"] in {"SLOT_UNAVAILABLE", "CONFLICT"}


def test_partial_overlap_rejected(client: TestClient, db):
    sid = svc_id(db, "Teeth cleaning")  # 45 min
    did = dentist_id(db, "Dr. A")
    day = future_date(2)
    p1, t1 = make_patient(db, name="A", phone="+919876543228")
    p2, t2 = make_patient(db, name="B", phone="+919876543229")
    # first: 09:00-09:45
    assert _book(client, p1, t1, sid, day, "09:00", "k-a", dentist=did).status_code == 201
    # partial overlap start 09:30-10:15
    r = _book(client, p2, t2, sid, day, "09:30", "k-b", dentist=did)
    assert r.status_code == 409
    # one ends exactly when other starts -> allowed
    r2 = _book(client, p2, t2, sid, day, "09:45", "k-c", dentist=did)
    assert r2.status_code == 201, r2.text


def test_outside_clinic_hours_rejected(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    pid, tok = make_patient(db, phone="+919876543230")
    r = _book(client, pid, tok, sid, future_date(2), "18:00", "k", dentist=did)
    assert r.status_code == 409


def test_cross_midnight_end_time_rejected_safely(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")  # 30 min -> 23:45 + 30 = 24:15
    did = dentist_id(db, "Dr. A")
    pid, tok = make_patient(db, phone="+919876543239")
    r = _book(client, pid, tok, sid, future_date(2), "23:45", "k-midnight", dentist=did)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "SLOT_UNAVAILABLE"


def test_outside_dentist_schedule_rejected(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. B")  # 10:00-16:00
    pid, tok = make_patient(db, phone="+919876543231")
    r = _book(client, pid, tok, sid, future_date(2), "09:00", "k", dentist=did)
    assert r.status_code == 409


def test_break_rejected(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    pid, tok = make_patient(db, phone="+919876543232")
    r = _book(client, pid, tok, sid, future_date(2), "13:00", "k", dentist=did)  # break 13-14
    assert r.status_code == 409


def test_past_date_rejected(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    pid, tok = make_patient(db, phone="+919876543233")
    r = _book(client, pid, tok, sid, "2000-01-01", "09:00", "k", dentist=did)
    assert r.status_code == 400


def test_unauthorized_booking(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    pid, tok = make_patient(db, phone="+919876543234")
    # missing token
    r = client.post("/api/appointments", json={
        "patient_id": pid, "service_id": sid, "dentist_id": did,
        "appointment_date": future_date(2), "start_time": "09:00", "idempotency_key": "k",
    })
    assert r.status_code == 401


# ---------- idempotency ----------

def test_idempotency_same_key_identical_payload(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    day = future_date(2)
    pid, tok = make_patient(db, phone="+919876543235")
    payload = {"patient_id": pid, "service_id": sid, "dentist_id": did,
               "appointment_date": day, "start_time": "09:00", "idempotency_key": "idem-1"}
    r1 = client.post("/api/appointments", headers={"X-Patient-Token": tok}, json=payload)
    assert r1.status_code == 201
    r2 = client.post("/api/appointments", headers={"X-Patient-Token": tok}, json=payload)
    assert r2.status_code == 201
    assert r2.json()["replayed"] is True
    assert r2.json()["appointment"]["appointment_id"] == r1.json()["appointment"]["appointment_id"]

    # no duplicate created
    r = client.get("/api/availability", params={"service_id": sid, "date": day, "dentist_id": did})
    assert "09:00" not in {s["start_time"] for s in r.json()["slots"]}


def test_idempotency_same_key_different_payload(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    day = future_date(2)
    pid, tok = make_patient(db, phone="+919876543236")
    base = {"patient_id": pid, "service_id": sid, "dentist_id": did,
            "appointment_date": day, "start_time": "09:00", "idempotency_key": "idem-2"}
    assert client.post("/api/appointments", headers={"X-Patient-Token": tok}, json=base).status_code == 201
    changed = dict(base, start_time="10:00")
    r = client.post("/api/appointments", headers={"X-Patient-Token": tok}, json=changed)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "CONFLICT"


# ---------- concurrency (PostgreSQL; real threads + real sessions) ----------

def test_concurrent_booking_attempts(db):
    from sqlalchemy import select

    from app.models.dentist import Dentist
    from app.models.service import Service
    from app.schemas.patient import PatientCreate
    from app.services.appointment_service import book_appointment
    from app.services.patient_service import create_patient
    from app.core.database import make_session_factory

    sid = db.scalars(select(Service).where(Service.name == "Dental consultation")).one().id
    did = db.scalars(select(Dentist).where(Dentist.full_name == "Dr. A")).one().id
    p, tok, _ = create_patient(db, PatientCreate(full_name="C", contact_number="+919876543237"))
    pid = p.id

    engine = db.bind
    Session = make_session_factory(engine)
    day = future_date(5)
    results: list[str] = []
    lock = threading.Lock()

    def attempt(i: int):
        session = Session()
        try:
            book_appointment(
                session, patient_id=pid, service_id=sid, dentist_id=did,
                appointment_date=day, start_time="09:00", idempotency_key=f"conc-{i}",
                patient_token=tok,
            )
            outcome = "success"
        except Exception as exc:  # noqa: BLE001
            outcome = type(exc).__name__
        finally:
            session.close()
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=attempt, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert results.count("success") == 1, results
    assert len(results) == 2
    # exactly one appointment persisted
    from app.models.appointment import Appointment

    assert db.scalars(select(Appointment)).all().__len__() == 1
