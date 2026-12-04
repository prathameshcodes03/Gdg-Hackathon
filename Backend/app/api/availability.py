from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.schemas.appointment import AvailabilityOut
from app.services.availability_service import generate_availability
from app.utils.datetime_utils import parse_iso_date

router = APIRouter(prefix="/api", tags=["Availability"])


@router.get("/availability", response_model=AvailabilityOut)
def availability(
    service_id: int = Query(..., description="Active service id"),
    date: str = Query(..., description="ISO appointment date YYYY-MM-DD"),
    dentist_id: int | None = Query(None, description="Optional dentist filter"),
    db: Session = Depends(get_db),
):
    day = parse_iso_date(date)
    return generate_availability(
        db, service_id=service_id, day=day, dentist_id=dentist_id
    )
