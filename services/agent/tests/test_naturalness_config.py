"""Regression tests for the naturalness/turn-taking worker settings.

These tests never read a dotenv file and never call a provider. They pin the
concrete Sarvam parameters and prompt rules that the naturalness work depends
on, so a future edit cannot silently drift back to the server defaults (or to
artificial filler / early confirmations).
"""

from __future__ import annotations

import pytest

from agent import providers
from agent.config import Settings
from agent.prompts import build_system_prompt
from agent.workflow import is_affirmative

_ENV_KEYS = (
    "LLM_PROVIDER",
    "SARVAM_API_KEY",
    "SARVAM_STT_LANGUAGE",
    "SARVAM_STT_MODEL",
    "SARVAM_STT_MODE",
    "SARVAM_STT_STREAM_TYPE",
    "SARVAM_STT_ENDPOINTING",
    "SARVAM_STT_SAMPLE_RATE",
    "SARVAM_STT_VAD_MIN_SILENCE_MS",
    "SARVAM_STT_VAD_MIN_SPEECH_MS",
    "SARVAM_STT_VAD_SOT_THRESHOLD",
    "SARVAM_STT_VAD_PREFIX_PADDING_MS",
    "SARVAM_STT_PROMPT",
    "SARVAM_TTS_MODEL",
    "SARVAM_TTS_LANGUAGE",
    "SARVAM_TTS_SPEAKER",
    "SARVAM_TTS_PACE",
    "SARVAM_TTS_SAMPLE_RATE",
    "SARVAM_TTS_OUTPUT_CODEC",
    "SARVAM_TTS_MIN_BUFFER_SIZE",
    "SARVAM_TTS_MAX_CHUNK_LENGTH",
    "SARVAM_LLM_MODEL",
    "SARVAM_LLM_BASE_URL",
    "SARVAM_LLM_TEMPERATURE",
    "SARVAM_LLM_MAX_TOKENS",
    "TURN_ENDPOINTING_MIN_DELAY",
    "TURN_ENDPOINTING_MAX_DELAY",
    "TURN_INTERRUPTION_ENABLED",
    "TURN_INTERRUPTION_MODE",
    "TURN_PREEMPTIVE_GENERATION",
    "TURN_PREEMPTIVE_TTS",
)


def _settings(monkeypatch: pytest.MonkeyPatch, **overrides: object) -> Settings:
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    values: dict[str, object] = {
        "_env_file": None,
        # Explicit empty DB URL opts out of the Backend/.env fallback.
        "database_url": "",
        "direct_database_url": "",
        "sarvam_api_key": "sarvam-test-key",
    }
    values.update(overrides)
    return Settings(**values)


def test_stt_uses_documented_vad_and_domain_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import livekit.plugins.sarvam as sarvam_plugin

    captured: dict[str, object] = {}

    def fake_stt(**kwargs: object) -> str:
        captured.update(kwargs)
        return "sarvam-stt"

    monkeypatch.setattr(sarvam_plugin, "STTRealtime", fake_stt)

    settings = _settings(monkeypatch)
    assert providers.build_stt(settings) == "sarvam-stt"

    assert captured["endpointing"] == "vad"
    assert captured["sample_rate"] == 16000
    # Sarvam's LiveKit production starting point for clean WebRTC audio.
    assert captured["vad_min_silence_ms"] == 300
    assert captured["vad_min_speech_ms"] == 80
    assert captured["vad_sot_threshold"] == 0.5
    assert captured["vad_prefix_padding_ms"] == 300
    # A terminology hint, not an instruction the model could follow.
    assert "Dentora Dental Clinic" in str(captured["prompt"])
    assert captured["stream_type"] == "fast"
    assert captured["mode"] == "codemix"
    assert captured["api_key"] == "sarvam-test-key"


