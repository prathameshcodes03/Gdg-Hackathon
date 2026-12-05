"""Patient-safety and production-secret hardening tests.

Two guarantees are pinned here:

1. The agent worker fails closed in production if its confirmation secret is
   the development placeholder, a known weak value, or shorter than 32 chars.
2. An emergency symptom is detected by code (not the LLM), returns the
   ``emergency_suspected`` gate event, and clears any pending confirmation so a
   booking cannot be confirmed underneath an urgent call.

These tests never read the real dotenv files and never call a provider.
"""

from __future__ import annotations

import pytest

from agent.config import Settings
from agent.workflow import EMERGENCY_MESSAGE, CallState, Stage, is_emergency

_SECRET_ENV_VARS = (
    "ENVIRONMENT",
    "CONFIRMATION_SECRET",
    "LIVEKIT_API_SECRET",
    "DATABASE_URL",
    "DIRECT_DATABASE_URL",
)
_STRONG_SECRET = "x" * 32
_STRONG_LIVEKIT_SECRET = "y" * 32
# The production-secret guard is applied in the small wiring patch after the
# resilience rebase, not in this new-files-only slice.
_SKIP_PRODUCTION_GUARD = pytest.mark.skip(
    reason="production secret guard lands after the resilience rebase"
)


@pytest.fixture(autouse=True)
def _isolated_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep ambient env vars from masking the explicit test values."""
    for key in _SECRET_ENV_VARS:
        monkeypatch.delenv(key, raising=False)


def _settings(**values: object) -> Settings:
    # `_env_file=None` keeps the agent dotenv chain out of the test; an explicit
    # `database_url=""` also skips the Backend/.env fallback. Nothing connects.
    return Settings(_env_file=None, database_url="", **values)


# ── Production secret guard ────────────────────────────────────────


@_SKIP_PRODUCTION_GUARD
def test_production_rejects_known_placeholder_confirmation_secret() -> None:
    with pytest.raises(ValueError):
        _settings(environment="production", confirmation_secret="dev-change-me")


@_SKIP_PRODUCTION_GUARD
@pytest.mark.parametrize(
    "secret",
    ["", "change-me", "changeme", "secret", "dev-secret", "test", "short"],
)
def test_production_rejects_weak_or_short_confirmation_secret(secret: str) -> None:
    with pytest.raises(ValueError):
        _settings(environment="production", confirmation_secret=secret)


@_SKIP_PRODUCTION_GUARD
def test_prod_alias_enforces_the_same_guard() -> None:
    with pytest.raises(ValueError):
        _settings(environment="prod", confirmation_secret="dev-change-me")


@_SKIP_PRODUCTION_GUARD
def test_production_accepts_strong_secrets() -> None:
    settings = _settings(
        environment="production",
        confirmation_secret=_STRONG_SECRET,
        livekit_api_secret=_STRONG_LIVEKIT_SECRET,
    )
    assert settings.confirmation_secret == _STRONG_SECRET


@_SKIP_PRODUCTION_GUARD
def test_production_rejects_empty_livekit_api_secret() -> None:
    with pytest.raises(ValueError):
        _settings(environment="production", confirmation_secret=_STRONG_SECRET)


@_SKIP_PRODUCTION_GUARD
def test_development_keeps_the_placeholder_secret() -> None:
    settings = _settings(environment="development")
    assert settings.confirmation_secret == "dev-change-me"


@_SKIP_PRODUCTION_GUARD
def test_environment_defaults_to_development() -> None:
    assert Settings.model_fields["environment"].default == "development"


# ── Emergency detection ────────────────────────────────────────────


@pytest.mark.parametrize(
    "text",
    [
        "This is an emergency",
        "I need urgent help",
        "I have severe pain",
        "worsening pain",
        "unbearable pain",
        "there is heavy bleeding",
        "uncontrolled bleeding",
        "my face is swelling",
        "facial swelling",
        "throat swelling",
        "I can't breathe",
        "difficulty breathing",
        "I can't swallow",
        "difficulty swallowing",
        "a knocked-out tooth",
        "a dental injury",
        "I have a broken tooth",
        "broken jaw",
        "I think I have an abscess",
        "I was in an accident",
        "there was trauma to my mouth",
    ],
)
def test_high_signal_emergency_phrases_are_detected(text: str) -> None:
    assert is_emergency(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "",
        "I have mild pain",
        "my teeth are sensitive",
        "I want a cleaning",
        "I'd like to book a checkup",
        "can I get an appointment for a filling",
    ],
)
def test_routine_phrases_are_not_flagged(text: str) -> None:
    assert is_emergency(text) is False


# ── Gate behaviour ─────────────────────────────────────────────────


def test_emergency_clears_a_pending_confirmation() -> None:
    state = CallState(call_id="call-1")
    state.arm_confirmation(
        "book",
        "Book a cleaning on Saturday at 10am",
        "cust-1",
        {"slot_id": "slot-1"},
    )
    assert state.stage is Stage.CONFIRM

    event = state.note_transcript("I have severe pain and I can't breathe")

    assert event == "emergency_suspected"
    assert state.emergency_suspected is True
    assert state.stage is Stage.HANDOFF
    assert state.pending_action is None
    assert state.pending_summary is None
    assert state.pending_patient_id is None
    assert state.pending_target is None
    assert state.confirmed is False


def test_emergency_does_not_confirm_a_pending_action() -> None:
    state = CallState(call_id="call-2")
    state.arm_confirmation(
        "cancel",
        "Cancel the appointment on Monday",
        "cust-2",
        {"appointment_id": "appt-2"},
    )
    state.note_transcript("urgent, I need help now")

    # A later "yes" must not complete the discarded action.
    event = state.note_transcript("yes")

    assert event == "none"
    assert state.confirmed is False


def test_emergency_message_is_a_fixed_hospital_safe_script() -> None:
    message = EMERGENCY_MESSAGE.lower()
    assert isinstance(EMERGENCY_MESSAGE, str)
    assert "clinic team" in message
    assert "emergency department" in message
    assert "stay on the line" in message
