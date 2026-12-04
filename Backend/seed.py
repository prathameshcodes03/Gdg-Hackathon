"""Idempotent demo seed.

Run repeatedly safely. Creates ONE demo clinic, multiple dentists with
different specializations, individual schedules, configurable demo services.
No real patient information. Demo prices/durations are NOT official clinical
facts; they are clearly identified demo values and fully configurable.
"""
from datetime import time

from sqlalchemy import select

import app.models  # noqa: F401
from app.core.database import SessionLocal, init_db
from app.models.clinic import Clinic
from app.models.dentist import Dentist, DentistSchedule
from app.models.service import Service

DEMO_CLINIC_NAME = "BrightSmile Dental Clinic (DEMO)"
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
        # ---- Clinic (get-or-create) ----
        clinic = db.scalars(select(Clinic).where(Clinic.name == DEMO_CLINIC_NAME)).first()
        if clinic is None:
            clinic = Clinic(
                name=DEMO_CLINIC_NAME,
                address="Demo Street, Demo City (no real address)",
                contact_number="+91-0000000000",
                email="demo@example.invalid",
                timezone=CLINIC_TIMEZONE,
                opening_hours=time(9, 0),
                closing_hours=time(18, 0),
                working_days="1,2,3,4,5,6",
                active=True,
            )
            db.add(clinic)
            db.flush()

        # ---- Dentists (get-or-create by name) ----
        dentists = [
            {
                "full_name": "Dr. Ananya Mehta",
                "specialization": "General Dentistry",
                "description": "DEMO dentist; general dental care. Not clinical advice.",
                "schedules": [_sched(d, "09:00", "18:00", "13:00", "14:00") for d in range(1, 6)],
            },
            {
                "full_name": "Dr. Rohan Verma",
                "specialization": "Orthodontics",
                "description": "DEMO dentist; braces/orthodontics. Not clinical advice.",
                "schedules": [
                    _sched(1, "10:00", "16:00", "13:00", "13:30"),
                    _sched(3, "10:00", "16:00", "13:00", "13:30"),
                    _sched(5, "10:00", "16:00", "13:00", "13:30"),
                ],
            },
            {
                "full_name": "Dr. Priya Nair",
                "specialization": "Oral Surgery",
                "description": "DEMO dentist; oral surgery. Not clinical advice.",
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

        # ---- Services (get-or-create by name); DEMO values, not official ----
        services = [
            ("Dental consultation", "DEMO administrative consultation slot.", 30, "500.00", None),
            ("Teeth cleaning", "DEMO routine cleaning slot.", 45, "1000.00", None),
            ("Dental filling consultation", "DEMO filling consultation slot.", 30, "800.00", "General Dentistry"),
            ("Braces consultation", "DEMO orthodontic consultation slot.", 45, "1500.00", "Orthodontics"),
            ("Tooth extraction consultation", "DEMO extraction consultation slot.", 30, "1200.00", "Oral Surgery"),
        ]
        for name, desc, duration, price, req in services:
            if db.scalars(select(Service).where(Service.name == name)).first() is None:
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

        db.commit()
    finally:
        db.close()


if __name__ == "__main__":
    seed()
    print("Seed complete (idempotent). Demo data only.")
