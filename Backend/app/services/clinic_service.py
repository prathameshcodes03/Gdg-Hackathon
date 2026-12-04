from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError
from app.models.clinic import Clinic


def get_active_clinic(db: Session) -> Clinic:
    clinic = db.scalars(
        select(Clinic).where(Clinic.active.is_(True)).order_by(Clinic.id)
    ).first()
    if clinic is None:
        raise NotFoundError("No active clinic configured.")
    return clinic
