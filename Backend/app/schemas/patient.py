from datetime import date, datetime

from pydantic import BaseModel, Field, field_validator

from app.core.security import EMAIL_RE


class PatientCreate(BaseModel):
    full_name: str = Field(min_length=1, max_length=200)
    contact_number: str = Field(min_length=1, max_length=40)
    email: str | None = Field(default=None, max_length=200)
    # Optional onboarding field. Existing clients that omit it keep working; the
    # agent gateway requires a DOB match and fails closed for NULL records.
    date_of_birth: date | None = None

    @field_validator("full_name")
    @classmethod
    def _name_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("full_name must not be blank")
        return v

    @field_validator("email")
    @classmethod
    def _email_ok(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not v:
            return None
        if not EMAIL_RE.match(v):
            raise ValueError("invalid email format")
        return v


class PatientOut(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    full_name: str
    contact_number: str
    email: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class PatientCreated(PatientOut):
    created: bool
    # raw access token returned ONCE on creation; not stored in clear.
    patient_access_token: str | None = None
