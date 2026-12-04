"""Regression: ownership checks + JWT/legacy coexistence for existing APIs."""
from tests._helpers import future_date, make_admin, make_patient_with_user, svc_id


def test_patient_cannot_access_another_patient_profile(client, db):
    ra = client.post("/api/auth/register", json={
        "name": "Victim", "email": "v@example.invalid",
        "phone": "+919876543270", "password": "StrongPassword123",
    })
    assert ra.status_code == 201, ra.text
    pid_a = ra.json()["user"]["patient_id"]
    rb = client.post("/api/auth/register", json={
        "name": "Attacker", "email": "a@example.invalid",
        "phone": "+919876543271", "password": "StrongPassword123",
    })
    assert rb.status_code == 201, rb.text
    pid_b = rb.json()["user"]["patient_id"]
    tb = client.post("/api/auth/login", json={"email": "a@example.invalid", "password": "StrongPassword123"})
    assert tb.status_code == 200, tb.text
    token_b = tb.json()["access_token"]
    # attacker with JWT tries victim's profile
    r = client.get(f"/api/patients/{pid_a}", headers={"Authorization": f"Bearer {token_b}"})
    assert r.status_code == 403
    # attacker views own profile
    r = client.get(f"/api/patients/{pid_b}", headers={"Authorization": f"Bearer {token_b}"})
    assert r.status_code == 200
    assert r.json()["id"] == pid_b


def test_patient_derives_patient_id_from_jwt(client, db):
    pid, uid = make_patient_with_user(db, email="lp@example.invalid", password="StrongPassword123")
    token = client.post("/api/auth/login", json={"email": "LP@EXAMPLE.INVALID", "password": "StrongPassword123"}).json()["access_token"]
    sid = svc_id(db, "Dental consultation")
    did = None  # auto-assign
    day = future_date(2)
    # booking without patient_id? schema requires patient_id. Provide own id -> OK.
    r = client.post("/api/appointments", headers={"Authorization": f"Bearer {token}"}, json={
        "patient_id": pid, "service_id": sid, "dentist_id": did,
        "appointment_date": day, "start_time": "09:00", "idempotency_key": "reg-own",
    })
    assert r.status_code == 201, r.text
    assert r.json()["appointment"]["patient_id"] == pid


def test_patient_cannot_book_for_another_patient(client, db):
    ra = client.post("/api/auth/register", json={
        "name": "Patient A", "email": "aa@example.invalid",
        "phone": "+919876543260", "password": "StrongPassword123",
    })
    assert ra.status_code == 201, ra.text
    pid_a = ra.json()["user"]["patient_id"]
    rb = client.post("/api/auth/register", json={
        "name": "Patient B", "email": "bb@example.invalid",
        "phone": "+919876543261", "password": "StrongPassword123",
    })
    assert rb.status_code == 201, rb.text
    pid_b = rb.json()["user"]["patient_id"]
    tb = client.post("/api/auth/login", json={"email": "bb@example.invalid", "password": "StrongPassword123"})
    assert tb.status_code == 200, tb.text
    token_b = tb.json()["access_token"]
    sid = svc_id(db, "Dental consultation")
    # patient B tries to book on behalf of patient A
    r = client.post("/api/appointments", headers={"Authorization": f"Bearer {token_b}"}, json={
        "patient_id": pid_a, "service_id": sid, "dentist_id": None,
        "appointment_date": future_date(2), "start_time": "09:00", "idempotency_key": "reg-cross",
    })
    assert r.status_code == 403, r.text


def test_doctor_cannot_book(client, db):
    did, duid = None, None
    from tests._helpers import make_dentist_with_user
    did, duid = make_dentist_with_user(db, email="docb@example.invalid", password="StrongPassword123")
    token = client.post("/api/auth/login", json={"email": "docb@example.invalid", "password": "StrongPassword123"}).json()["access_token"]
    sid = svc_id(db, "Dental consultation")
    r = client.post("/api/appointments", headers={"Authorization": f"Bearer {token}"}, json={
        "patient_id": 1, "service_id": sid, "dentist_id": did,
        "appointment_date": future_date(2), "start_time": "09:00", "idempotency_key": "reg-doc",
    })
    assert r.status_code == 403  # doctors cannot book


def test_admin_can_book_for_any_patient(client, db):
    token = None
    from tests._helpers import make_admin
    make_admin(db, email="adb@example.invalid", password="AdminPass123")
    token = client.post("/api/auth/login", json={"email": "adb@example.invalid", "password": "AdminPass123"}).json()["access_token"]
    pid, _ = make_patient_with_user(db, name="Ap", email="ap@example.invalid", phone="+919876543245")
    sid = svc_id(db, "Dental consultation")
    r = client.post("/api/appointments", headers={"Authorization": f"Bearer {token}"}, json={
        "patient_id": pid, "service_id": sid, "dentist_id": None,
        "appointment_date": future_date(2), "start_time": "09:00", "idempotency_key": "reg-admin",
    })
    assert r.status_code == 201, r.text


