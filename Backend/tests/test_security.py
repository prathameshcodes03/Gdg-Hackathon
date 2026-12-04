from fastapi.testclient import TestClient

from tests._helpers import dentist_id, future_date, make_patient, svc_id


def test_no_patient_data_in_public_endpoints(client: TestClient, db):
    # availability + dentists + services must not leak patient info
    sid = svc_id(db, "Dental consultation")
    r = client.get("/api/availability", params={"service_id": sid, "date": future_date(2)}).json()
    assert "patient" not in r and "contact_number" not in r
    assert client.get("/api/dentists").json()[0].get("contact_number") is None
    # no patient details in services
    assert "patient" not in client.get("/api/services").json()[0]


def test_cross_patient_access_blocked(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    p1, t1 = make_patient(db, name="Victim", phone="+919876543270")
    p2, t2 = make_patient(db, name="Attacker", phone="+919876543271")

    r = client.post("/api/appointments", headers={"X-Patient-Token": t1}, json={
        "patient_id": p1, "service_id": sid, "dentist_id": did,
        "appointment_date": future_date(2), "start_time": "09:00", "idempotency_key": "sec-1",
    })
    assert r.status_code == 201
    aid = r.json()["appointment"]["appointment_id"]

    # attacker (valid token for own patient) cannot access victim's appointment
    assert client.get(f"/api/appointments/{aid}", headers={"X-Patient-Token": t2}).status_code == 401
    # attacker cannot cancel victim's appointment
    assert client.delete(f"/api/appointments/{aid}", headers={"X-Patient-Token": t2}).status_code == 401
    # attacker cannot reschedule victim's appointment
    assert client.patch(f"/api/appointments/{aid}/reschedule", headers={"X-Patient-Token": t2},
                        json={"appointment_date": future_date(3), "start_time": "10:00"}).status_code == 401
    # attacker cannot read victim's patient record
    assert client.get(f"/api/patients/{p1}", headers={"X-Patient-Token": t2}).status_code == 401
    # attacker cannot book on behalf of victim without victim's token
    r = client.post("/api/appointments", headers={"X-Patient-Token": t2}, json={
        "patient_id": p1, "service_id": sid, "dentist_id": did,
        "appointment_date": future_date(4), "start_time": "09:00", "idempotency_key": "sec-2",
    })
    assert r.status_code == 401


def test_missing_token_rejected(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    pid, tok = make_patient(db, phone="+919876543272")
    r = client.post("/api/appointments", json={
        "patient_id": pid, "service_id": sid, "dentist_id": did,
        "appointment_date": future_date(2), "start_time": "09:00", "idempotency_key": "x",
    })
    assert r.status_code == 401


def test_no_internals_leaked_on_error(client: TestClient, db):
    r = client.get("/api/appointments/9999", headers={"X-Patient-Token": "x"})
    assert r.status_code == 404
    assert "Traceback" not in r.text and "sqlalchemy" not in r.text.lower()
    body = r.json()
    assert set(body["error"].keys()) <= {"code", "message", "details"}


def test_invalid_input_rejected(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    did = dentist_id(db, "Dr. A")
    pid, tok = make_patient(db, phone="+919876543273")
    # bad time format
    r = client.post("/api/appointments", headers={"X-Patient-Token": tok}, json={
        "patient_id": pid, "service_id": sid, "dentist_id": did,
        "appointment_date": future_date(2), "start_time": "25:99", "idempotency_key": "x",
    })
    assert r.status_code == 422
    # bad date
    r = client.post("/api/appointments", headers={"X-Patient-Token": tok}, json={
        "patient_id": pid, "service_id": sid, "dentist_id": did,
        "appointment_date": "2026-02-30", "start_time": "09:00", "idempotency_key": "x",
    })
    assert r.status_code == 422
    # missing idempotency key
    r = client.post("/api/appointments", headers={"X-Patient-Token": tok}, json={
        "patient_id": pid, "service_id": sid, "dentist_id": did,
        "appointment_date": future_date(2), "start_time": "09:00",
    })
    assert r.status_code == 422
