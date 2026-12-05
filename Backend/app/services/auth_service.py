"""Shared authentication service.

Patient registration, shared login (PATIENT/DOCTOR/ADMIN) and admin-controlled
dentist registration. All multi-record operations are transactional:
patient + linked user are created and committed atomically. If any operation
fails, the whole transaction is rolled back — no partial state persists.
"""
import json

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.auth import (
    hash_password,
    validate_password_strength,
    verify_dummy_password,
    verify_password,
)
from app.core.exceptions import (
    AppError,
    ConflictError,
    DatabaseError,
    UnauthorizedError,
    ValidationError,
)
from app.core.security import (
    generate_access_token,
    hash_token,
    normalize_contact_number,
)
from app.models.audit_log import AuditLog
from app.models.dentist import Dentist
from app.models.patient import Patient
from app.models.user import User
from app.services.patient_service import normalized_name_key, normalized_phone_key
from app.utils.datetime_utils import now_utc

AUDIT_ACTION_DENTIST_REGISTERED = "DENTIST_REGISTERED_BY_ADMIN"


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _email_taken(db: Session, email: str) -> bool:
    return (
        db.scalars(select(User).where(func.lower(User.email) == email)).first()
        is not None
    )


def _dentist_unlinked_by_phone(db: Session, phone: str) -> Dentist | None:
    """Find an existing dentist profile with this phone and no linked user."""
    stmt = (
        select(Dentist)
        .outerjoin(User, User.dentist_id == Dentist.id)
        .where(Dentist.contact_information == phone, User.id.is_(None))
    )
    return db.scalars(stmt).first()


def register_patient(
    db: Session, *, name: str, email: str, phone: str, password: str
) -> User:
    """Create a patient profile + a linked PATIENT user in one transaction.

    Commits durably so the record survives session close (the real
    get_db() lifecycle). On any failure the transaction is rolled back —
    no partial patient or user record persists.
    """
    validate_password_strength(password)
    email = _normalize_email(email)
    try:
        contact = normalize_contact_number(phone)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    try:
        if _email_taken(db, email):
            raise ConflictError("Email already registered.")

        patient = Patient(
            full_name=name.strip(),
            contact_number=contact,
            email=email,
            # Populate the indexed identity keys so this record can be matched by
            # the agent gateway (and fails closed on its NULL DOB until onboarded).
            phone_normalized=normalized_phone_key(contact),
            name_normalized=normalized_name_key(name),
            # Legacy field unused by JWT patients; populated with a random value so
            # the NOT NULL column is satisfied. Raw token never stored.
            access_token_hash=hash_token(generate_access_token()),
        )
        db.add(patient)
        db.flush()

        user = User(
            email=email,
            password_hash=hash_password(password),
            role="PATIENT",
            is_active=True,
            patient_id=patient.id,
        )
        db.add(user)
        db.flush()

        # Read-back verification inside the transaction.
        db.refresh(user)
        if user.role != "PATIENT" or user.patient_id != patient.id:
            raise DatabaseError("Patient user verification failed.")

        # Commit durably: without this, get_db()'s session close rolls back
        # the flushed INSERT and the registration vanishes (HTTP 201 ghost).
        db.commit()
        return user
    except AppError:
        db.rollback()
        raise
    except IntegrityError as exc:
        # Concurrent registration with the same (case-insensitive) email hits
        # the unique index ux_users_email_lower on commit.
        db.rollback()
        raise ConflictError("Email already registered.") from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise DatabaseError("Failed to register patient.") from exc


def authenticate(db: Session, *, email: str, password: str) -> User:
    """Shared login for PATIENT, DOCTOR and ADMIN. Generic failure message."""
    email = _normalize_email(email)
    user = db.scalars(select(User).where(func.lower(User.email) == email)).first()

    # Run Argon2 verification even when the email is unknown so responses and
    # timing do not reveal whether the account exists.
    if user is None:
        verify_dummy_password(password)
        raise UnauthorizedError("Invalid email or password.")

    if not verify_password(password, user.password_hash):
        raise UnauthorizedError("Invalid email or password.")

    if not user.is_active:
        raise UnauthorizedError("Invalid email or password.")

    try:
        user.last_login_at = now_utc()
        db.flush()
        db.commit()
        db.refresh(user)
    except SQLAlchemyError as exc:
        db.rollback()
        raise DatabaseError("Failed to record login timestamp.") from exc
    return user





def register_dentist_by_admin(
    db: Session,
    *,
    admin_user: User,
    name: str,
    email: str,
    phone: str,
    password: str,
    specialization: str,
) -> User:
    """Admin creates a Dentist profile + linked DOCTOR user in one transaction.

    Commits durably so the record survives session close (the real
    get_db() lifecycle). On any failure the transaction is rolled back —
    no partial dentist or user record persists.
    """
    validate_password_strength(password)
    email = _normalize_email(email)
    try:
        contact = normalize_contact_number(phone)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    try:
        if _email_taken(db, email):
            raise ConflictError("Email already registered.")

        # Reuse an existing unlinked dentist profile with the same phone, else create.
        dentist = _dentist_unlinked_by_phone(db, contact)
        created_dentist = False
        if dentist is None:
            dentist = Dentist(
                full_name=name.strip(),
                specialization=specialization.strip(),
                contact_information=contact,
                active=True,
            )
            db.add(dentist)
            db.flush()
            created_dentist = True

        user = User(
            email=email,
            password_hash=hash_password(password),
            role="DOCTOR",
            is_active=True,
            dentist_id=dentist.id,
        )
        db.add(user)
        db.flush()

        # Read-back verification inside the transaction.
        db.refresh(user)
        if user.role != "DOCTOR" or user.dentist_id != dentist.id:
            raise DatabaseError("Doctor user verification failed.")

        db.add(
            AuditLog(
                appointment_id=None,
                patient_id=None,
                action=AUDIT_ACTION_DENTIST_REGISTERED,
                actor=f"user:{admin_user.id}",
                details=json.dumps(
                    {
                        "admin_user_id": admin_user.id,
                        "dentist_id": dentist.id,
                        "dentist_created": created_dentist,
                        "specialization": dentist.specialization,
                    },
                    default=str,
                ),
            )
        )
        db.flush()

        # Commit durably: without this, get_db()'s session close rolls back
        # the flushed INSERT and the registration vanishes (HTTP 201 ghost).
        db.commit()
        return user
    except AppError:
        db.rollback()
        raise
    except IntegrityError as exc:
        # Concurrent registration with the same (case-insensitive) email hits
        # the unique index ux_users_email_lower on commit.
        db.rollback()
        raise ConflictError("Email already registered.") from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise DatabaseError("Failed to register dentist.") from exc
