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
from typing import Any

import asyncpg

from .config import get_settings

logger = logging.getLogger("agent.metrics")

# INR prices mirror db/migrations/0002_agent.sql. Update both together.
STT_INR_PER_MINUTE = 0.49
TTS_INR_PER_CHAR = 0.002
GEMINI_INR_PER_1M_INPUT = 63.0
GEMINI_INR_PER_1M_OUTPUT = 315.0

# LiveKit's threaded job executor (used on Windows) runs each job in a new
# thread with its own event loop. asyncpg pools and asyncio locks are bound to
# the loop that created them, so one module-global pool breaks every call after
# the first job's loop closes. Keep one pool/lock per running loop instead; a
# job still gets pooling for all of its telemetry writes.
_LOOP_STATE_ATTR = "_bright_smile_metrics_state"


class _LoopState:
    __slots__ = ("lock", "pool")

    def __init__(self) -> None:
        self.pool: asyncpg.Pool | None = None
        self.lock = asyncio.Lock()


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


def estimate_cost(
    *,
    stt_seconds: float = 0,
    tts_chars: int = 0,
    tokens_in: int = 0,
    tokens_out: int = 0,
) -> float:
    return (
        (stt_seconds / 60.0) * STT_INR_PER_MINUTE
        + tts_chars * TTS_INR_PER_CHAR
        + tokens_in * GEMINI_INR_PER_1M_INPUT / 1_000_000
        + tokens_out * GEMINI_INR_PER_1M_OUTPUT / 1_000_000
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


async def record_turn(
    call_id: str,
    *,
    turn_index: int,
    role: str,
    text: str = "",
    stt_final_ms: int | None = None,
    llm_ttft_ms: int | None = None,
    llm_total_ms: int | None = None,
    tts_ttfb_ms: int | None = None,
    audio_ms: int | None = None,
    tokens_in: int | None = None,
    tokens_out: int | None = None,
    chars_spoken: int | None = None,
) -> None:
    pool = await _get_pool()
    if pool is None:
        return
    cost = estimate_cost(
        stt_seconds=(stt_final_ms or 0) / 1000.0,
        tts_chars=chars_spoken or 0,
        tokens_in=tokens_in or 0,
        tokens_out=tokens_out or 0,
    )
    try:
        await pool.execute(
            """
            INSERT INTO turns (
                call_id, turn_index, role, text, stt_final_ms, llm_ttft_ms,
                llm_total_ms, tts_ttfb_ms, audio_ms, tokens_in, tokens_out,
                chars_spoken, cost_inr
            ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)
            ON CONFLICT (call_id, turn_index, role) DO NOTHING
            """,
            call_id,
            turn_index,
            role,
            text,
            stt_final_ms,
            llm_ttft_ms,
            llm_total_ms,
            tts_ttfb_ms,
            audio_ms,
            tokens_in,
            tokens_out,
            chars_spoken,
            cost,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("record_turn failed: %s", exc)


async def record_tool_event(
    call_id: str,
    tool_name: str,
    args: dict[str, Any],
    result: Any,
    status: str,
    latency_ms: int,
) -> None:
    pool = await _get_pool()
    if pool is None:
        return
    try:
        await pool.execute(
            """
            INSERT INTO tool_events (call_id, tool_name, args, result, status, latency_ms)
            VALUES ($1,$2,$3::jsonb,$4::jsonb,$5,$6)
            """,
            call_id,
            tool_name,
            json.dumps(args, default=str),
            json.dumps(result, default=str),
            status,
            latency_ms,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("record_tool_event failed: %s", exc)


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


async def finish_call(call_id: str) -> None:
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
                cost_inr = COALESCE(
                    (SELECT SUM(cost_inr) FROM turns WHERE call_id = $1), 0
                )
            WHERE id = $1
            """,
            call_id,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("finish_call failed: %s", exc)
