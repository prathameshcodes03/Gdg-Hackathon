from fastapi.testclient import TestClient


def test_health(client: TestClient):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["database"]["connected"] is True
    assert "no medical diagnosis" in body["scope"]


def test_clinic(client: TestClient):
    r = client.get("/api/clinic")
    assert r.status_code == 200
    b = r.json()
    assert b["name"] == "Test Clinic"
    assert b["timezone"] == "Asia/Kolkata"
    assert b["opening_hours"] == "09:00"
    assert b["closing_hours"] == "18:00"
    assert isinstance(b["working_days"], list) and 1 in b["working_days"]
    assert "address" in b and "contact_number" in b


def test_dentists_list_and_detail(client: TestClient):
    r = client.get("/api/dentists")
    assert r.status_code == 200
    dentists = r.json()
    assert len(dentists) >= 2
    names = {d["full_name"] for d in dentists}
    assert {"Dr. A", "Dr. B"} <= names
    specs = {d["specialization"] for d in dentists}
    assert "General Dentistry" in specs and "Orthodontics" in specs
    # no patient data leakage
    for d in dentists:
        assert "patient" not in d
        assert "contact_number" not in d

    dentist_id = dentists[0]["id"]
    r2 = client.get(f"/api/dentists/{dentist_id}")
    assert r2.status_code == 200
    assert r2.json()["id"] == dentist_id

    r3 = client.get(f"/api/dentists/{dentist_id}/schedule")
    assert r3.status_code == 200
    sched = r3.json()
    assert len(sched) == 7
    assert sched[0]["start_time"] == "09:00"


def test_dentist_not_found(client: TestClient):
    assert client.get("/api/dentists/9999").status_code == 404
    assert client.get("/api/dentists/9999/schedule").status_code == 404


def test_services(client: TestClient):
    r = client.get("/api/services")
    assert r.status_code == 200
    names = {s["name"] for s in r.json()}
    assert "Dental consultation" in names
    assert "Teeth cleaning" in names
    assert "Braces consultation" in names
    # inactive not listed
    assert "Inactive service" not in names
    for s in r.json():
        assert s["duration_minutes"] > 0


def test_service_detail_and_not_found(client: TestClient, db):
    from sqlalchemy import select

    from app.models.service import Service

    sid = db.scalars(select(Service).where(Service.name == "Dental consultation")).one().id
    r = client.get(f"/api/services/{sid}")
    assert r.status_code == 200
    assert r.json()["name"] == "Dental consultation"
    assert client.get("/api/services/9999").status_code == 404
