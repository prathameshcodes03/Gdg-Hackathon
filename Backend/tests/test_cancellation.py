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


def test_successful_cancellation(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    day = future_date(2)
    pid, tok = make_patient(db, phone="+919876543250")
    appt = _book(client, pid, tok, sid, day, "09:00", "c1", did)
    aid = appt["appointment_id"]

    r = client.delete(f"/api/appointments/{aid}", headers={"X-Patient-Token": tok})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["verified"] is True
    a = b["appointment"]
    assert a["status"] == "CANCELLED"
    assert a["cancellation_timestamp"] is not None
    # record preserved (not physically deleted)
    assert a["appointment_id"] == aid

    # slot freed: 09:00 available again
    av = client.get("/api/availability", params={"service_id": sid, "date": day, "dentist_id": did}).json()
    assert "09:00" in {s["start_time"] for s in av["slots"]}

    hist = audit_history(db, aid)
    assert "APPOINTMENT_CANCELLED" in [h["action"] for h in hist]


def test_cancel_nonexistent(client: TestClient, db):
    pid, tok = make_patient(db, phone="+919876543251")
    assert client.delete("/api/appointments/9999", headers={"X-Patient-Token": tok}).status_code == 404


def test_cancel_already_cancelled(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    pid, tok = make_patient(db, phone="+919876543252")
    appt = _book(client, pid, tok, sid, future_date(2), "09:00", "c1", did)
    aid = appt["appointment_id"]
    assert client.delete(f"/api/appointments/{aid}", headers={"X-Patient-Token": tok}).status_code == 200
    r = client.delete(f"/api/appointments/{aid}", headers={"X-Patient-Token": tok})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_STATE_TRANSITION"


def test_cancel_unauthorized(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    p1, t1 = make_patient(db, name="A", phone="+919876543253")
    p2, t2 = make_patient(db, name="B", phone="+919876543254")
    appt = _book(client, p1, t1, sid, future_date(2), "09:00", "c1", did)
    r = client.delete(f"/api/appointments/{appt['appointment_id']}", headers={"X-Patient-Token": t2})
    assert r.status_code == 401
