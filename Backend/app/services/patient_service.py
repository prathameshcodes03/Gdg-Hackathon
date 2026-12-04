import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import (
    ForbiddenError,
    NotFoundError,
    UnauthorizedError,
    ValidationError,
)
from app.core.security import (
    generate_access_token,
    hash_token,
    normalize_contact_number,
    require_patient_access,
)
from app.models.patient import Patient
from app.models.user import User
from app.schemas.patient import PatientCreate


def _normalized_name(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip().lower())


def create_patient(db: Session, data: PatientCreate) -> tuple[Patient, str | None, bool]:
    try:
        contact = normalize_contact_number(data.contact_number)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    name_key = _normalized_name(data.full_name)

    # Avoid creating obvious duplicates: same normalized name + contact.
    existing = db.scalars(
        select(Patient).where(func.lower(Patient.full_name) == name_key)
    ).all()
    for p in existing:
        if p.contact_number == contact:
            return p, None, False

    raw_token = generate_access_token()
    patient = Patient(
        full_name=data.full_name.strip(),
        contact_number=contact,
        email=data.email,
        access_token_hash=hash_token(raw_token),
    )
    db.add(patient)
    db.commit()
    db.refresh(patient)
    return patient, raw_token, True


def get_patient(db: Session, patient_id: int) -> Patient:
    patient = db.get(Patient, patient_id)
    if patient is None:
        raise NotFoundError(f"Patient {patient_id} not found.")
    return patient


def verify_patient_access(db: Session, patient_id: int, provided_token: str | None) -> Patient:
    patient = get_patient(db, patient_id)
    require_patient_access(provided_token, patient.access_token_hash)
    return patient


def get_patient_accessible(
    db: Session,
    patient_id: int,
    current_user: User | None,
    patient_token: str | None,
) -> Patient:
    """Ownership check for patient profile. JWT takes precedence; legacy token fallback."""
    patient = get_patient(db, patient_id)
    if current_user is not None:
        if current_user.role == "PATIENT":
            linked_id = current_user.patient.id if current_user.patient else None
            if linked_id is None or linked_id != patient_id:
                raise ForbiddenError("Cannot access another patient's profile.")
        elif current_user.role == "DOCTOR":
            raise ForbiddenError("Doctors cannot access patient profiles.")
        # ADMIN: allowed.
        return patient
    require_patient_access(patient_token, patient.access_token_hash)
    return patient


def require_appointment_access(db: Session, patient_id: int, provided_token: str | None) -> Patient:
    if provided_token is None:
        raise UnauthorizedError("Valid patient access token required.")
    return verify_patient_access(db, patient_id, provided_token)
