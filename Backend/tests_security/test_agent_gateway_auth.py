"""Unit tests for the shared-key gate on the `/api/agent` gateway.

These tests are deliberately isolated from `Backend/tests`, whose conftest
requires a disposable PostgreSQL `TEST_DATABASE_URL`. Nothing here connects to a
database or the network: the DSN points at a discard port and settings are
rebuilt from environment variables per test.
"""
from __future__ import annotations

import os

# Configure a dummy, non-connecting DSN before `app.core.config` is imported.
# OS env vars take precedence over any `.env` file the app would otherwise read.
os.environ["DATABASE_URL"] = "postgresql://test:test@127.0.0.1:9/agent_gateway_test"
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.pop("AGENT_GATEWAY_API_KEY", None)

import pytest  # noqa: E402

from app.core.agent_gateway_auth import (  # noqa: E402
    AGENT_KEY_HEADER,
    require_agent_gateway_key,
)
from app.core.config import get_settings  # noqa: E402
from app.core.exceptions import ServiceUnavailableError, UnauthorizedError  # noqa: E402

# Long, non-placeholder values so production-mode Settings validation passes
# regardless of which other fields the app validates.
_STRONG_SECRET = "test-only-secret-value-that-is-at-least-32-chars"


def _configure(monkeypatch: pytest.MonkeyPatch, *, key: str, environment: str) -> None:
    monkeypatch.setenv("ENVIRONMENT", environment)
    monkeypatch.setenv("AGENT_GATEWAY_API_KEY", key)
    monkeypatch.setenv("JWT_SECRET_KEY", _STRONG_SECRET)
    monkeypatch.setenv("CONFIRMATION_SECRET", _STRONG_SECRET)
    get_settings.cache_clear()


def test_header_name_is_stable() -> None:
    assert AGENT_KEY_HEADER == "X-Agent-Api-Key"


def test_configured_key_accepts_matching_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch, key="shared-agent-key", environment="development")

    assert require_agent_gateway_key("shared-agent-key") is None


def test_configured_key_rejects_missing_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch, key="shared-agent-key", environment="development")

    with pytest.raises(UnauthorizedError):
        require_agent_gateway_key(None)


def test_configured_key_rejects_wrong_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch, key="shared-agent-key", environment="development")

    with pytest.raises(UnauthorizedError):
        require_agent_gateway_key("not-the-key")


def test_configured_key_rejects_empty_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch, key="shared-agent-key", environment="production")

    with pytest.raises(UnauthorizedError):
        require_agent_gateway_key("")


def test_empty_key_is_harmless_in_development(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch, key="", environment="development")

    assert require_agent_gateway_key(None) is None


def test_empty_key_fails_closed_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch, key="", environment="production")

    with pytest.raises(ServiceUnavailableError):
        require_agent_gateway_key(None)


def test_empty_key_fails_closed_for_prod_alias(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch, key="", environment="prod")

    with pytest.raises(ServiceUnavailableError):
        require_agent_gateway_key("anything")


def test_error_messages_do_not_leak_the_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch, key="super-secret-agent-key", environment="development")

    with pytest.raises(UnauthorizedError) as excinfo:
        require_agent_gateway_key("wrong")

    assert "super-secret-agent-key" not in str(excinfo.value)
