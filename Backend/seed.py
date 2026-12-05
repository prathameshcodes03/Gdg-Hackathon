"""Idempotent clinic seed.

Run repeatedly safely. Creates ONE clinic, multiple dentists with
different specializations, individual schedules, and configurable services.
No real patient information. Configured prices/durations are sample clinic
values and fully configurable.
"""
from datetime import time

from sqlalchemy import select

import app.models  # noqa: F401
from app.core.database import SessionLocal, init_db
from app.models.clinic import Clinic
from app.models.dentist import Dentist, DentistSchedule
from app.models.service import Service

CLINIC_NAME = "Dentora Dental Clinic"
LEGACY_CLINIC_NAME = "BrightSmile Dental Clinic (DEMO)"
CLINIC_TIMEZONE = "Asia/Kolkata"


# working_day: 1=Mon .. 7=Sun
def _sched(weekday, start, end, brk_start=None, brk_end=None):
    return DentistSchedule(
        working_day=weekday,
        start_time=time.fromisoformat(start),
        end_time=time.fromisoformat(end),
        break_start=time.fromisoformat(brk_start) if brk_start else None,
        break_end=time.fromisoformat(brk_end) if brk_end else None,
        active=True,
    )


def seed() -> None:
    init_db()
    db = SessionLocal()
    try:
        # ---- Clinic (get-or-create, migrating legacy seeded name if present) ----
        clinic = db.scalars(
            select(Clinic).where(Clinic.name.in_([CLINIC_NAME, LEGACY_CLINIC_NAME]))
        ).first()
        if clinic is None:
            clinic = Clinic(
                name=CLINIC_NAME,
                address="120 Wellness Avenue, Suite 204",
                contact_number="+91-0000000000",
                email="care@dentoraclinic.example",
                timezone=CLINIC_TIMEZONE,
                opening_hours=time(9, 0),
                closing_hours=time(18, 0),
                working_days="1,2,3,4,5,6",
                active=True,
            )
            db.add(clinic)
            db.flush()
        else:
            if clinic.name == LEGACY_CLINIC_NAME:
                clinic.name = CLINIC_NAME
            if clinic.address and "demo" in clinic.address.lower():
                clinic.address = "120 Wellness Avenue, Suite 204"
            if clinic.email and "demo" in clinic.email.lower():
                clinic.email = "care@dentoraclinic.example"

        # ---- Dentists (get-or-create by name) ----
        dentists = [
            {
                "full_name": "Dr. Ananya Mehta",
                "specialization": "General Dentistry",
                "description": "General dental care and routine checkups.",
                "schedules": [_sched(d, "09:00", "18:00", "13:00", "14:00") for d in range(1, 6)],
            },
            {
                "full_name": "Dr. Rohan Verma",
                "specialization": "Orthodontics",
                "description": "Orthodontic care and braces consultations.",
                "schedules": [
                    _sched(1, "10:00", "16:00", "13:00", "13:30"),
                    _sched(3, "10:00", "16:00", "13:00", "13:30"),
                    _sched(5, "10:00", "16:00", "13:00", "13:30"),
                ],
            },
            {
                "full_name": "Dr. Priya Nair",
                "specialization": "Oral Surgery",
                "description": "Oral surgery and extraction consultations.",
                "schedules": [
                    _sched(2, "09:00", "15:00", "12:00", "12:30"),
                    _sched(4, "09:00", "15:00", "12:00", "12:30"),
                    _sched(6, "09:00", "15:00", "12:00", "12:30"),
                ],
            },
        ]

        for d in dentists:
            existing = db.scalars(select(Dentist).where(Dentist.full_name == d["full_name"])).first()
            if existing is None:
                dentist = Dentist(
                    full_name=d["full_name"],
                    specialization=d["specialization"],
                    description=d["description"],
                    contact_information=None,
                    active=True,
                )
                db.add(dentist)
                db.flush()
                for sch in d["schedules"]:
                    sch.dentist_id = dentist.id
                    db.add(sch)
            elif existing.description and "demo" in existing.description.lower():
                existing.description = d["description"]

        # ---- Services (get-or-create by name) ----
        services = [
            ("Dental consultation", "Standard dental consultation slot.", 30, "500.00", None),
            ("Teeth cleaning", "Routine teeth cleaning slot.", 45, "1000.00", None),
            ("Dental filling consultation", "Dental filling consultation slot.", 30, "800.00", "General Dentistry"),
            ("Braces consultation", "Orthodontic consultation slot.", 45, "1500.00", "Orthodontics"),
            ("Tooth extraction consultation", "Extraction consultation slot.", 30, "1200.00", "Oral Surgery"),
        ]
        for name, desc, duration, price, req in services:
            existing_svc = db.scalars(select(Service).where(Service.name == name)).first()
            if existing_svc is None:
                db.add(
                    Service(
                        name=name,
                        description=desc,
                        duration_minutes=duration,
                        price=price,
                        required_specialization=req,
                        active=True,
                    )
                )
            elif existing_svc.description and "demo" in existing_svc.description.lower():
                existing_svc.description = desc

        db.commit()
    finally:
        db.close()


if __name__ == "__main__":
    seed()
    print("Seed complete (idempotent).")
