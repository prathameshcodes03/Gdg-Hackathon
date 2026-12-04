from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.schemas.service import ServiceOut
from app.services.service_service import get_active_service, list_active_services

router = APIRouter(prefix="/api", tags=["Services"])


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
    return [_service_public(s) for s in list_active_services(db)]


@router.get("/services/{service_id}", response_model=ServiceOut)
def get_service(service_id: int, db: Session = Depends(get_db)):
    return _service_public(get_active_service(db, service_id))
