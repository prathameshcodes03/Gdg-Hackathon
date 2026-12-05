"""Request/response schemas for browser voice transport."""
from pydantic import BaseModel, Field


class RoomTokenRequest(BaseModel):
    """A browser caller asks for a room token.

    ``room_name`` is optional: when omitted the backend creates a unique room and
    the frontend displays the returned name/call id. Passing an existing room is
    allowed for a deliberate rejoin; the caller is not granted access to another
    caller's room because each token is scoped to the requested room only.
    """

    room_name: str | None = Field(default=None, max_length=120)
    dispatch_agent: bool = True


class RoomTokenResponse(BaseModel):
    url: str
    token: str
    room_name: str
    identity: str
    expires_in: int


class LiveKitStatusResponse(BaseModel):
    configured: bool
    agent_name: str | None = None
    token_ttl_seconds: int
