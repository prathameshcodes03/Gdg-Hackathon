from fastapi.testclient import TestClient

from tests._helpers import dentist_id, future_date, make_patient, svc_id


def test_valid_available_slot(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    day = future_date(2)
    r = client.get("/api/availability", params={"service_id": sid, "date": day})
    assert r.status_code == 200
    b = r.json()
    assert b["service_id"] == sid
    assert b["duration_minutes"] == 30
    assert len(b["slots"]) > 0
    slot = b["slots"][0]
    assert slot["appointment_date"] == day
    assert slot["start_time"] == "09:00" and slot["end_time"] == "09:30"
    assert slot["dentist_id"] in b["available_dentists"]
    assert slot["dentist_id"] in b["eligible_dentists"]


def test_break_excluded(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    day = future_date(2)
    did = dentist_id(db, "Dr. A")
    r = client.get("/api/availability", params={"service_id": sid, "date": day, "dentist_id": did})
    starts = {s["start_time"] for s in r.json()["slots"]}
    assert "12:30" in starts  # 12:30-13:00 ends exactly at break start
    assert "13:00" not in starts
    assert "13:30" not in starts


def test_outside_clinic_hours(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    day = future_date(2)
    r = client.get("/api/availability", params={"service_id": sid, "date": day})
    starts = {s["start_time"] for s in r.json()["slots"]}
    assert "08:30" not in starts and "18:00" not in starts
    assert all("09:00" <= s <= "17:30" for s in starts)


def test_dentist_not_qualified(client: TestClient, db):
    sid = svc_id(db, "Braces consultation")  # requires Orthodontics
    day = future_date(2)
    did = dentist_id(db, "Dr. A")  # General Dentistry
    r = client.get("/api/availability", params={"service_id": sid, "date": day, "dentist_id": did})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_eligible_dentist_only_for_specialization(client: TestClient, db):
    sid = svc_id(db, "Braces consultation")
    day = future_date(2)
    r = client.get("/api/availability", params={"service_id": sid, "date": day})
    b = r.json()
    braces_dentist = dentist_id(db, "Dr. B")
    assert b["eligible_dentists"] == [braces_dentist]
    assert all(s["dentist_id"] == braces_dentist for s in b["slots"])


def test_dentist_filter(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    day = future_date(2)
    did = dentist_id(db, "Dr. B")
    r = client.get("/api/availability", params={"service_id": sid, "date": day, "dentist_id": did})
    assert r.status_code == 200
    assert all(s["dentist_id"] == did for s in r.json()["slots"])
    assert r.json()["dentist_id_filter"] == did


def test_inactive_service_rejected(client: TestClient, db):
    sid = svc_id(db, "Inactive service")
    r = client.get("/api/availability", params={"service_id": sid, "date": future_date(2)})
    assert r.status_code == 404


def test_invalid_service_rejected(client: TestClient):
    r = client.get("/api/availability", params={"service_id": 9999, "date": future_date(2)})
    assert r.status_code == 404


def test_invalid_date_rejected(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    assert client.get("/api/availability", params={"service_id": sid, "date": "not-a-date"}).status_code == 400
    assert client.get("/api/availability", params={"service_id": sid, "date": "2026-13-99"}).status_code == 400


def test_past_date_rejected(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    r = client.get("/api/availability", params={"service_id": sid, "date": "2000-01-01"})
    assert r.status_code == 400


def test_occupied_slot_removed(client: TestClient, db):
    sid = svc_id(db, "Dental consultation")
    day = future_date(3)
    did = dentist_id(db, "Dr. A")
    pid, tok = make_patient(db, phone="+919876543211")

    # book 09:30-10:00 for Dr. A
    rb = client.post("/api/appointments", headers={"X-Patient-Token": tok}, json={
        "patient_id": pid, "service_id": sid, "dentist_id": did,
        "appointment_date": day, "start_time": "09:30", "idempotency_key": "occ-1",
    })
    assert rb.status_code == 201, rb.text

    r = client.get("/api/availability", params={"service_id": sid, "date": day, "dentist_id": did})
    starts = {s["start_time"] for s in r.json()["slots"]}
    assert "09:30" not in starts
    assert "09:00" in starts  # 09:00-09:30 does not overlap occupied 09:30-10:00
    assert "10:00" in starts  # adjacent slot does not overlap occupied ending 10:00

