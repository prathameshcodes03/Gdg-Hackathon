"""Regression tests for the conversation LLM provider selection.

Sarvam is the default provider so the LLM matches the Sarvam STT/TTS stack.
Google (Gemini) and Groq stay explicit overrides, and Google embeddings still
power the existing Neon RAG index regardless of the LLM provider.

The tests build ``Settings`` with ``_env_file=None`` and clear the relevant
process environment variables first, so they never read a real dotenv file or
depend on the developer's machine.
"""

from __future__ import annotations

import pytest

from agent import providers
from agent.config import SUPPORTED_LLM_PROVIDERS, Settings

_ENV_KEYS = (
    "LLM_PROVIDER",
    "LLM_MODEL",
    "SARVAM_API_KEY",
    "SARVAM_LLM_MODEL",
    "SARVAM_LLM_BASE_URL",
    "GOOGLE_API_KEY",
    "GROQ_API_KEY",
    "GROQ_MODEL",
    "GROQ_BASE_URL",
)


def _settings(monkeypatch: pytest.MonkeyPatch, **overrides: object) -> Settings:
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    values: dict[str, object] = {
        "_env_file": None,
        # Explicit empty DB URL opts out of the Backend/.env fallback.
        "database_url": "",
        "direct_database_url": "",
    }
    values.update(overrides)
    return Settings(**values)


def test_default_provider_is_sarvam(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(monkeypatch)

    assert SUPPORTED_LLM_PROVIDERS[0] == "sarvam"
    assert settings.llm_provider_name == "sarvam"
    assert settings.llm_provider_error is None
    assert settings.sarvam_llm_model == "sarvam-105b-conversations"
    assert settings.sarvam_llm_base_url == "https://api.sarvam.ai/v1"
    # Google's model setting remains intact for an explicit Google override.
    assert settings.llm_model == "gemini-3.8-flash"


def test_build_llm_sarvam_uses_openai_adapter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import livekit.plugins.openai as openai_plugin

    captured: dict[str, object] = {}

    def fake_llm(**kwargs: object) -> str:
        captured.update(kwargs)
        return "sarvam-llm"

    monkeypatch.setattr(openai_plugin, "LLM", fake_llm)

    settings = _settings(
        monkeypatch,
        sarvam_api_key="sarvam-test-key",
        sarvam_llm_model="sarvam-105b-conversations",
        sarvam_llm_base_url="https://api.sarvam.ai/v1",
    )
    assert providers.build_llm(settings) == "sarvam-llm"
    assert captured == {
        "model": "sarvam-105b-conversations",
        "api_key": "sarvam-test-key",
        "base_url": "https://api.sarvam.ai/v1",
        "temperature": 0.4,
        "max_completion_tokens": 512,
    }


def test_build_llm_sarvam_requires_sarvam_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(monkeypatch, sarvam_api_key="")

    with pytest.raises(ValueError, match="SARVAM_API_KEY"):
        providers.build_llm(settings)


def test_google_override_is_preserved(monkeypatch: pytest.MonkeyPatch) -> None:
    import livekit.plugins.google as google_plugin

    captured: dict[str, object] = {}

    def fake_llm(**kwargs: object) -> str:
        captured.update(kwargs)
        return "google-llm"

    monkeypatch.setattr(google_plugin, "LLM", fake_llm)

    settings = _settings(
        monkeypatch,
        llm_provider="google",
        llm_model="gemini-3.8-flash",
        google_api_key="google-test-key",
    )
    assert providers.build_llm(settings) == "google-llm"
    assert captured == {
        "model": "gemini-3.8-flash",
        "api_key": "google-test-key",
        "vertexai": False,
    }


def test_groq_override_is_preserved(monkeypatch: pytest.MonkeyPatch) -> None:
    import livekit.plugins.openai as openai_plugin

    captured: dict[str, object] = {}

    def fake_llm(**kwargs: object) -> str:
        captured.update(kwargs)
        return "groq-llm"

    monkeypatch.setattr(openai_plugin, "LLM", fake_llm)

    settings = _settings(
        monkeypatch,
        llm_provider="groq",
        groq_api_key="groq-test-key",
        groq_model="openai/gpt-oss-120b",
        groq_base_url="https://api.groq.com/openai/v1",
    )
    assert providers.build_llm(settings) == "groq-llm"
    assert captured == {
        "model": "openai/gpt-oss-120b",
        "api_key": "groq-test-key",
        "base_url": "https://api.groq.com/openai/v1",
    }


def test_rag_still_requires_google_embeddings_on_sarvam(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_url = "postgresql://user:pass@127.0.0.1:5432/db"
    without_google = _settings(
        monkeypatch,
        llm_provider="sarvam",
        sarvam_api_key="sarvam-test-key",
        database_url=database_url,
        google_api_key="",
    )
    assert without_google.rag_enabled is False

    with_google = _settings(
        monkeypatch,
        llm_provider="sarvam",
        sarvam_api_key="sarvam-test-key",
        database_url=database_url,
        google_api_key="google-test-key",
    )
    assert with_google.rag_enabled is True
    assert with_google.embedding_model == "gemini-embedding-001"


def test_preflight_offline_reports_sarvam_selection(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts import preflight

    settings = _settings(
        monkeypatch,
        sarvam_api_key="sarvam-test-key",
        sarvam_llm_model="sarvam-105b-conversations",
        sarvam_llm_base_url="https://api.sarvam.ai/v1",
    )
    report = preflight.Report()
    preflight.check_configuration(settings, report)

    output = capsys.readouterr().out
    assert "LLM provider: sarvam (sarvam-105b-conversations)" in output
    assert "SARVAM_API_KEY present" in output
    assert "Sarvam LLM base URL: https://api.sarvam.ai/v1" in output
    assert not any("LLM provider" in problem for problem in report.problems)


async def test_preflight_live_probe_targets_sarvam_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts import preflight

    captured: dict[str, object] = {}

    class _Response:
        status_code = 200
        text = "ok"

    class _Client:
        def __init__(self, **kwargs: object) -> None:
            captured["client_kwargs"] = kwargs

        async def __aenter__(self) -> "_Client":
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def post(self, url: str, **kwargs: object) -> _Response:
            captured["url"] = url
            captured.update(kwargs)
            return _Response()

    monkeypatch.setattr(preflight.httpx, "AsyncClient", _Client)

    settings = _settings(
        monkeypatch,
        sarvam_api_key="sarvam-test-key",
        sarvam_llm_model="sarvam-105b-conversations",
        sarvam_llm_base_url="https://api.sarvam.ai/v1",
    )
    report = preflight.Report()
    await preflight.probe_llm(settings, report, timeout=1.0)

    assert report.problems == []
    assert captured["url"] == "https://api.sarvam.ai/v1/chat/completions"
    assert captured["headers"] == {"Authorization": "Bearer sarvam-test-key"}
    assert captured["json"] == {
        "model": "sarvam-105b-conversations",
        "messages": [{"role": "user", "content": "Reply with the word ok."}],
        "max_tokens": 5,
        "stream": False,
    }
