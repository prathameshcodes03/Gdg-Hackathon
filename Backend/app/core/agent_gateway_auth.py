"""Shared-key authentication for the `/api/agent` gateway.

The voice-agent worker's MCP subprocess is the only intended caller of these
routes. It signs identity/confirmation artefacts, but those are per-request
payloads, not a transport credential: without a shared key anyone who can reach
the host could call `/identity/verify` and brute-force patient details. This
module adds that transport boundary.

Behavior:

- Key configured: every request must present the matching `X-Agent-Api-Key`
  header. A missing or wrong value is rejected with 401.
- Key empty in development: the check is skipped so local runs stay frictionless.
- Key empty in production: fail closed with 503. A public deployment that forgot
  to configure the key must not silently expose the gateway.

The key is never logged, echoed, or included in an error message.
"""
from __future__ import annotations

import hmac
import os

from fastapi import Header

from app.core.config import get_settings
from app.core.exceptions import ServiceUnavailableError, UnauthorizedError

AGENT_KEY_HEADER = "X-Agent-Api-Key"

_PRODUCTION_ENVIRONMENTS = {"production", "prod"}

_UNAUTHORIZED_MESSAGE = "Invalid agent gateway credentials."
_UNAVAILABLE_MESSAGE = "The agent gateway is not available."


def require_agent_gateway_key(
    x_agent_api_key: str | None = Header(default=None, alias=AGENT_KEY_HEADER),
) -> None:
    """FastAPI dependency enforcing the agent worker's shared key."""
    settings = get_settings()
    # The settings field is added by the gateway wiring patch after the
    # resilience rebase; until then read the process environment as well.
    expected = (
        os.getenv("AGENT_GATEWAY_API_KEY", "")
        or getattr(settings, "agent_gateway_api_key", "")
        or ""
    ).strip()

    if not expected:
        environment = (settings.environment or "").strip().lower()
        if environment in _PRODUCTION_ENVIRONMENTS:
            # Do not reveal that a key is simply missing.
            raise ServiceUnavailableError(_UNAVAILABLE_MESSAGE)
        return

    supplied = (x_agent_api_key or "").strip()
    # Compare bytes so a non-ASCII header cannot turn the check into a 500.
    if not supplied or not hmac.compare_digest(
        supplied.encode("utf-8"), expected.encode("utf-8")
    ):
        raise UnauthorizedError(_UNAUTHORIZED_MESSAGE)
