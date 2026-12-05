"""Shared authentication service.

Patient registration, shared login (PATIENT/DOCTOR/ADMIN) and admin-controlled
dentist registration. All multi-record operations are transactional:
patient + linked user are created and committed atomically. If any operation
fails, the whole transaction is rolled back — no partial state persists.
"""
import json
import hashlib
import hmac
import secrets
from datetime import date, timedelta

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
from app.models.email_verification import EmailVerification
from app.core.config import get_settings
from app.services.email_service import send_verification_email
from app.services.patient_service import normalized_name_key, normalized_phone_key
from app.utils.datetime_utils import now_utc

AUDIT_ACTION_DENTIST_REGISTERED = "DENTIST_REGISTERED_BY_ADMIN"
OTP_MAX_ATTEMPTS = 5


def _verification_hash(value: str) -> str:
    key = get_settings().jwt_secret_key.encode("utf-8")
    return hmac.new(key, value.encode("utf-8"), hashlib.sha256).hexdigest()


def request_registration_otp(db: Session, email: str) -> None:
    email = _normalize_email(email)
    now = now_utc()
    if _email_taken(db, email):
        raise ConflictError("Email already registered.")
    record = db.get(EmailVerification, email)
    if record and record.resend_after > now:
        from app.core.exceptions import RateLimitedError
        raise RateLimitedError("Please wait before requesting another code.", details={"retry_after_seconds": max(1, int((record.resend_after-now).total_seconds()))})
    code = f"{secrets.randbelow(1_000_000):06d}"
    try:
        if record is None:
            record = EmailVerification(email=email, otp_hash=_verification_hash(code), expires_at=now+timedelta(minutes=5), resend_after=now+timedelta(seconds=60), attempts=0)
            db.add(record)
        else:
            record.otp_hash = _verification_hash(code)
            record.expires_at = now + timedelta(minutes=5)
            record.resend_after = now + timedelta(seconds=60)
            record.attempts = 0
            record.verified_token_hash = None
            record.verified_expires_at = None
        db.flush()
        # Deliver before commit so failed delivery cannot strand a usable code.
        send_verification_email(email, code)
        db.commit()
    except Exception:
        db.rollback()
        raise


def verify_registration_otp(db: Session, email: str, code: str) -> str:
    email = _normalize_email(email)
    record = db.get(EmailVerification, email)
    now = now_utc()
    if not record or record.expires_at <= now:
        raise ValidationError("Verification code expired. Request a new code.")
    if record.attempts >= OTP_MAX_ATTEMPTS:
        raise ValidationError("Maximum attempts reached. Request a new code.")
    if not hmac.compare_digest(record.otp_hash, _verification_hash(code)):
        record.attempts += 1
        db.commit()
        raise ValidationError("Incorrect verification code.")
    token = secrets.token_urlsafe(32)
    record.otp_hash = ""  # OTP cannot be reused after successful verification.
    record.verified_token_hash = _verification_hash(token)
    record.verified_expires_at = now + timedelta(minutes=15)
    db.commit()
    return token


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
    db: Session, *, name: str, email: str, phone: str, password: str,
    date_of_birth: date | None = None,
    verification_token: str | None = None,
) -> User:
    """Create a patient profile + a linked PATIENT user in one transaction.

    Commits durably so the record survives session close (the real
    get_db() lifecycle). On any failure the transaction is rolled back —
    no partial patient or user record persists.
    """
    validate_password_strength(password)
    email = _normalize_email(email)
    verification = db.get(EmailVerification, email)
    now = now_utc()
    if verification_token and (not verification or not verification.verified_token_hash
            or not verification.verified_expires_at or verification.verified_expires_at <= now
            or not hmac.compare_digest(verification.verified_token_hash, _verification_hash(verification_token))):
        raise ValidationError("Verify this email address before registering.")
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
            date_of_birth=date_of_birth,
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
        if verification_token and verification:
            db.delete(verification)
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
