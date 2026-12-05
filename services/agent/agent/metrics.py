"""Best-effort call telemetry in Neon.

Metrics must never break a live call: every write fails open and logs.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import threading
import weakref
from collections import deque
from dataclasses import dataclass
from typing import Any

import asyncpg

from livekit.agents.llm import ChatMessage
from livekit.agents.metrics import AgentSessionUsage, LLMModelUsage, STTModelUsage, TTSModelUsage

from .config import Settings, get_settings
from .redaction import redact_text, redact_tool_args, redact_tool_result

logger = logging.getLogger("agent.metrics")

# INR prices mirror db/migrations/0002_agent.sql. Update both together.
STT_INR_PER_MINUTE = 0.49
TTS_INR_PER_CHAR = 0.002
GEMINI_INR_PER_1M_INPUT = 63.0
GEMINI_INR_PER_1M_OUTPUT = 315.0
SARVAM_INR_PER_1M_INPUT = 10.0
SARVAM_INR_PER_1M_CACHED = 0.25
SARVAM_INR_PER_1M_OUTPUT = 25.0


@dataclass(frozen=True)
class CallUsage:
    stt_audio_ms: int
    llm_input_tokens: int
    llm_cached_input_tokens: int
    llm_output_tokens: int
    tts_chars: int
    cost_inr: float


@dataclass(frozen=True)
class ToolEventBatchStats:
    """Snapshot of the in-process tool_events batcher, for logs and health."""

    queued: int
    flushed: int
    dropped: int
    batches: int
    failures: int = 0


_TOOL_EVENT_INSERT_SQL = """
INSERT INTO tool_events (call_id, tool_name, args, result, status, latency_ms)
VALUES ($1,$2,$3::jsonb,$4::jsonb,$5,$6)
"""

# Batch bounds. The settings override these defaults; getattr keeps the batcher
# working with the minimal settings doubles used by existing tests.
DEFAULT_TOOL_EVENT_BATCH_SIZE = 20
DEFAULT_TOOL_EVENT_FLUSH_INTERVAL_MS = 500
DEFAULT_TOOL_EVENT_BUFFER_MAX = 200


def _tool_event_batch_config() -> tuple[int, float, int]:
    settings = get_settings()

    def _positive_int(name: str, default: int) -> int:
        try:
            return int(getattr(settings, name, default) or default)
        except (TypeError, ValueError):
            return default

    batch_size = max(1, _positive_int("tool_event_batch_size", DEFAULT_TOOL_EVENT_BATCH_SIZE))
    interval_ms = max(
        10, _positive_int("tool_event_flush_interval_ms", DEFAULT_TOOL_EVENT_FLUSH_INTERVAL_MS)
    )
    buffer_max = max(1, _positive_int("tool_event_buffer_max", DEFAULT_TOOL_EVENT_BUFFER_MAX))
    return batch_size, interval_ms / 1000.0, buffer_max


class _ToolEventBatcher:
    """Bounded, fail-open batching for the tool_events audit trail.

    Rows are written by ``flush`` at ``batch_size`` rows or every
    ``flush_interval`` seconds, whichever comes first. The queue is bounded by
    ``buffer_max``; overflow drops the oldest rows and counts them. Every
    database error is swallowed and logged: telemetry must never break a call.
    """

    __slots__ = (
        "batch_size",
        "flush_interval",
        "max_buffer",
        "queue",
        "flushed",
        "dropped",
        "batches",
        "failures",
        "_timer",
        "_flush_lock",
        "_overflow_logged",
    )

    def __init__(self, batch_size: int, flush_interval: float, max_buffer: int) -> None:
        self.batch_size = batch_size
        self.flush_interval = flush_interval
        self.max_buffer = max_buffer
        self.queue: deque[tuple] = deque()
        self.flushed = 0
        self.dropped = 0
        self.batches = 0
        self.failures = 0
        self._timer: asyncio.Task[None] | None = None
        self._flush_lock = asyncio.Lock()
        self._overflow_logged = False

    def stats(self) -> ToolEventBatchStats:
        return ToolEventBatchStats(
            queued=len(self.queue),
            flushed=self.flushed,
            dropped=self.dropped,
            batches=self.batches,
            failures=self.failures,
        )

    async def enqueue(self, row: tuple) -> None:
        while len(self.queue) >= self.max_buffer:
            self.queue.popleft()
            self.dropped += 1
            if not self._overflow_logged:
                logger.warning(
                    "tool_events buffer full (%d rows); dropping oldest events",
                    self.max_buffer,
                )
                self._overflow_logged = True
        self.queue.append(row)
        if len(self.queue) >= self.batch_size:
            await self.flush()
        else:
            self._ensure_timer()

    def _ensure_timer(self) -> None:
        if self._timer is not None and not self._timer.done():
            return
        try:
            self._timer = asyncio.get_running_loop().create_task(self._flush_after_interval())
        except RuntimeError:  # no running loop: finish_call/manual flush will drain
            self._timer = None

    async def _flush_after_interval(self) -> None:
        task = asyncio.current_task()
        try:
            await asyncio.sleep(self.flush_interval)
            await self.flush()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - fail open
            logger.warning("tool_events timer flush failed", exc_info=True)
        finally:
            if self._timer is task:
                self._timer = None
            if self.queue:
                self._ensure_timer()

    async def flush(self) -> int:
        """Write every queued row. Returns the number written."""
        async with self._flush_lock:
            timer = self._timer
            if timer is not None and timer is not asyncio.current_task() and not timer.done():
                timer.cancel()
            self._timer = None
            if not self.queue:
                return 0

            rows = list(self.queue)
            self.queue.clear()
            pool = await _get_pool()
            if pool is None:
                self.dropped += len(rows)
                return 0
            try:
                await pool.executemany(_TOOL_EVENT_INSERT_SQL, rows)
            except Exception as exc:  # noqa: BLE001 - fail open
                self.failures += 1
                self.dropped += len(rows)
                logger.warning(
                    "tool_events batch flush failed; dropped %d rows: %s",
                    len(rows),
                    exc,
                )
                return 0

            self.flushed += len(rows)
            self.batches += 1
            self._overflow_logged = False
            if self.queue:
                self._ensure_timer()
            return len(rows)


# LiveKit's threaded job executor (used on Windows) runs each job in a new
# thread with its own event loop. asyncpg pools and asyncio locks are bound to
# the loop that created them, so one module-global pool breaks every call after
# the first job's loop closes. Keep one pool/lock per running loop instead; a
# job still gets pooling for all of its telemetry writes.
_LOOP_STATE_ATTR = "_bright_smile_metrics_state"


class _LoopState:
    __slots__ = ("lock", "pool", "tool_events")

    def __init__(self) -> None:
        self.pool: asyncpg.Pool | None = None
        self.lock = asyncio.Lock()
        self.tool_events = _ToolEventBatcher(*_tool_event_batch_config())


_loop_refs: list[weakref.ReferenceType[asyncio.AbstractEventLoop]] = []
_registry_lock = threading.Lock()
_disabled = False


def _terminate_pool(pool: asyncpg.Pool | None) -> None:
    if pool is None:
        return
    try:
        # terminate() is synchronous and tolerates a loop that already closed.
        pool.terminate()
    except Exception:  # noqa: BLE001 - cleanup must never break a call
        logger.debug("metrics pool cleanup failed", exc_info=True)


def _prune_closed_loops_locked() -> None:
    """Drop pools whose event loop has closed. Caller holds _registry_lock."""
    live: list[weakref.ReferenceType[asyncio.AbstractEventLoop]] = []
    for ref in _loop_refs:
        loop = ref()
        if loop is None:
            continue
        if not loop.is_closed():
            live.append(ref)
            continue
        state = getattr(loop, _LOOP_STATE_ATTR, None)
        if state is not None:
            if state.tool_events.queue:
                logger.warning(
                    "metrics: dropping %d unflushed tool_events from a closed loop",
                    len(state.tool_events.queue),
                )
            _terminate_pool(state.pool)
            state.pool = None
            with contextlib.suppress(AttributeError):
                delattr(loop, _LOOP_STATE_ATTR)
    _loop_refs[:] = live


def _current_loop_state() -> _LoopState:
    loop = asyncio.get_running_loop()
    state = getattr(loop, _LOOP_STATE_ATTR, None)
    if state is not None:
        return state
    with _registry_lock:
        state = getattr(loop, _LOOP_STATE_ATTR, None)
        if state is None:
            _prune_closed_loops_locked()
            state = _LoopState()
            setattr(loop, _LOOP_STATE_ATTR, state)
            _loop_refs.append(weakref.ref(loop))
        return state


async def _get_pool() -> asyncpg.Pool | None:
    global _disabled
    settings = get_settings()
    if not settings.metrics_enabled or _disabled:
        return None
    state = _current_loop_state()
    if state.pool is not None:
        return state.pool
    async with state.lock:
        if state.pool is not None:
            return state.pool
        try:
            state.pool = await asyncpg.create_pool(
                settings.asyncpg_dsn,
                min_size=0,
                max_size=4,
                command_timeout=5,
            )
        except Exception as exc:  # noqa: BLE001 - fail open
            _disabled = True
            logger.warning("metrics disabled: %s", exc)
            return None
    return state.pool


def summarize_usage(usage: AgentSessionUsage, settings: Settings) -> CallUsage:
    models = usage.model_usage
    stt_seconds = sum(model.audio_duration for model in models if isinstance(model, STTModelUsage))
    tts_chars = sum(model.characters_count for model in models if isinstance(model, TTSModelUsage))
    tokens_in = sum(model.input_tokens for model in models if isinstance(model, LLMModelUsage))
    tokens_out = sum(model.output_tokens for model in models if isinstance(model, LLMModelUsage))
    cached = min(tokens_in, sum(model.input_cached_tokens for model in models if isinstance(model, LLMModelUsage)))
    llm_cost = 0.0
    if settings.llm_provider_name == "sarvam":
        llm_cost = (
            (tokens_in - cached) * SARVAM_INR_PER_1M_INPUT
            + cached * SARVAM_INR_PER_1M_CACHED
            + tokens_out * SARVAM_INR_PER_1M_OUTPUT
        ) / 1_000_000
    elif settings.llm_provider_name == "google":
        llm_cost = (tokens_in * GEMINI_INR_PER_1M_INPUT + tokens_out * GEMINI_INR_PER_1M_OUTPUT) / 1_000_000
    tts_rate = 0.003 if settings.sarvam_tts_model == "bulbul:v3" else TTS_INR_PER_CHAR
    return CallUsage(
        stt_audio_ms=round(stt_seconds * 1000),
        llm_input_tokens=tokens_in,
        llm_cached_input_tokens=cached,
        llm_output_tokens=tokens_out,
        tts_chars=tts_chars,
        cost_inr=stt_seconds / 60 * STT_INR_PER_MINUTE + tts_chars * tts_rate + llm_cost,
    )


async def start_call(call_id: str, room_name: str | None = None) -> None:
    pool = await _get_pool()
    if pool is None:
        return
    try:
        await pool.execute(
            """
            INSERT INTO calls (id, room_name, outcome)
            VALUES ($1, $2, 'in_progress')
            ON CONFLICT (id) DO NOTHING
            """,
            call_id,
            room_name,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("start_call failed: %s", exc)


def _milliseconds(seconds: float | None) -> int | None:
    return round(seconds * 1000) if seconds is not None and seconds >= 0 else None


async def record_turns(call_id: str, items: list) -> None:
    pool = await _get_pool()
    if pool is None:
        return
    rows = []
    for index, item in enumerate(items, 1):
        if not isinstance(item, ChatMessage) or item.role not in {"user", "assistant"}:
            continue
        report = item.metrics
        rows.append((
            call_id, index, "agent" if item.role == "assistant" else "user",
            redact_text((item.text_content or "").strip()),
            _milliseconds(report.get("transcription_delay")),
            _milliseconds(report.get("llm_node_ttft")),
            _milliseconds(report.get("tts_node_ttfb")),
            _milliseconds(report.get("e2e_latency")),
        ))
    try:
        await pool.executemany(
            """
            INSERT INTO turns (
                call_id, turn_index, role, text, stt_final_ms, llm_ttft_ms,
                tts_ttfb_ms, e2e_latency_ms
            ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8)
            ON CONFLICT (call_id, turn_index, role) DO NOTHING
            """,
            rows,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("record_turns failed: %s", exc)


async def record_tool_event(
    call_id: str,
    tool_name: str,
    args: dict[str, Any],
    result: Any,
    status: str,
    latency_ms: int,
) -> None:
    # This buffer only ever holds the tool_events audit row. Bookings, identity,
    # and handoff writes are never queued here: they have already completed
    # synchronously before telemetry is recorded.
    pool = await _get_pool()
    if pool is None:
        return
    try:
        row = (
            call_id,
            tool_name,
            json.dumps(redact_tool_args(tool_name, args), default=str),
            json.dumps(redact_tool_result(tool_name, result), default=str),
            status,
            latency_ms,
        )
    except (TypeError, ValueError) as exc:  # noqa: BLE001 - fail open
        logger.warning("record_tool_event serialization failed: %s", exc)
        return
    try:
        await _current_loop_state().tool_events.enqueue(row)
    except Exception as exc:  # noqa: BLE001 - fail open
        logger.warning("record_tool_event failed: %s", exc)


async def flush_tool_events() -> int:
    """Flush buffered tool_events for the current event loop.

    Called on call end (`finish_call`) and by the MCP server's shutdown
    lifespan. Returns the number of rows written.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return 0
    state = getattr(loop, _LOOP_STATE_ATTR, None)
    if state is None:
        return 0
    try:
        return await state.tool_events.flush()
    except Exception as exc:  # noqa: BLE001 - fail open
        logger.warning("flush_tool_events failed: %s", exc)
        return 0


