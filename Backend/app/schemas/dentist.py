from pydantic import BaseModel, ConfigDict


class DentistOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    full_name: str
    specialization: str
    description: str | None = None
    contact_information: str | None = None
    active: bool


class DentistScheduleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    dentist_id: int
    working_day: int
    start_time: str
    end_time: str
    break_start: str | None = None
    break_end: str | None = None
    active: bool
