from typing import Literal

from pydantic import BaseModel, Field, field_validator


class ProfileOut(BaseModel):
    id: int
    full_name: str | None = None
    email: str
    role: str
    patient_id: int | None = None
    dentist_id: int | None = None
    is_active: bool
    created_at: str
    avatar_url: str | None = None


class ProfileUpdate(BaseModel):
    full_name: str = Field(min_length=1, max_length=200)

    @field_validator("full_name")
    @classmethod
    def trim_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Full name cannot be blank.")
        return value


class AvatarUploadAuthRequest(BaseModel):
    content_type: Literal["image/jpeg", "image/png", "image/webp"]


class AvatarSaveRequest(BaseModel):
    file_id: str = Field(min_length=1, max_length=255, pattern=r"^[A-Za-z0-9_-]+$")
    upload_token: str = Field(min_length=20, max_length=100)


class AvatarUploadAuthOut(BaseModel):
    public_key: str
    url_endpoint: str
    token: str
    expire: int
    signature: str
    file_name: str
