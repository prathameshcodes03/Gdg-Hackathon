from pydantic import BaseModel, ConfigDict


class ClinicOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    address: str
    contact_number: str
    email: str | None = None
    timezone: str
    opening_hours: str
    closing_hours: str
    working_days: list[int]
    active: bool
