from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.cache import cached, make_cache_key
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import enforce_public_rate_limit
from app.schemas.service import ServiceOut
from app.services.service_service import get_active_service, list_active_services

router = APIRouter(
    prefix="/api",
    tags=["Services"],
    dependencies=[Depends(enforce_public_rate_limit)],
)


def _service_public(s) -> dict:
    return {
        "id": s.id,
        "name": s.name,
        "description": s.description,
        "duration_minutes": s.duration_minutes,
        "price": float(s.price) if s.price is not None else None,
        "required_specialization": s.required_specialization,
        "active": s.active,
    }


@router.get("/services", response_model=list[ServiceOut])
def list_services(db: Session = Depends(get_db)):
    settings = get_settings()
    return cached(
        make_cache_key("business", resource="services"),
        settings.cache_ttl_business_seconds,
        lambda: [_service_public(s) for s in list_active_services(db)],
    )


@router.get("/services/{service_id}", response_model=ServiceOut)
def get_service(service_id: int, db: Session = Depends(get_db)):
    settings = get_settings()
    return cached(
        make_cache_key("business", resource="service", service_id=service_id),
        settings.cache_ttl_business_seconds,
        lambda: _service_public(get_active_service(db, service_id)),
    )
