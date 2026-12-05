from datetime import date, timedelta

from sqlalchemy import select

from app.models.dentist import Dentist
from app.models.service import Service
from app.schemas.patient import PatientCreate
from app.services.patient_service import create_patient


def future_date(days: int = 2) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


def svc_id(db, name: str) -> int:
    return db.scalars(select(Service).where(Service.name == name)).one().id


def dentist_id(db, name: str) -> int:
    return db.scalars(select(Dentist).where(Dentist.full_name == name)).one().id


def make_patient(db, name="Test Patient", phone="+919876543210"):
    p, tok, _ = create_patient(db, PatientCreate(full_name=name, contact_number=phone, email=None))
    return p.id, tok


def make_user(
    db,
    *,
    role="PATIENT",
    email="user@example.invalid",
    password="StrongPass123",
    patient_id=None,
    dentist_id=None,
    is_active=True,
):
    from app.core.auth import hash_password
    from app.models.user import User

    u = User(
        email=email.lower(),
        password_hash=hash_password(password),
        role=role,
        is_active=is_active,
        patient_id=patient_id,
        dentist_id=dentist_id,
    )
    db.add(u)
    db.commit()
    return u


def make_patient_with_user(db, name="TP", phone="+919876543210", email="tp@example.invalid", password="StrongPass123", commit=True):
    from app.models.patient import Patient
    from app.core.auth import hash_password
    from app.models.user import User

    p = Patient(full_name=name, contact_number=phone, email=email,
                access_token_hash="0" * 64)  # legacy field unused by JWT patients
    db.add(p)
    db.flush()
    u = User(email=email.lower(), password_hash=hash_password(password), role="PATIENT",
             is_active=True, patient_id=p.id)
    db.add(u)
    if commit:
        db.commit()
    return p.id, u.id


def make_dentist_with_user(db, name="Dr. X", spec="General Dentistry", phone="+919876543211", email="dx@example.invalid", password="StrongPass123"):
    from app.models.dentist import Dentist
    from app.core.auth import hash_password
    from app.models.user import User

    d = Dentist(full_name=name, specialization=spec, contact_information=phone, active=True)
    db.add(d)
    db.flush()
    u = User(email=email.lower(), password_hash=hash_password(password), role="DOCTOR",
             is_active=True, dentist_id=d.id)
    db.add(u)
    db.commit()
    return d.id, u.id


def make_admin(db, email="admin@example.invalid", password="AdminPass123"):
    return make_user(db, role="ADMIN", email=email, password=password)
_TEST_OTPS = {}


def set_test_otp(email, code):
    _TEST_OTPS[email.lower()] = code


def register_verified(client, payload):
    email = payload["email"].strip().lower()
    sent = client.post("/api/auth/register/request-otp", json={"email": email})
    if sent.status_code != 200:
        return sent
    code = _TEST_OTPS[email]
    verified = client.post("/api/auth/register/verify-otp", json={"email": email, "code": code})
    if verified.status_code != 200:
        return verified
    return client.post("/api/auth/register", json={**payload, "verification_token": verified.json()["verification_token"]})
