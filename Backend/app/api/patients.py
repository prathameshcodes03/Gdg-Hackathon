from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import get_current_user_optional
from app.core.security import ACCESS_TOKEN_HEADER, enforce_rate_limit, enforce_staff_rate_limit
from app.models.user import User
from app.schemas.patient import PatientCreate, PatientCreated, PatientOut
from app.services.patient_service import create_patient, get_patient_accessible

router = APIRouter(prefix="/api", tags=["Patients"])


@router.post("/patients", response_model=PatientCreated, status_code=201)
def register_patient(
    data: PatientCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    enforce_rate_limit(request)
    patient, raw_token, created = create_patient(db, data)
    return PatientCreated(
        id=patient.id,
        full_name=patient.full_name,
        contact_number=patient.contact_number,
        email=patient.email,
        created_at=patient.created_at,
        updated_at=patient.updated_at,
        created=created,
        patient_access_token=raw_token,
    )


@router.get(
    "/patients/{patient_id}",
    response_model=PatientOut,
    dependencies=[Depends(enforce_staff_rate_limit)],
)
def read_patient(
    patient_id: int,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user_optional),
    x_patient_token: str | None = Header(default=None, alias=ACCESS_TOKEN_HEADER),
):
    patient = get_patient_accessible(db, patient_id, current_user, x_patient_token)
    return PatientOut(
        id=patient.id,
        full_name=patient.full_name,
        contact_number=patient.contact_number,
        email=patient.email,
        created_at=patient.created_at,
        updated_at=patient.updated_at,
    )
