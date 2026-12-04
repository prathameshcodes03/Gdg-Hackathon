from datetime import time

from sqlalchemy import Boolean, Integer, String, Time
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Clinic(Base):
    __tablename__ = "clinics"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    address: Mapped[str] = mapped_column(String(400), nullable=False)
    contact_number: Mapped[str] = mapped_column(String(40), nullable=False)
    email: Mapped[str | None] = mapped_column(String(200), nullable=True)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="Asia/Kolkata")
    opening_hours: Mapped[time] = mapped_column(Time, nullable=False)
    closing_hours: Mapped[time] = mapped_column(Time, nullable=False)
    # comma-separated ISO weekday numbers (1=Monday .. 7=Sunday)
    working_days: Mapped[str] = mapped_column(String(32), nullable=False, default="1,2,3,4,5,6")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    def working_day_set(self) -> set[int]:
        out: set[int] = set()
        for part in self.working_days.split(","):
            part = part.strip()
            if part.isdigit():
                out.add(int(part))
        return out