def tool_event_batch_stats() -> ToolEventBatchStats:
    """Current batcher counters for logging and health checks."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return ToolEventBatchStats(queued=0, flushed=0, dropped=0, batches=0)
    state = getattr(loop, _LOOP_STATE_ATTR, None)
    if state is None:
        return ToolEventBatchStats(queued=0, flushed=0, dropped=0, batches=0)
    return state.tool_events.stats()


async def mark_resolved(call_id: str) -> None:
    await _update_call(call_id, "resolved")


async def mark_transferred(call_id: str) -> None:
    await _update_call(call_id, "transferred")


async def _update_call(call_id: str, outcome: str) -> None:
    pool = await _get_pool()
    if pool is None:
        return
    try:
        if outcome == "resolved":
            await pool.execute(
                "UPDATE calls SET resolved = true, outcome = 'resolved' WHERE id = $1",
                call_id,
            )
        else:
            await pool.execute(
                "UPDATE calls SET transferred = true, outcome = 'transferred' WHERE id = $1",
                call_id,
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("mark_%s failed: %s", outcome, exc)


async def finish_call(call_id: str, usage: CallUsage | None = None) -> None:
    # Flush before the calls row is finalized so a slow database still gets one
    # best-effort drain at the end of the call.
    stats = tool_event_batch_stats()
    if stats.queued or stats.dropped or stats.failures:
        logger.info("tool_events before call end: %s", stats)
    await flush_tool_events()
    pool = await _get_pool()
    if pool is None:
        return
    try:
        await pool.execute(
            """
            UPDATE calls
            SET ended_at = now(),
                outcome = CASE
                    WHEN resolved THEN 'resolved'
                    WHEN transferred THEN 'transferred'
                    WHEN ended_at IS NULL THEN 'abandoned'
                    ELSE outcome
                END,
                cost_inr = COALESCE($2, cost_inr),
                stt_audio_ms = COALESCE($3, stt_audio_ms),
                llm_input_tokens = COALESCE($4, llm_input_tokens),
                llm_cached_input_tokens = COALESCE($5, llm_cached_input_tokens),
                llm_output_tokens = COALESCE($6, llm_output_tokens),
                tts_chars = COALESCE($7, tts_chars)
            WHERE id = $1
            """,
            call_id,
            usage.cost_inr if usage else None,
            usage.stt_audio_ms if usage else None,
            usage.llm_input_tokens if usage else None,
            usage.llm_cached_input_tokens if usage else None,
            usage.llm_output_tokens if usage else None,
            usage.tts_chars if usage else None,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("finish_call failed: %s", exc)
