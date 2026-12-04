"""Admin-controlled dentist registration tests."""
from sqlalchemy import select

from app.core.auth import verify_password
from app.models.audit_log import AuditLog
from app.models.dentist import Dentist
from app.models.user import User
from tests._helpers import make_admin, make_dentist_with_user


def _admin_token(client, db, email="admin@example.invalid", password="AdminPass123"):
    make_admin(db, email=email, password=password)
    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200
    return r.json()["access_token"]


def test_admin_register_dentist_success(client, db):
    token = _admin_token(client, db)
    r = client.post("/api/admin/doctors", headers={"Authorization": f"Bearer {token}"}, json={
        "name": "Dr. Rahul Sharma",
        "email": "rahul@dentalclinic.com",
        "phone": "+919876543210",
        "password": "StrongPassword123",
        "specialization": "Orthodontist",
    })
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["message"] == "Dentist account created successfully."
    assert b["role"] == "DOCTOR"
    assert b["doctor_id"] is not None
    assert b["user_id"] is not None
    assert "password_hash" not in b
    # linked
    user = db.get(User, b["user_id"])
    dentist = db.get(Dentist, b["doctor_id"])
    assert user.dentist_id == dentist.id
    assert dentist.full_name == "Dr. Rahul Sharma"
    assert verify_password("StrongPassword123", user.password_hash)
    # audit log
    audit = db.scalars(select(AuditLog).where(AuditLog.action == "DENTIST_REGISTERED_BY_ADMIN")).first()
    assert audit is not None
    assert "password" not in (audit.details or "")


def test_admin_register_dentist_no_token(client):
    r = client.post("/api/admin/doctors", json={
        "name": "Dr. X", "email": "x@example.invalid", "phone": "+919876543210",
        "password": "StrongPassword123", "specialization": "General Dentistry",
    })
    assert r.status_code == 401


def test_admin_register_dentist_patient_forbidden(client, db):
    token = _admin_token(client, db)  # ensure admin exists
    # make a patient and log in as patient
    from tests._helpers import make_patient_with_user
    pid, uid = make_patient_with_user(db, email="pt@example.invalid", password="StrongPassword123")
    pr = client.post("/api/auth/login", json={"email": "pt@example.invalid", "password": "StrongPassword123"})
    pt_token = pr.json()["access_token"]
    r = client.post("/api/admin/doctors", headers={"Authorization": f"Bearer {pt_token}"}, json={
        "name": "Dr. X", "email": "x@example.invalid", "phone": "+919876543210",
        "password": "StrongPassword123", "specialization": "General Dentistry",
    })
    assert r.status_code == 403


def test_admin_register_dentist_doctor_forbidden(client, db):
    token = _admin_token(client, db)
    did, duid = make_dentist_with_user(db, email="drex@example.invalid", password="StrongPassword123")
    dr = client.post("/api/auth/login", json={"email": "drex@example.invalid", "password": "StrongPassword123"})
    doc_token = dr.json()["access_token"]
    r = client.post("/api/admin/doctors", headers={"Authorization": f"Bearer {doc_token}"}, json={
        "name": "Dr. Y", "email": "y@example.invalid", "phone": "+919876543211",
        "password": "StrongPassword123", "specialization": "General Dentistry",
    })
    assert r.status_code == 403


def test_admin_register_dentist_duplicate_email(client, db):
    token = _admin_token(client, db)
    # register doctor with email first
    r1 = client.post("/api/admin/doctors", headers={"Authorization": f"Bearer {token}"}, json={
        "name": "Dr. Dup", "email": "dupdoc@example.invalid", "phone": "+919876543220",
        "password": "StrongPassword123", "specialization": "General Dentistry",
    })
    assert r1.status_code == 201, r1.text
    # same email, different case -> duplicate
    r2 = client.post("/api/admin/doctors", headers={"Authorization": f"Bearer {token}"}, json={
        "name": "Dr. Dup2", "email": "DUPDOC@EXAMPLE.INVALID", "phone": "+919876543221",
        "password": "StrongPassword123", "specialization": "General Dentistry",
    })
    assert r2.status_code == 409


def test_admin_register_links_existing_unlinked_dentist(client, db):
    token = _admin_token(client, db)
    # create a dentist profile with no linked user
    from app.models.dentist import Dentist
    d = Dentist(full_name="Orphan Dentist", specialization="Oral Surgery",
                contact_information="+919876543230", active=True)
    db.add(d)
    db.flush()
    dentist_id = d.id
    db.commit()
    r = client.post("/api/admin/doctors", headers={"Authorization": f"Bearer {token}"}, json={
        "name": "Orphan Dentist",
        "email": "orphan@example.invalid",
        "phone": "+919876543230",
        "password": "StrongPassword123",
        "specialization": "Oral Surgery",
    })
    assert r.status_code == 201, r.text
    assert r.json()["doctor_id"] == dentist_id
    user = db.get(User, r.json()["user_id"])
    assert user.dentist_id == dentist_id


def test_admin_register_weak_password(client, db):
    token = _admin_token(client, db)
    r = client.post("/api/admin/doctors", headers={"Authorization": f"Bearer {token}"}, json={
        "name": "Dr. W", "email": "w@example.invalid", "phone": "+919876543231",
        "password": "weak", "specialization": "General Dentistry",
    })
    assert r.status_code == 400


def test_admin_register_invalid_email(client, db):
    token = _admin_token(client, db)
    r = client.post("/api/admin/doctors", headers={"Authorization": f"Bearer {token}"}, json={
        "name": "Dr. I", "email": "bad-email", "phone": "+919876543232",
        "password": "StrongPassword123", "specialization": "General Dentistry",
    })
    assert r.status_code == 422


def test_admin_register_invalid_phone_returns_400(client, db):
    token = _admin_token(client, db)
    r = client.post("/api/admin/doctors", headers={"Authorization": f"Bearer {token}"}, json={
        "name": "Dr. BadPhone", "email": "badphone-doc@example.invalid", "phone": "abc",
        "password": "StrongPassword123", "specialization": "General Dentistry",
    })
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
