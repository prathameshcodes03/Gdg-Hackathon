import json
import re
from datetime import date

from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.exceptions import (
    ConflictError,
    DatabaseError,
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
from app.models.audit_log import AuditLog
from app.models.patient import Patient
from app.models.user import User
from app.schemas.patient import PatientCreate

AUDIT_ACTION_PATIENT_DOB_ENROLLED = "PATIENT_DOB_ENROLLED_BY_ADMIN"


def normalized_name_key(name: str) -> str:
    """Lowercased, whitespace-collapsed name used by the indexed lookup."""
    return re.sub(r"\s+", " ", name.strip().lower())


def normalized_phone_key(contact: str) -> str:
    """Canonical national number used by the agent identity lookup.

    Strips non-digits and a leading 0, then the Indian country code (91) when the
    remaining value is longer than 10 digits. This makes +91 123456789 and a
    caller saying the 9-digit local number 123456789 compare equal, while a
    standard +91 9876543210 still normalizes to 9876543210.
    """
    digits = "".join(ch for ch in contact if ch.isdigit())
    digits = digits.lstrip("0") or "0"
    if len(digits) > 10 and digits.startswith("91"):
        digits = digits[2:]
    return digits[-10:] if len(digits) >= 10 else digits


def _identity_name_key(patient: Patient) -> str:
    """Normalized name exactly as the agent gateway matches it."""
    return patient.name_normalized or normalized_name_key(patient.full_name)


def _identity_phone_key(patient: Patient) -> str:
    """Normalized phone exactly as the agent gateway matches it.

    Rows migrated by 0005 have ``phone_normalized`` populated; the fallback
    keeps legacy/incomplete rows matchable with the same normalization.
    """
    return (
        patient.phone_normalized
        if patient.phone_normalized is not None
        else normalized_phone_key(patient.contact_number)
    )


def _find_existing_by_identity(
    db: Session, *, name_key: str, phone_key: str, contact: str
) -> Patient | None:
    """Return a record the voice gateway could match by normalized name + phone.

    The lookup mirrors ``/api/agent/identity/verify``: the indexed
    ``phone_normalized``/``name_normalized`` keys, with a fallback that applies
    the same normalization to legacy rows whose keys were never populated. It is
    intentionally independent of ``date_of_birth`` so a *new* DOB cannot be used
    to turn an existing identity into a verifiable one.
    """
    candidates = db.scalars(
        select(Patient)
        .where(
            or_(
                Patient.phone_normalized == phone_key,
                Patient.phone_normalized.is_(None),
                Patient.contact_number == contact,
            )
        )
        .order_by(Patient.id)
    ).all()
    for candidate in candidates:
        if (
            _identity_phone_key(candidate) == phone_key
            and _identity_name_key(candidate) == name_key
        ):
            return candidate
    return None


def create_patient(db: Session, data: PatientCreate) -> tuple[Patient, str | None, bool]:
    try:
        contact = normalize_contact_number(data.contact_number)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    name_key = normalized_name_key(data.full_name)
    phone_key = normalized_phone_key(contact)

    existing = _find_existing_by_identity(
        db, name_key=name_key, phone_key=phone_key, contact=contact
    )
    if existing is not None:
        # Backward-compatible registration: the legacy public endpoint still
        # returns the same record (created=false, no new token). Backfill only
        # the normalized lookup keys for rows created before 0005.
        #
        # SECURITY INVARIANT: an anonymous request must never assign or
        # overwrite date_of_birth on an existing record. Doing so would let
        # anyone claim an existing name + phone pair with a DOB of their choice
        # and then pass voice identity verification as that patient. Existing
        # NULL-DOB records therefore stay NULL (verification fails closed and
        # hands off); staff enroll a DOB through the authenticated admin path.
        changed = False
        if existing.phone_normalized is None:
            existing.phone_normalized = phone_key
            changed = True
        if existing.name_normalized is None:
            existing.name_normalized = name_key
            changed = True
        if changed:
            db.commit()
            db.refresh(existing)
        return existing, None, False

    raw_token = generate_access_token()
    patient = Patient(
        full_name=data.full_name.strip(),
        contact_number=contact,
        email=data.email,
        date_of_birth=data.date_of_birth,
        phone_normalized=phone_key,
        name_normalized=name_key,
        access_token_hash=hash_token(raw_token),
    )
    db.add(patient)
    db.commit()
    db.refresh(patient)
    return patient, raw_token, True


def enroll_patient_date_of_birth(
    db: Session, *, patient_id: int, date_of_birth: date, admin_user_id: int
) -> tuple[Patient, bool]:
    """Staff enrollment of a legacy patient's DOB (ADMIN-only caller).

    This is the only supported way to give an existing record a DOB after the
    anonymous ``POST /api/patients`` hole was closed. It is deliberately
    fill-only: an existing value is never silently replaced, so a mistyped or
    malicious request cannot change a verified identity. The audit row records
    that enrollment happened without storing the DOB itself.

    The check and the write happen in one transaction while holding a row lock
    (``SELECT ... FOR UPDATE``). Without the lock two staff requests could both
    read NULL and then overwrite each other, defeating fill-only and writing two
    audit rows. The lock makes the first request commit the value; any waiter
    re-reads the committed row and sees a no-op (same value) or a 409 (different
    value), so exactly one enrollment and one audit row are written.
    """
    try:
        # populate_existing refreshes any identity-mapped instance with the row
        # version read under the lock, so the decision below uses committed
        # state rather than a stale attribute cache.
        patient = db.scalars(
            select(Patient)
            .where(Patient.id == patient_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one_or_none()
        if patient is None:
            raise NotFoundError(f"Patient {patient_id} not found.")

        current_dob = patient.date_of_birth
        if current_dob is not None:
            if current_dob == date_of_birth:
                # Released when the request/session transaction ends.
                return patient, False
            raise ConflictError("Date of birth is already enrolled for this patient.")

        patient.date_of_birth = date_of_birth
        # Guarantee the record is matchable by the same normalized keys the
        # gateway uses; no DOB is derived from these values.
        if patient.phone_normalized is None:
            patient.phone_normalized = normalized_phone_key(patient.contact_number)
        if patient.name_normalized is None:
            patient.name_normalized = normalized_name_key(patient.full_name)
        db.add(
            AuditLog(
                appointment_id=None,
                patient_id=patient.id,
                action=AUDIT_ACTION_PATIENT_DOB_ENROLLED,
                actor=f"user:{admin_user_id}",
                # No DOB/PII in audit details.
                details=json.dumps({"enrolled": True}),
            )
        )
        db.commit()
        db.refresh(patient)
        return patient, True
    except SQLAlchemyError as exc:
        db.rollback()
        raise DatabaseError("Failed to enroll patient date of birth.") from exc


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