def test_tts_uses_documented_naturalness_parameters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import livekit.plugins.sarvam as sarvam_plugin

    captured: dict[str, object] = {}

    def fake_tts(**kwargs: object) -> str:
        captured.update(kwargs)
        return "sarvam-tts"

    monkeypatch.setattr(sarvam_plugin, "TTS", fake_tts)

    settings = _settings(monkeypatch)
    assert providers.build_tts(settings) == "sarvam-tts"

    # Sarvam's LiveKit example: 0.95 pace, 24 kHz linear PCM, 30-char first
    # buffer, 150-char sentence chunks. v4-flash honours pace; temperature is
    # forced server-side, so no temperature is sent.
    assert captured["pace"] == 0.95
    assert captured["speech_sample_rate"] == 24000
    assert captured["output_audio_codec"] == "linear16"
    assert captured["min_buffer_size"] == 30
    assert captured["max_chunk_length"] == 150
    assert "temperature" not in captured
    assert captured["api_key"] == "sarvam-test-key"


def test_sarvam_llm_passes_temperature_and_token_ceiling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import livekit.plugins.openai as openai_plugin

    captured: dict[str, object] = {}

    def fake_llm(**kwargs: object) -> str:
        captured.update(kwargs)
        return "sarvam-llm"

    monkeypatch.setattr(openai_plugin, "LLM", fake_llm)

    settings = _settings(monkeypatch)
    assert providers.build_llm(settings) == "sarvam-llm"
    assert captured["temperature"] == 0.4
    assert captured["max_completion_tokens"] == 512


def test_turn_handling_matches_research_and_sarvam_guide(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(monkeypatch)
    options = providers.build_turn_handling(settings)

    assert options["endpointing"] == {
        "mode": "fixed",
        "min_delay": 0.22,
        "max_delay": 2.0,
    }
    assert options["interruption"] == {
        "enabled": True,
        "mode": "adaptive",
    }
    # Preemptive generation is off: it can start a tool call before the final
    # caller transcript reaches the code-owned confirmation gate.
    assert options["preemptive_generation"] == {
        "enabled": False,
        "preemptive_tts": False,
    }
    # Turn detection stays on the session's semantic detector.
    assert "turn_detection" not in options


def test_naturalness_values_are_environment_tunable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SARVAM_TTS_PACE", "1.02")
    monkeypatch.setenv("SARVAM_STT_VAD_MIN_SILENCE_MS", "350")
    monkeypatch.setenv("TURN_ENDPOINTING_MIN_DELAY", "0.3")
    monkeypatch.setenv("TURN_INTERRUPTION_MODE", "vad")

    settings = Settings(
        _env_file=None,
        database_url="",
        direct_database_url="",
        sarvam_api_key="sarvam-test-key",
    )

    assert settings.sarvam_tts_pace == 1.02
    assert settings.sarvam_stt_vad_min_silence_ms == 350
    assert settings.turn_endpointing_min_delay == 0.3
    assert settings.turn_interruption_mode == "vad"


def test_prompt_forbids_filler_and_treats_backchannels_as_non_turns() -> None:
    # The prompt is wrapped for readability; compare on collapsed whitespace.
    prompt = " ".join(build_system_prompt("call-test").split())

    assert "Do not use filler words" in prompt
    assert "mm-hmm" in prompt
    assert "backchannel, not a turn" in prompt
    # The confirmation gate is stricter, not looser, at the prompt layer.
    assert "Never treat a backchannel" in prompt
    assert "Please say yes if you want me to book that." in prompt
    assert 'Do not treat "okay", "mm-hmm", "right", or "sure" as confirmation' in prompt
    # The existing safety sequence is intact.
    assert "get_confirmation_ref" in prompt
    assert "Claim success only when the tool returns ok = true" in prompt


@pytest.mark.parametrize(
    "text",
    [
        "Yes, I confirm. Please go ahead and book it.",
        "Yes, please try again. I confirm.",
        "Please use the earliest available appointment, I confirm.",
    ],
)
def test_explicit_confirmation_phrases_grant_the_gate(text: str) -> None:
    assert is_affirmative(text)


@pytest.mark.parametrize(
    "text",
    ["okay", "mm-hmm", "right", "sure", "yes?", "Yes if it's Friday."],
)
def test_acknowledgements_and_conditions_do_not_grant_the_gate(text: str) -> None:
    assert not is_affirmative(text)
