import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from livekit.agents.llm import ChatMessage
from livekit.agents.metrics import AgentSessionUsage, LLMModelUsage, STTModelUsage, TTSModelUsage

from agent import metrics
from agent.config import Settings


def _install_batched_metrics(
    monkeypatch: pytest.MonkeyPatch,
    *,
    batch_size: int = 20,
    flush_interval_ms: int = 500,
    buffer_max: int = 200,
) -> AsyncMock:
    """Point metrics at a fake pool and configure the batcher for one test."""
    pool = AsyncMock()
    monkeypatch.setattr(metrics, "_get_pool", AsyncMock(return_value=pool))
    monkeypatch.setattr(
        metrics,
        "get_settings",
        lambda: SimpleNamespace(
            metrics_enabled=True,
            asyncpg_dsn="postgresql://metrics.test/db",
            tool_event_batch_size=batch_size,
            tool_event_flush_interval_ms=flush_interval_ms,
            tool_event_buffer_max=buffer_max,
        ),
    )
    return pool


async def _record(call_id: str, tool_name: str, status: str = "ok") -> None:
    await metrics.record_tool_event(
        call_id,
        tool_name,
        {"arg": tool_name},
        {"ok": status == "ok"},
        status,
        12,
    )


async def _wait_for_flush(pool: AsyncMock, *, timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while pool.executemany.await_count == 0 and loop.time() < deadline:
        await asyncio.sleep(0.01)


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


@pytest.mark.asyncio
async def test_tool_events_flush_at_batch_size(monkeypatch):
    pool = _install_batched_metrics(monkeypatch, batch_size=3)

    await _record("call-a", "tool-0")
    await _record("call-a", "tool-1")
    pool.executemany.assert_not_awaited()

    await _record("call-a", "tool-2")

    pool.executemany.assert_awaited_once()
    query, rows = pool.executemany.call_args.args
    assert "INSERT INTO tool_events" in query
    assert [row[1] for row in rows] == ["tool-0", "tool-1", "tool-2"]
    assert metrics.tool_event_batch_stats() == metrics.ToolEventBatchStats(
        queued=0, flushed=3, dropped=0, batches=1, failures=0
    )


@pytest.mark.asyncio
async def test_tool_events_flush_on_interval(monkeypatch):
    pool = _install_batched_metrics(
        monkeypatch, batch_size=20, flush_interval_ms=25
    )

    await _record("call-a", "tool-0")
    pool.executemany.assert_not_awaited()

    await _wait_for_flush(pool)

    pool.executemany.assert_awaited_once()
    _, rows = pool.executemany.call_args.args
    assert [row[1] for row in rows] == ["tool-0"]


@pytest.mark.asyncio
async def test_tool_events_flush_on_call_end(monkeypatch):
    pool = _install_batched_metrics(monkeypatch, batch_size=20)

    await _record("call-a", "tool-0")
    pool.executemany.assert_not_awaited()

    await metrics.finish_call("call-a")

    pool.executemany.assert_awaited_once()
    _, rows = pool.executemany.call_args.args
    assert [row[1] for row in rows] == ["tool-0"]
    assert metrics.tool_event_batch_stats().flushed == 1


@pytest.mark.asyncio
async def test_tool_event_buffer_drops_oldest_on_overflow(monkeypatch):
    pool = _install_batched_metrics(
        monkeypatch, batch_size=10, buffer_max=3
    )

    for index in range(5):
        await _record("call-a", f"tool-{index}")

    stats = metrics.tool_event_batch_stats()
    assert stats.queued == 3
    assert stats.dropped == 2

    await metrics.flush_tool_events()

    pool.executemany.assert_awaited_once()
    _, rows = pool.executemany.call_args.args
    assert [row[1] for row in rows] == ["tool-2", "tool-3", "tool-4"]


@pytest.mark.asyncio
async def test_tool_event_batching_is_fail_open(monkeypatch):
    pool = _install_batched_metrics(monkeypatch, batch_size=2)
    pool.executemany.side_effect = RuntimeError("database unavailable")

    await _record("call-a", "tool-0")
    await _record("call-a", "tool-1")

    stats = metrics.tool_event_batch_stats()
    assert stats.failures == 1
    assert stats.dropped == 2
    assert stats.flushed == 0

    # The next event must still be accepted after the failed batch.
    pool.executemany.side_effect = None
    await _record("call-a", "tool-2")
    await metrics.flush_tool_events()

    assert metrics.tool_event_batch_stats().flushed == 1
    _, rows = pool.executemany.call_args.args
    assert [row[1] for row in rows] == ["tool-2"]
