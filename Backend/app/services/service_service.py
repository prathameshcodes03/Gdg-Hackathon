from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError
from app.models.service import Service


def list_active_services(db: Session) -> list[Service]:
    return list(
        db.scalars(select(Service).where(Service.active.is_(True)).order_by(Service.id)).all()
    )


def get_service(db: Session, service_id: int) -> Service:
    service = db.get(Service, service_id)
    if service is None:
        raise NotFoundError(f"Service {service_id} not found.")
    return service


def get_active_service(db: Session, service_id: int) -> Service:
    service = get_service(db, service_id)
    if not service.active:
        raise NotFoundError(f"Service {service_id} is inactive.")
    return service
