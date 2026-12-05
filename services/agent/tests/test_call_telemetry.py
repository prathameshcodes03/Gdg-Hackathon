from unittest.mock import AsyncMock

import pytest
from livekit.agents.llm import ChatMessage
from livekit.agents.metrics import AgentSessionUsage, LLMModelUsage, STTModelUsage, TTSModelUsage

from agent import metrics
from agent.config import Settings


def test_sarvam_usage_prices_audio_chars_and_cached_tokens():
    settings = Settings(_env_file=None, database_url="", llm_provider="sarvam",
                        sarvam_tts_model="bulbul:v4-flash")
    usage = AgentSessionUsage(model_usage=[
        STTModelUsage(provider="sarvam", model="saaras:v4", audio_duration=30),
        TTSModelUsage(provider="sarvam", model="bulbul:v4-flash", characters_count=250),
        LLMModelUsage(provider="openai", model="sarvam-105b-conversations",
                      input_tokens=5000, input_cached_tokens=4000, output_tokens=100),
    ])

    result = metrics.summarize_usage(usage, settings)

    assert result.stt_audio_ms == 30_000
    assert result.tts_chars == 250
    assert result.llm_input_tokens == 5000
    assert result.llm_cached_input_tokens == 4000
    assert result.llm_output_tokens == 100
    assert result.cost_inr == pytest.approx(0.7585)


@pytest.mark.asyncio
async def test_turns_record_transcripts_and_latency(monkeypatch):
    pool = AsyncMock()
    monkeypatch.setattr(metrics, "_get_pool", AsyncMock(return_value=pool))
    items = [
        ChatMessage(role="user", content=["Synthetic caller identity"], metrics={"transcription_delay": 0.24}),
        ChatMessage(role="assistant", content=["Synthetic response"], metrics={
            "llm_node_ttft": 0.16, "tts_node_ttfb": 0.09, "e2e_latency": 1.75,
        }),
    ]

    await metrics.record_turns("test-call", items)

    query, rows = pool.executemany.call_args.args
    assert "text" in query
    assert rows == [
        ("test-call", 1, "user", "Synthetic caller identity", 240, None, None, None),
        ("test-call", 2, "agent", "Synthetic response", None, 160, 90, 1750),
    ]
