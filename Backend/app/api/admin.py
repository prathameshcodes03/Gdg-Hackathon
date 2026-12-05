"""Admin-controlled clinic management.

POST  /api/admin/doctors                    - register a dentist (ADMIN only)
PATCH /api/admin/patients/{id}/date-of-birth - enroll a legacy patient's DOB (ADMIN only)
"""
from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import require_role
from app.core.security import RateLimiter, enforce_rate_limit
from app.models.user import User
from app.schemas.admin import (
    DentistRegisterRequest,
    DentistRegisterResponse,
    PatientDobEnrollRequest,
    PatientDobEnrollResponse,
)
from app.services.auth_service import register_dentist_by_admin
from app.services.patient_service import enroll_patient_date_of_birth

router = APIRouter(prefix="/api/admin", tags=["Admin Management"])

_limiter = RateLimiter()


@router.post(
    "/doctors",
    status_code=status.HTTP_201_CREATED,
    response_model=DentistRegisterResponse,
)
def register_dentist(
    data: DentistRegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin_user: User = Depends(require_role("ADMIN")),
):
    enforce_rate_limit(request, _limiter)
    user = register_dentist_by_admin(
        db,
        admin_user=admin_user,
        name=data.name,
        email=data.email,
        phone=data.phone,
        password=data.password,
        specialization=data.specialization,
    )
    return DentistRegisterResponse(
        message="Dentist account created successfully.",
        doctor_id=user.dentist_id,
        user_id=user.id,
        role=user.role,
    )


@router.patch(
    "/patients/{patient_id}/date-of-birth",
    response_model=PatientDobEnrollResponse,
)
def enroll_patient_dob(
    patient_id: int,
    data: PatientDobEnrollRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin_user: User = Depends(require_role("ADMIN")),
):
    """Enroll a DOB for an existing patient that has none on file.

    Anonymous ``POST /api/patients`` never fills a DOB on an existing record, so
    legacy (pre-0005) patients must be onboarded by authenticated clinic staff.
    The operation is fill-only: a differing existing DOB is a 409, not an
    overwrite.
    """
    enforce_rate_limit(request, _limiter)
    patient, enrolled = enroll_patient_date_of_birth(
        db,
        patient_id=patient_id,
        date_of_birth=data.date_of_birth,
        admin_user_id=admin_user.id,
    )
    return PatientDobEnrollResponse(patient_id=patient.id, enrolled=enrolled)
