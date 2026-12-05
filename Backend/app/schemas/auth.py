"""Authentication request/response schemas."""
from datetime import date, datetime

from pydantic import BaseModel, Field, field_validator

from app.core.security import EMAIL_RE


class PatientRegister(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(max_length=255)
    phone: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1)
    date_of_birth: date | None = None
    verification_token: str = Field(min_length=32, max_length=200)

    @field_validator("date_of_birth")
    @classmethod
    def _date_of_birth_not_future(cls, value: date | None) -> date | None:
        if value is not None and value > date.today():
            raise ValueError("date of birth cannot be in the future")
        return value

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name must not be blank")
        return v

    @field_validator("email")
    @classmethod
    def _email_ok(cls, v: str) -> str:
        v = v.strip().lower()
        if not v:
            raise ValueError("email must not be blank")
        if not EMAIL_RE.match(v):
            raise ValueError("invalid email format")
        return v

    @field_validator("phone")
    @classmethod
    def _phone_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("phone must not be blank")
        return v


class LoginRequest(BaseModel):
    email: str = Field(max_length=255)
    password: str = Field(min_length=1)

    @field_validator("email")
    @classmethod
    def _email_ok(cls, v: str) -> str:
        v = v.strip().lower()
        if not v:
            raise ValueError("email must not be blank")
        if not EMAIL_RE.match(v):
            raise ValueError("invalid email format")
        return v


class EmailOnlyRequest(BaseModel):
    email: str = Field(max_length=255)

    @field_validator("email")
    @classmethod
    def _email_ok(cls, v: str) -> str:
        v = v.strip().lower()
        if not EMAIL_RE.match(v):
            raise ValueError("invalid email format")
        return v


class VerifyEmailRequest(EmailOnlyRequest):
    code: str = Field(pattern=r"^\d{6}$")


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: dict


class RegisteredUserOut(BaseModel):
    id: int
    email: str
    role: str
    patient_id: int | None = None
    is_active: bool


class PatientRegisterResponse(BaseModel):
    message: str
    user: RegisteredUserOut


class UserMe(BaseModel):
    id: int
    email: str
    role: str
    patient_id: int | None = None
    dentist_id: int | None = None
    is_active: bool
    full_name: str | None = None
    avatar_url: str | None = None
    created_at: datetime | None = None
