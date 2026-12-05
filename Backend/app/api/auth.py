"""Authentication APIs (shared for PATIENT, DOCTOR and ADMIN).

POST /api/auth/register  - patient registration (role forced to PATIENT)
POST /api/auth/login     - shared login
GET  /api/auth/me        - current authenticated user
"""
from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.core.auth import create_access_token
from app.core.config import get_settings
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.security import RateLimiter, enforce_rate_limit
from app.models.user import User
from app.schemas.auth import (
    EmailOnlyRequest,
    LoginRequest,
    PatientRegister,
    PatientRegisterResponse,
    RegisteredUserOut,
    TokenResponse,
    UserMe,
    VerifyEmailRequest,
)
from app.services.auth_service import authenticate, register_patient, request_registration_otp, verify_registration_otp

router = APIRouter(prefix="/api/auth", tags=["Authentication"])

_limiter = RateLimiter()
_otp_limiter = RateLimiter()


@router.post("/register/request-otp")
def request_registration_code(data: EmailOnlyRequest, request: Request, db: Session = Depends(get_db)):
    enforce_rate_limit(request, _otp_limiter)
    if get_settings().rate_limit_enabled:
        key = f"{request.client.host if request.client else 'unknown'}:{data.email}"
        if not _otp_limiter.allow(key, limit=3):
            from app.core.exceptions import RateLimitedError
            raise RateLimitedError("Too many code requests. Please try again later.")
    request_registration_otp(db, data.email)
    return {"message": "Verification code sent if the address can be registered.", "resend_after_seconds": 60}


@router.post("/register/verify-otp")
def verify_registration_code(data: VerifyEmailRequest, request: Request, db: Session = Depends(get_db)):
    enforce_rate_limit(request, _otp_limiter)
    token = verify_registration_otp(db, data.email, data.code)
    return {"message": "Email verified.", "verification_token": token}


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    response_model=PatientRegisterResponse,
)
def register_patient_endpoint(
    data: PatientRegister,
    request: Request,
    db: Session = Depends(get_db),
):
    enforce_rate_limit(request, _limiter)
    user = register_patient(
        db, name=data.name, email=data.email, phone=data.phone, password=data.password,
        date_of_birth=data.date_of_birth,
        verification_token=data.verification_token,
    )
    return PatientRegisterResponse(
        message="Patient registered successfully.",
        user=RegisteredUserOut(
            id=user.id,
            email=user.email,
            role=user.role,
            patient_id=user.patient_id,
            is_active=user.is_active,
        ),
    )


@router.post("/login", response_model=TokenResponse)
def login(
    data: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    enforce_rate_limit(request, _limiter)
    user = authenticate(db, email=data.email, password=data.password)
    settings = get_settings()
    token = create_access_token(user.id, user.role)
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=settings.jwt_access_token_expire_minutes * 60,
        user={"id": user.id, "email": user.email, "role": user.role},
    )


@router.get("/me", response_model=UserMe)
def me(user: User = Depends(get_current_user)):
    return UserMe(
        id=user.id,
        email=user.email,
        role=user.role,
        patient_id=user.patient_id,
        dentist_id=user.dentist_id,
        is_active=user.is_active,
        full_name=(user.patient.full_name if user.patient else user.dentist.full_name if user.dentist else None),
        avatar_url=user.avatar_url,
        created_at=user.created_at,
    )



