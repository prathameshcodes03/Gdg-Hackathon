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
    LoginRequest,
    PatientRegister,
    PatientRegisterResponse,
    RegisteredUserOut,
    TokenResponse,
    UserMe,
)
from app.services.auth_service import authenticate, register_patient

router = APIRouter(prefix="/api/auth", tags=["Authentication"])

_limiter = RateLimiter()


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
        db, name=data.name, email=data.email, phone=data.phone,
        password=data.password, date_of_birth=data.date_of_birth,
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
    )



