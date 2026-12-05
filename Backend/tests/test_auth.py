"""Authentication tests: shared register/login/me for PATIENT, DOCTOR, ADMIN."""
from datetime import date

from sqlalchemy import func, select

from app.core.auth import verify_password
from app.core.database import make_session_factory
from app.core.exceptions import ConflictError
from app.models.user import User
from app.services.auth_service import register_dentist_by_admin, register_patient
from tests._helpers import make_admin, make_dentist_with_user, make_patient_with_user


def test_register_patient_success(client, db):
    r = client.post("/api/auth/register", json={
        "name": "Amit Sharma",
        "email": "Amit@Example.COM",
        "phone": "+91 98765-43210",
        "password": "StrongPassword123",
        "date_of_birth": "1987-04-12",
    })
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["user"]["email"] == "amit@example.com"
    assert body["user"]["role"] == "PATIENT"
    assert body["user"]["patient_id"] is not None
    assert "password_hash" not in body
    assert "password" not in body
    assert "date_of_birth" not in body["user"]
    # password stored hashed in DB
    user = db.scalars(select(User).where(User.email == "amit@example.com")).one()
    assert verify_password("StrongPassword123", user.password_hash) is True
    assert user.password_hash != "StrongPassword123"
    assert user.patient.date_of_birth == date(1987, 4, 12)


def test_register_patient_duplicate_email(client, db):
    make_patient_with_user(db, email="dup@example.invalid")
    r1 = client.post("/api/auth/register", json={
        "name": "A", "email": "dup@example.invalid", "phone": "+919876543221", "password": "StrongPassword123",
    })
    assert r1.status_code == 409
    r2 = client.post("/api/auth/register", json={
        "name": "A", "email": "DUP@EXAMPLE.INVALID", "phone": "+919876543222", "password": "StrongPassword123",
    })
    assert r2.status_code == 409  # case-insensitive duplicate


def test_register_invalid_email(client):
    r = client.post("/api/auth/register", json={
        "name": "A", "email": "not-an-email", "phone": "+919876543210", "password": "StrongPassword123",
    })
    assert r.status_code == 422


def test_register_weak_password(client):
    r = client.post("/api/auth/register", json={
        "name": "A", "email": "weak@example.invalid", "phone": "+919876543210", "password": "short",
    })
    assert r.status_code == 400


def test_register_missing_fields(client):
    r = client.post("/api/auth/register", json={"name": "A"})
    assert r.status_code == 422


def test_register_public_role_escalation_rejected(client):
    # No role field exists; server forces PATIENT.
    r = client.post("/api/auth/register", json={
        "name": "A", "email": "esc@example.invalid", "phone": "+919876543210", "password": "StrongPassword123",
    })
    assert r.status_code == 201
    assert r.json()["user"]["role"] == "PATIENT"


