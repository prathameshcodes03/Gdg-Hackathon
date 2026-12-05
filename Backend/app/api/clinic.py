from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.cache import cached, make_cache_key
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import enforce_public_rate_limit
from app.schemas.clinic import ClinicOut
from app.services.clinic_service import get_active_clinic
from app.utils.datetime_utils import fmt_time

router = APIRouter(
    prefix="/api",
    tags=["Clinic"],
    dependencies=[Depends(enforce_public_rate_limit)],
)


def _clinic_payload(clinic) -> dict:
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


@router.get("/clinic", response_model=ClinicOut)
def get_clinic(db: Session = Depends(get_db)):
    settings = get_settings()
    return cached(
        make_cache_key("business", resource="clinic"),
        settings.cache_ttl_business_seconds,
        lambda: _clinic_payload(get_active_clinic(db)),
    )
