"""Admin-controlled dentist registration.

POST /api/admin/doctors  - only authenticated ADMIN users.
"""
from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import require_role
from app.core.security import RateLimiter, enforce_rate_limit
from app.models.user import User
from app.schemas.admin import DentistRegisterRequest, DentistRegisterResponse
from app.services.auth_service import register_dentist_by_admin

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