def test_patient_cannot_access_another_appointment(client, db):
    ra = client.post("/api/auth/register", json={
        "name": "Patient A", "email": "apa@example.invalid",
        "phone": "+919876543262", "password": "StrongPassword123",
    })
    assert ra.status_code == 201, ra.text
    pid_a = ra.json()["user"]["patient_id"]
    ta = client.post("/api/auth/login", json={"email": "apa@example.invalid", "password": "StrongPassword123"})
    assert ta.status_code == 200, ta.text
    token_a = ta.json()["access_token"]
    rb = client.post("/api/auth/register", json={
        "name": "Patient B", "email": "apb@example.invalid",
        "phone": "+919876543263", "password": "StrongPassword123",
    })
    assert rb.status_code == 201, rb.text
    pid_b = rb.json()["user"]["patient_id"]
    tb = client.post("/api/auth/login", json={"email": "apb@example.invalid", "password": "StrongPassword123"})
    assert tb.status_code == 200, tb.text
    token_b = tb.json()["access_token"]
    sid = svc_id(db, "Dental consultation")
    # patient A books an appointment
    ra = client.post("/api/appointments", headers={"Authorization": f"Bearer {token_a}"}, json={
        "patient_id": pid_a, "service_id": sid, "dentist_id": None,
        "appointment_date": future_date(2), "start_time": "10:00", "idempotency_key": "ap-a",
    })
    assert ra.status_code == 201, ra.text
    aid = ra.json()["appointment"]["appointment_id"]
    # patient B tries to access patient A's appointment
    r = client.get(f"/api/appointments/{aid}", headers={"Authorization": f"Bearer {token_b}"})
    assert r.status_code == 403
    r = client.delete(f"/api/appointments/{aid}", headers={"Authorization": f"Bearer {token_b}"})
    assert r.status_code == 403


def test_patient_can_access_own_appointment(client, db):
    pid, uid = make_patient_with_user(db, email="ownunique@example.invalid", password="StrongPassword123")
    token = client.post("/api/auth/login", json={"email": "ownunique@example.invalid", "password": "StrongPassword123"}).json()["access_token"]
    sid = svc_id(db, "Dental consultation")
    r = client.post("/api/appointments", headers={"Authorization": f"Bearer {token}"}, json={
        "patient_id": pid, "service_id": sid, "dentist_id": None,
        "appointment_date": future_date(2), "start_time": "11:00", "idempotency_key": "ap-own",
    })
    assert r.status_code == 201
    aid = r.json()["appointment"]["appointment_id"]
    r = client.get(f"/api/appointments/{aid}", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200


def test_legacy_x_patient_token_still_works(client, db):
    # existing legacy flow (no Authorization header) still functions
    from tests._helpers import make_patient
    pid, tok = make_patient(db, name="Legacy", phone="+919876543249")
    sid = svc_id(db, "Dental consultation")
    r = client.post("/api/appointments", headers={"X-Patient-Token": tok}, json={
        "patient_id": pid, "service_id": sid, "dentist_id": None,
        "appointment_date": future_date(2), "start_time": "12:00", "idempotency_key": "leg-own",
    })
    assert r.status_code == 201, r.text
    r = client.get(f"/api/patients/{pid}", headers={"X-Patient-Token": tok})
    assert r.status_code == 200


def test_admin_can_access_any_patient_profile(client, db):
    token = None
    from tests._helpers import make_admin
    make_admin(db, email="adap@example.invalid", password="AdminPass123")
    token = client.post("/api/auth/login", json={"email": "adap@example.invalid", "password": "AdminPass123"}).json()["access_token"]
    pid, _ = make_patient_with_user(db, name="AdmView", email="admview@example.invalid", phone="+919876543250")
    r = client.get(f"/api/patients/{pid}", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200


def test_appointment_audit_actor_reflects_authenticated_user(client, db):
    from app.services.appointment_service import audit_history

    admin = make_admin(db, email="auditadmin@example.invalid", password="AdminPass123")
    admin_token = client.post("/api/auth/login", json={"email": "auditadmin@example.invalid", "password": "AdminPass123"}).json()["access_token"]
    pid, _ = make_patient_with_user(db, name="AudP", email="audp@example.invalid", phone="+919876543255")
    sid = svc_id(db, "Dental consultation")

    rb = client.post("/api/appointments", headers={"Authorization": f"Bearer {admin_token}"}, json={
        "patient_id": pid, "service_id": sid, "dentist_id": None,
        "appointment_date": future_date(2), "start_time": "09:00", "idempotency_key": "aud-adm-1",
    })
    assert rb.status_code == 201, rb.text
    aid = rb.json()["appointment"]["appointment_id"]

    rr = client.patch(f"/api/appointments/{aid}/reschedule", headers={"Authorization": f"Bearer {admin_token}"}, json={
        "appointment_date": future_date(3), "start_time": "10:00",
    })
    assert rr.status_code == 200, rr.text

    rc = client.delete(f"/api/appointments/{aid}", headers={"Authorization": f"Bearer {admin_token}"})
    assert rc.status_code == 200, rc.text

    hist = audit_history(db, aid)
    assert len(hist) == 3
    assert all(h["actor"] == f"admin:{admin.id}" for h in hist)
