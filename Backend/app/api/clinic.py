from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.schemas.clinic import ClinicOut
from app.services.clinic_service import get_active_clinic
from app.utils.datetime_utils import fmt_time

router = APIRouter(prefix="/api", tags=["Clinic"])


@router.get("/clinic", response_model=ClinicOut)
def get_clinic(db: Session = Depends(get_db)):
    clinic = get_active_clinic(db)
    return {
        "id": clinic.id,
        "name": clinic.name,
        "address": clinic.address,
        "contact_number": clinic.contact_number,
        "email": clinic.email,
        "timezone": clinic.timezone,
        "opening_hours": fmt_time(clinic.opening_hours),
        "closing_hours": fmt_time(clinic.closing_hours),
        "working_days": sorted(clinic.working_day_set()),
        "active": clinic.active,
    }
