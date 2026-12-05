from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.cache import cached, make_cache_key
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import enforce_public_rate_limit
from app.schemas.dentist import DentistOut, DentistScheduleOut
from app.services.dentist_service import get_active_dentist, get_schedule, list_active_dentists
from app.utils.datetime_utils import fmt_time

router = APIRouter(
    prefix="/api",
    tags=["Dentists"],
    dependencies=[Depends(enforce_public_rate_limit)],
)


def _dentist_public(d) -> dict:
    return {
        "id": d.id,
        "full_name": d.full_name,
        "specialization": d.specialization,
        "description": d.description,
        "contact_information": d.contact_information,
        "active": d.active,
    }


@router.get("/dentists", response_model=list[DentistOut])
def list_dentists(db: Session = Depends(get_db)):
    settings = get_settings()
    return cached(
        make_cache_key("business", resource="dentists"),
        settings.cache_ttl_business_seconds,
        lambda: [_dentist_public(d) for d in list_active_dentists(db)],
    )


@router.get("/dentists/{dentist_id}", response_model=DentistOut)
def get_dentist(dentist_id: int, db: Session = Depends(get_db)):
    settings = get_settings()
    return cached(
        make_cache_key("business", resource="dentist", dentist_id=dentist_id),
        settings.cache_ttl_business_seconds,
        lambda: _dentist_public(get_active_dentist(db, dentist_id)),
    )


@router.get("/dentists/{dentist_id}/schedule", response_model=list[DentistScheduleOut])
def dentist_schedule(dentist_id: int, db: Session = Depends(get_db)):
    settings = get_settings()

    def load():
        rows = get_schedule(db, dentist_id)
        return [
            {
                "id": r.id,
                "dentist_id": r.dentist_id,
                "working_day": r.working_day,
                "start_time": fmt_time(r.start_time),
                "end_time": fmt_time(r.end_time),
                "break_start": fmt_time(r.break_start) if r.break_start else None,
                "break_end": fmt_time(r.break_end) if r.break_end else None,
                "active": r.active,
            }
            for r in rows
        ]

    return cached(
        make_cache_key(
            "business", resource="dentist_schedule", dentist_id=dentist_id
        ),
        settings.cache_ttl_business_seconds,
        load,
    )
