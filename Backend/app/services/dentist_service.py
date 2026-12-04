from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError
from app.models.dentist import Dentist, DentistSchedule


def list_active_dentists(db: Session) -> list[Dentist]:
    return list(
        db.scalars(select(Dentist).where(Dentist.active.is_(True)).order_by(Dentist.id)).all()
    )


def get_dentist(db: Session, dentist_id: int) -> Dentist:
    dentist = db.get(Dentist, dentist_id)
    if dentist is None:
        raise NotFoundError(f"Dentist {dentist_id} not found.")
    return dentist


def get_active_dentist(db: Session, dentist_id: int) -> Dentist:
    dentist = get_dentist(db, dentist_id)
    if not dentist.active:
        raise NotFoundError(f"Dentist {dentist_id} is inactive.")
    return dentist


def get_schedule(db: Session, dentist_id: int) -> list[DentistSchedule]:
    # validate dentist exists
    get_dentist(db, dentist_id)
    return list(
        db.scalars(
            select(DentistSchedule)
            .where(DentistSchedule.dentist_id == dentist_id)
            .order_by(DentistSchedule.working_day)
        ).all()
    )


def is_specialization_match(dentist: Dentist, required: str | None) -> bool:
    if not required:
        return True
    return (dentist.specialization or "").strip().lower() == required.strip().lower()


def eligible_dentists(db: Session, required_specialization: str | None) -> list[Dentist]:
    return [
        d
        for d in list_active_dentists(db)
        if is_specialization_match(d, required_specialization)
    ]
