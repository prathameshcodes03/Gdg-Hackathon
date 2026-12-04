"""Admin management schemas."""
from pydantic import BaseModel, Field, field_validator

from app.core.security import EMAIL_RE


class DentistRegisterRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(max_length=255)
    phone: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1)
    specialization: str = Field(min_length=1, max_length=200)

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

    @field_validator("specialization")
    @classmethod
    def _specialization_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("specialization must not be blank")
        return v


class DentistRegisterResponse(BaseModel):
    message: str
    doctor_id: int
    user_id: int
    role: str
