from fastapi.testclient import TestClient

from app.services.appointment_service import audit_history
from tests._helpers import dentist_id, future_date, make_patient, svc_id


def _book(client, pid, tok, sid, day, start, key, dentist):
    r = client.post("/api/appointments", headers={"X-Patient-Token": tok}, json={
        "patient_id": pid, "service_id": sid, "dentist_id": dentist,
        "appointment_date": day, "start_time": start, "idempotency_key": key,
    })
    assert r.status_code == 201, r.text
    return r.json()["appointment"]


def test_successful_reschedule(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    day = future_date(2)
    pid, tok = make_patient(db, phone="+919876543240")
    appt = _book(client, pid, tok, sid, day, "09:00", "r1", did)
    aid = appt["appointment_id"]

    new_day = future_date(3)
    r = client.patch(f"/api/appointments/{aid}/reschedule", headers={"X-Patient-Token": tok},
                     json={"appointment_date": new_day, "start_time": "10:00"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["verified"] is True
    a = b["appointment"]
    assert a["appointment_date"] == new_day and a["start_time"] == "10:00" and a["end_time"] == "10:30"
    assert a["status"] == "CONFIRMED"
    assert a["appointment_id"] == aid

    hist = audit_history(db, aid)
    actions = [h["action"] for h in hist]
    assert "APPOINTMENT_CREATED" in actions and "APPOINTMENT_RESCHEDULED" in actions


def test_reschedule_unavailable_new_slot(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    day = future_date(2)
    p1, t1 = make_patient(db, name="A", phone="+919876543241")
    p2, t2 = make_patient(db, name="B", phone="+919876543242")
    a = _book(client, p1, t1, sid, day, "09:00", "r1", did)
    _book(client, p2, t2, sid, day, "10:00", "r2", did)  # occupy 10:00-10:30

    r = client.patch(f"/api/appointments/{a['appointment_id']}/reschedule", headers={"X-Patient-Token": t1},
                     json={"appointment_date": day, "start_time": "10:00"})
    assert r.status_code == 409
    # original appointment unchanged
    cur = client.get(f"/api/appointments/{a['appointment_id']}", headers={"X-Patient-Token": t1}).json()
    assert cur["start_time"] == "09:00"


def test_reschedule_invalid_appointment(client: TestClient, db):
    pid, tok = make_patient(db, phone="+919876543243")
    r = client.patch("/api/appointments/9999/reschedule", headers={"X-Patient-Token": tok},
                     json={"appointment_date": future_date(2), "start_time": "10:00"})
    assert r.status_code == 404


def test_reschedule_cancelled_rejected(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    day = future_date(2)
    pid, tok = make_patient(db, phone="+919876543244")
    appt = _book(client, pid, tok, sid, day, "09:00", "r1", did)
    aid = appt["appointment_id"]
    client.delete(f"/api/appointments/{aid}", headers={"X-Patient-Token": tok})
    r = client.patch(f"/api/appointments/{aid}/reschedule", headers={"X-Patient-Token": tok},
                     json={"appointment_date": future_date(3), "start_time": "10:00"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_STATE_TRANSITION"


def test_reschedule_overlapping_other_appointment(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    day = future_date(2)
    p1, t1 = make_patient(db, name="A", phone="+919876543245")
    p2, t2 = make_patient(db, name="B", phone="+919876543246")
    a = _book(client, p1, t1, sid, day, "09:00", "r1", did)
    _book(client, p2, t2, sid, day, "11:00", "r2", did)  # 11:00-11:30
    # move a's 09:00 -> 11:00 overlaps
    r = client.patch(f"/api/appointments/{a['appointment_id']}/reschedule", headers={"X-Patient-Token": t1},
                     json={"appointment_date": day, "start_time": "11:00"})
    assert r.status_code == 409


def test_reschedule_unauthorized(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    p1, t1 = make_patient(db, name="A", phone="+919876543247")
    p2, t2 = make_patient(db, name="B", phone="+919876543248")
    a = _book(client, p1, t1, sid, future_date(2), "09:00", "r1", did)
    r = client.patch(f"/api/appointments/{a['appointment_id']}/reschedule", headers={"X-Patient-Token": t2},
                     json={"appointment_date": future_date(3), "start_time": "10:00"})
    assert r.status_code == 401
