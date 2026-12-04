from fastapi.testclient import TestClient

from tests._helpers import make_patient


def test_register_valid_patient(client: TestClient):
    r = client.post("/api/patients", json={
        "full_name": "Jane Doe", "contact_number": "+91 98765-43210", "email": "jane@example.com",
    })
    assert r.status_code == 201
    b = r.json()
    assert b["id"] > 0
    assert b["full_name"] == "Jane Doe"
    assert b["contact_number"] == "+919876543210"  # normalized
    assert b["created"] is True
    assert b["patient_access_token"]  # issued once


def test_invalid_name_and_contact(client: TestClient):
    assert client.post("/api/patients", json={"full_name": "  ", "contact_number": "+919876543210"}).status_code == 422
    assert client.post("/api/patients", json={"full_name": "X", "contact_number": "abc"}).status_code in (400, 422)
    assert client.post("/api/patients", json={"full_name": "X", "contact_number": "12"}).status_code in (400, 422)


def test_invalid_email(client: TestClient):
    r = client.post("/api/patients", json={"full_name": "X", "contact_number": "+919876543210", "email": "not-an-email"})
    assert r.status_code == 422


def test_duplicate_avoidance(client: TestClient):
    payload = {"full_name": "John Smith", "contact_number": "+919876543212"}
    r1 = client.post("/api/patients", json=payload).json()
    r2 = client.post("/api/patients", json=payload).json()
    assert r1["id"] == r2["id"]
    assert r2["created"] is False
    assert r2["patient_access_token"] is None  # not re-issued


def test_patient_access_requires_token(client: TestClient, db):
    pid, tok = make_patient(db, phone="+919876543213")
    # no token
    assert client.get(f"/api/patients/{pid}").status_code == 401
    # wrong token
    assert client.get(f"/api/patients/{pid}", headers={"X-Patient-Token": "wrong"}).status_code == 401
    # correct token
    r = client.get(f"/api/patients/{pid}", headers={"X-Patient-Token": tok})
    assert r.status_code == 200
    assert r.json()["id"] == pid
    # no extra PII fields
    assert set(r.json().keys()) <= {"id", "full_name", "contact_number", "email", "created_at", "updated_at"}


def test_patient_not_found(client: TestClient):
    assert client.get("/api/patients/9999", headers={"X-Patient-Token": "x"}).status_code == 404
