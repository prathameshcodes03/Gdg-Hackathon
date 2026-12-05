"""Handoff queue contracts shared by the caller UI and staff console."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

HANDOFF_REASONS = {
    "caller_request",
    "verification_failed",
    "tool_failure",
    "complex_request",
}


class HandoffCreateRequest(BaseModel):
    call_id: str = Field(min_length=1, max_length=120)
    reason: str = Field(default="caller_request", max_length=60)
    summary: str = Field(min_length=1, max_length=2000)

    @field_validator("call_id", "summary")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value

    @field_validator("reason")
    @classmethod
    def _known_reason(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in HANDOFF_REASONS:
            raise ValueError("reason must be one of: " + ", ".join(sorted(HANDOFF_REASONS)))
        return value


class HandoffStatusUpdate(BaseModel):
    status: Literal["open", "claimed", "closed"]


class HandoffTicketOut(BaseModel):
    id: str
    ticket_id: str
    call_id: str
    room: str
    reason: str
    summary: str
    status: str
    created_at: datetime | None = None


class HandoffListResponse(BaseModel):
    handoffs: list[HandoffTicketOut]
    count: int


class HandoffJoinResponse(BaseModel):
    url: str
    token: str
    room_name: str
    identity: str
    expires_in: int
    ticket: HandoffTicketOut
