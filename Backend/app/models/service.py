from decimal import Decimal

from sqlalchemy import Boolean, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Service(Base):
    __tablename__ = "services"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(String(600), nullable=True)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    # Price is optional configured value; NOT an official clinical fact.
    price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    # If set, only dentists whose specialization matches may perform it.
    required_specialization: Mapped[str | None] = mapped_column(String(200), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