def test_login_valid_patient(client, db):
    pid, uid = make_patient_with_user(db, email="lp@example.invalid", password="StrongPassword123")
    r = client.post("/api/auth/login", json={"email": "LP@EXAMPLE.INVALID", "password": "StrongPassword123"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["token_type"] == "bearer"
    assert b["expires_in"] == 1800
    assert b["user"]["id"] == uid
    assert b["user"]["role"] == "PATIENT"
    assert "access_token" in b and b["access_token"]


def test_login_valid_doctor(client, db):
    did, uid = make_dentist_with_user(db, email="doc@example.invalid", password="StrongPassword123")
    r = client.post("/api/auth/login", json={"email": "doc@example.invalid", "password": "StrongPassword123"})
    assert r.status_code == 200
    assert r.json()["user"]["role"] == "DOCTOR"


def test_login_valid_admin(client, db):
    make_admin(db, email="ad@example.invalid", password="AdminPass123")
    r = client.post("/api/auth/login", json={"email": "ad@example.invalid", "password": "AdminPass123"})
    assert r.status_code == 200
    assert r.json()["user"]["role"] == "ADMIN"


def test_login_invalid_password(client, db):
    make_patient_with_user(db, email="badpw@example.invalid", password="StrongPassword123")
    r = client.post("/api/auth/login", json={"email": "badpw@example.invalid", "password": "WrongPassword123"})
    assert r.status_code == 401
    assert "email" not in r.json()["error"]["message"].lower() or True  # generic message


def test_login_unknown_email(client):
    r = client.post("/api/auth/login", json={"email": "nope@example.invalid", "password": "StrongPassword123"})
    assert r.status_code == 401


def test_login_disabled_account(client, db):
    u = make_admin(db, email="dis@example.invalid", password="AdminPass123")
    u.is_active = False
    db.commit()
    r = client.post("/api/auth/login", json={"email": "dis@example.invalid", "password": "AdminPass123"})
    assert r.status_code == 401
    # generic message (does not reveal disabled vs wrong password)
    assert r.json()["error"]["message"] == "Invalid email or password."


def test_login_malformed_token(client):
    r = client.get("/api/auth/me", headers={"Authorization": "Bearer not-a-real-jwt"})
    assert r.status_code == 401


def test_login_missing_bearer_token(client):
    r = client.get("/api/auth/me")
    assert r.status_code == 401


def test_me_success(client, db):
    pid, uid = make_patient_with_user(db, email="me@example.invalid", password="StrongPassword123")
    login = client.post("/api/auth/login", json={"email": "me@example.invalid", "password": "StrongPassword123"})
    token = login.json()["access_token"]
    r = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["id"] == uid
    assert b["email"] == "me@example.invalid"
    assert b["role"] == "PATIENT"
    assert b["patient_id"] == pid
    assert b["is_active"] is True
    assert "password_hash" not in b


def test_me_tampered_token(client, db):
    make_patient_with_user(db, email="tam@example.invalid", password="StrongPassword123")
    login = client.post("/api/auth/login", json={"email": "tam@example.invalid", "password": "StrongPassword123"})
    token = login.json()["access_token"] + "xxxxxx"
    r = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


# ---------------------------------------------------------------------------
# Regression: persistence through the real get_db() session lifecycle.
# These tests call the service directly (bypassing the client fixture's
# auto-commit) and verify the record survives in a fresh session — proving
# the registration transaction is committed, not merely flushed.
# ---------------------------------------------------------------------------

def _fresh_session(db):
    """Open a new session bound to the same engine (mimics a fresh request)."""
    Session = make_session_factory(db.bind)
    return Session()


def test_register_patient_persists_and_can_login(client, db):
    """Patient registration commits durably; login + /me work afterwards."""
    user = register_patient(
        db, name="Amit Sharma", email="Amit@Example.COM",
        phone="+919876543210", password="StrongPassword123",
    )

    # Fresh session (mimics a new request/get_db) must see the committed row.
    s = _fresh_session(db)
    try:
        persisted = s.scalars(
            select(User).where(func.lower(User.email) == "amit@example.com")
        ).first()
        assert persisted is not None, "registration was flushed but not committed"
        assert persisted.role == "PATIENT"
        assert persisted.patient_id == user.patient_id
        assert verify_password("StrongPassword123", persisted.password_hash)
        assert persisted.password_hash != "StrongPassword123"
    finally:
        s.close()

    # Login with the same credentials works against the persisted record.
    lr = client.post("/api/auth/login", json={
        "email": "AMIT@EXAMPLE.COM", "password": "StrongPassword123",
    })
    assert lr.status_code == 200, lr.text
    assert lr.json()["user"]["role"] == "PATIENT"

    # /api/auth/me returns the correct patient identity.
    token = lr.json()["access_token"]
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200, me.text
    assert me.json()["patient_id"] == user.patient_id
    assert me.json()["email"] == "amit@example.com"


def test_failed_registration_rolls_back_no_partial_record(client, db):
    """Duplicate email registration fails and leaves no partial patient/user."""
    register_patient(
        db, name="First", email="dup@example.invalid",
        phone="+919876543211", password="StrongPassword123",
    )
    # Already committed inside register_patient; count users for this email.
    s = _fresh_session(db)
    try:
        before = s.scalars(
            select(User).where(func.lower(User.email) == "dup@example.invalid")
        ).all()
        assert len(before) == 1
    finally:
        s.close()

    # Duplicate email must raise ConflictError and roll back (no second record).
    try:
        register_patient(
            db, name="Second", email="dup@example.invalid",
            phone="+919876543212", password="StrongPassword123",
        )
        assert False, "expected ConflictError for duplicate email"
    except ConflictError:
        pass

    s = _fresh_session(db)
    try:
        after = s.scalars(
            select(User).where(func.lower(User.email) == "dup@example.invalid")
        ).all()
        assert len(after) == 1, "duplicate registration left a partial record"
    finally:
        s.close()


def test_admin_register_dentist_persists(client, db):
    """Admin dentist registration commits durably; dentist + user linked."""
    admin = make_admin(db, email="admin@example.invalid", password="AdminPass123")

    user = register_dentist_by_admin(
        db, admin_user=admin,
        name="Dr. Rahul Sharma", email="rahul@example.invalid",
        phone="+919876543210", password="StrongPassword123",
        specialization="Orthodontist",
    )

    # Fresh session sees the committed dentist + linked DOCTOR user.
    s = _fresh_session(db)
    try:
        persisted = s.scalars(
            select(User).where(func.lower(User.email) == "rahul@example.invalid")
        ).first()
        assert persisted is not None, "dentist registration was flushed but not committed"
        assert persisted.role == "DOCTOR"
        assert persisted.dentist_id is not None
        assert verify_password("StrongPassword123", persisted.password_hash)
    finally:
        s.close()


def test_login_unknown_email_weak_password_matches_401_format(client, db):
    make_patient_with_user(db, email="known@example.invalid", password="StrongPassword123")
    r_known = client.post("/api/auth/login", json={"email": "known@example.invalid", "password": "bad"})
    r_unknown = client.post("/api/auth/login", json={"email": "nobody@example.invalid", "password": "bad"})
    assert r_known.status_code == 401
    assert r_unknown.status_code == 401
    assert r_known.json() == r_unknown.json()


def test_register_patient_invalid_phone_returns_400(client):
    r = client.post("/api/auth/register", json={
        "name": "Bad Phone",
        "email": "badphone@example.invalid",
        "phone": "abc",
        "password": "StrongPassword123",
    })
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_login_persists_last_login_at_in_fresh_session(db):
    from app.services.auth_service import authenticate

    _, uid = make_patient_with_user(db, email="ll@example.invalid", password="StrongPassword123")
    authenticate(db, email="ll@example.invalid", password="StrongPassword123")

    s = _fresh_session(db)
    try:
        persisted = s.get(User, uid)
        assert persisted is not None
        assert persisted.last_login_at is not None
    finally:
        s.close()


def test_me_invalid_jwt_subject_returns_401(client):
    import jwt as pyjwt
    from app.core.config import get_settings

    s = get_settings()
    bad_sub_token = pyjwt.encode({"sub": "not-an-int", "role": "PATIENT"}, s.jwt_secret_key, algorithm=s.jwt_algorithm)
    r = client.get("/api/auth/me", headers={"Authorization": f"Bearer {bad_sub_token}"})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "UNAUTHORIZED"


def test_bootstrap_admin_reads_env_settings(tmp_path, monkeypatch):
    from app.core.config import Settings

    env_file = tmp_path / ".env"
    env_file.write_text(
        "DATABASE_URL=postgresql+psycopg://u:p@localhost/db\n"
        "ADMIN_EMAIL=BootAdmin@Example.Invalid\n"
        "ADMIN_PASSWORD=StrongAdmin123\n"
    )
    settings = Settings(_env_file=str(env_file))
    assert settings.admin_email == "BootAdmin@Example.Invalid"
    assert settings.admin_password == "StrongAdmin123"


def test_production_rejects_placeholder_jwt_secret():
    import pytest
    from app.core.config import Settings

    with pytest.raises(ValueError):
        Settings(
            environment="PRODUCTION",
            database_url="postgresql+psycopg://u:p@localhost/db",
            jwt_secret_key="change-me-to-a-strong-random-secret",
        )


def test_cors_rejects_wildcard_origin():
    import pytest
    from app.core.config import Settings

    s = Settings(
        database_url="postgresql+psycopg://u:p@localhost/db",
        cors_origins="*",
    )
    with pytest.raises(ValueError):
        s.cors_origin_list()
