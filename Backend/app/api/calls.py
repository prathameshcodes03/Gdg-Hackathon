"""Read-only call telemetry for the staff console.

The agent worker owns and writes ``calls`` / ``turns`` / ``tool_events`` in the
shared Neon database (``db/migrations/0002_agent.sql``). The dashboard reads
them through these endpoints; the backend never writes agent telemetry.

If the agent schema has not been applied, the endpoints fail soft with
``available: false`` rather than breaking the staff console.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.cache import cached, make_cache_key
from app.core.config import get_settings
from app.core.database import get_db
from app.core.dependencies import require_role
from app.core.exceptions import NotFoundError
from app.core.security import enforce_staff_rate_limit
from app.models.user import User

logger = logging.getLogger("app.calls")

router = APIRouter(
    prefix="/api",
    tags=["Call telemetry"],
    dependencies=[Depends(enforce_staff_rate_limit)],
)
_STAFF = ("DOCTOR", "ADMIN")

_CALL_COLUMNS = (
    "id, room_name, started_at, ended_at, outcome, resolved, transferred, "
    "cost_inr, summary"
)


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _duration_seconds(started: Any, ended: Any) -> int | None:
    if started is None:
        return None
    from datetime import datetime, timezone

    effective_end = ended or datetime.now(timezone.utc)
    try:
        return max(0, int((effective_end - started).total_seconds()))
    except TypeError:
        return None


def _serialize_call(row: Any) -> dict[str, Any]:
    seconds = _duration_seconds(row.started_at, row.ended_at)
    return {
        "id": row.id,
        "call_id": row.id,
        "room_name": row.room_name or row.id,
        "room": row.room_name or row.id,
        "started_at": _iso(row.started_at),
        "ended_at": _iso(row.ended_at),
        "created_at": _iso(row.started_at),
        "outcome": row.outcome,
        "resolved": bool(row.resolved),
        "transferred": bool(row.transferred),
        "cost_inr": float(row.cost_inr or 0),
        "summary": row.summary,
        "duration_seconds": seconds,
        "duration_minutes": round(seconds / 60, 1) if seconds is not None else None,
        "patient_id": None,
        "active": row.ended_at is None,
    }


def _agent_tables_present(db: Session) -> bool:
    try:
        return db.execute(text("SELECT to_regclass('calls')")).scalar() is not None
    except SQLAlchemyError:
        db.rollback()
        return False


@router.get("/calls")
def list_calls(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _staff: User = Depends(require_role(*_STAFF)),
) -> dict[str, Any]:
    if not _agent_tables_present(db):
        return {"available": False, "calls": [], "count": 0}
    try:
        rows = db.execute(
            text(
                f"SELECT {_CALL_COLUMNS} FROM calls "
                "ORDER BY started_at DESC LIMIT :limit OFFSET :offset"
            ),
            {"limit": limit, "offset": offset},
        ).mappings().all()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("calls read unavailable: %s", type(exc).__name__)
        return {"available": False, "calls": [], "count": 0}
    calls = [_serialize_call(row) for row in rows]
    return {"available": True, "calls": calls, "count": len(calls)}


@router.get("/calls/{call_id}")
def get_call(
    call_id: str,
    db: Session = Depends(get_db),
    _staff: User = Depends(require_role(*_STAFF)),
) -> dict[str, Any]:
    if not _agent_tables_present(db):
        raise NotFoundError("Call records are not available yet.")
    try:
        call = db.execute(
            text(f"SELECT {_CALL_COLUMNS} FROM calls WHERE id = :call_id"),
            {"call_id": call_id},
        ).mappings().first()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("call detail unavailable: %s", type(exc).__name__)
        raise NotFoundError("Call records are not available yet.") from exc
    if call is None:
        raise NotFoundError("Call record not found.")

    turns: list[dict[str, Any]] = []
    handoffs: list[dict[str, Any]] = []
    try:
        turn_rows = db.execute(
            text(
                "SELECT role, text, created_at, stt_final_ms, llm_ttft_ms, "
                "llm_total_ms, tts_ttfb_ms, tokens_in, tokens_out, cost_inr "
                "FROM turns WHERE call_id = :call_id ORDER BY turn_index, id"
            ),
            {"call_id": call_id},
        ).mappings().all()
        turns = [
            {
                "role": row.role,
                "text": row.text or "",
                "created_at": _iso(row.created_at),
                "stt_final_ms": row.stt_final_ms,
                "llm_ttft_ms": row.llm_ttft_ms,
                "llm_total_ms": row.llm_total_ms,
                "tts_ttfb_ms": row.tts_ttfb_ms,
                "tokens_in": row.tokens_in,
                "tokens_out": row.tokens_out,
                "cost_inr": float(row.cost_inr or 0),
            }
            for row in turn_rows
        ]
        handoff_rows = db.execute(
            text(
                "SELECT id, reason, summary, status, created_at "
                "FROM handoff_tickets WHERE call_id = :call_id "
                "ORDER BY created_at DESC"
            ),
            {"call_id": call_id},
        ).mappings().all()
        handoffs = [
            {
                "id": str(row.id),
                "reason": row.reason,
                "summary": row.summary,
                "status": row.status,
                "created_at": _iso(row.created_at),
            }
            for row in handoff_rows
        ]
    except SQLAlchemyError as exc:
        # The call row exists, so still return it; the related tables are
        # best-effort.
        db.rollback()
        logger.warning("call relations unavailable: %s", type(exc).__name__)
        turns = []
        handoffs = []

    transcript = [
        {
            "id": f"turn-{index}",
            "speaker": "caller" if turn["role"] == "user" else turn["role"],
            "text": turn["text"],
            "time": turn["created_at"],
            "final": True,
        }
        for index, turn in enumerate(turns)
        if turn["text"]
    ]

    return {
        "available": True,
        "call": _serialize_call(call),
        "turns": turns,
        "transcript": transcript,
        "handoffs": handoffs,
    }


@router.get("/analytics/summary")
def analytics_summary(
    db: Session = Depends(get_db),
    _staff: User = Depends(require_role(*_STAFF)),
) -> dict[str, Any]:
    settings = get_settings()
    return cached(
        make_cache_key("analytics", resource="summary"),
        settings.cache_ttl_analytics_seconds,
        lambda: _build_analytics_summary(db),
    )


def _build_analytics_summary(db: Session) -> dict[str, Any]:
    if not _agent_tables_present(db):
        return _empty_analytics()

    try:
        totals = db.execute(
            text(
                "WITH call_usage AS ("
                "SELECT *, ended_at IS NOT NULL AND stt_audio_ms IS NOT NULL AS measured "
                "FROM calls) "
                "SELECT "
                "COUNT(*)::int AS total_calls, "
                "COUNT(*) FILTER (WHERE resolved)::int AS resolved_calls, "
                "COUNT(*) FILTER (WHERE transferred)::int AS transferred_calls, "
                "COUNT(*) FILTER (WHERE outcome = 'failed')::int AS failed_calls, "
                "COUNT(*) FILTER (WHERE outcome = 'abandoned')::int AS abandoned_calls, "
                "COUNT(*) FILTER (WHERE ended_at IS NULL)::int AS active_calls, "
                "COUNT(*) FILTER (WHERE ended_at IS NOT NULL)::int AS ended_calls, "
                "COUNT(*) FILTER (WHERE measured)::int AS measured_calls, "
                "COUNT(*) FILTER (WHERE measured AND resolved)::int "
                "  AS measured_resolved_calls, "
                "COALESCE(SUM(cost_inr), 0)::float AS total_cost_inr, "
                "COALESCE(SUM(cost_inr) FILTER (WHERE measured), 0)::float "
                "  AS measured_cost_inr, "
                "COALESCE(AVG(EXTRACT(EPOCH FROM "
                "  (COALESCE(ended_at, now()) - started_at))), 0)::float "
                "  AS avg_duration_seconds "
                "FROM call_usage"
            )
        ).mappings().one()
        # End-to-end latency is measured by the worker on turns.e2e_latency_ms.
        # Do not derive it from TTFT + TTFB: those stage timings omit STT final,
        # network, and scheduling gaps.
        latency = db.execute(
            text(
                "SELECT "
                "AVG(stt_final_ms)::float AS avg_stt_ms, "
                "AVG(llm_ttft_ms)::float AS avg_llm_ttft_ms, "
                "AVG(llm_total_ms)::float AS avg_llm_total_ms, "
                "AVG(tts_ttfb_ms)::float AS avg_tts_ttfb_ms, "
                "AVG(e2e_latency_ms)::float AS avg_e2e_ms, "
                "PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY e2e_latency_ms)::float "
                "  AS p95_e2e_ms, "
                "COUNT(e2e_latency_ms)::int AS measured_latency_turns "
                "FROM turns"
            )
        ).mappings().one()
        outcome_rows = db.execute(
            text(
                "SELECT outcome, COUNT(*)::int AS count FROM calls "
                "GROUP BY outcome ORDER BY count DESC"
            )
        ).mappings().all()
        recent_rows = db.execute(
            text(
                f"SELECT {_CALL_COLUMNS} FROM calls "
                "ORDER BY started_at DESC LIMIT 5"
            )
        ).mappings().all()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("analytics read unavailable: %s", type(exc).__name__)
        return _empty_analytics()

    total = int(totals.total_calls or 0)
    resolved = int(totals.resolved_calls or 0)
    total_cost = float(totals.total_cost_inr or 0)
    measured_calls = int(totals.measured_calls or 0)
    measured_resolved = int(totals.measured_resolved_calls or 0)
    measured_cost = float(totals.measured_cost_inr or 0)
    return {
        "available": True,
        "total_calls": total,
        "ended_calls": int(totals.ended_calls or 0),
        "measured_calls": measured_calls,
        "resolved_calls": resolved,
        "transferred_calls": int(totals.transferred_calls or 0),
        "failed_calls": int(totals.failed_calls or 0),
        "abandoned_calls": int(totals.abandoned_calls or 0),
        "active_calls": int(totals.active_calls or 0),
        "resolution_rate": round((resolved / total) * 100, 1) if total else None,
        "total_cost_inr": round(total_cost, 2),
        "measured_cost_inr": round(measured_cost, 2),
        # Only include ended calls with a provider usage report.
        "avg_cost_per_measured_call_inr": (
            round(measured_cost / measured_calls, 2) if measured_calls else None
        ),
        "cost_per_resolved_call_inr": (
            round(measured_cost / measured_resolved, 2) if measured_resolved else None
        ),
        "avg_duration_seconds": round(float(totals.avg_duration_seconds or 0), 1),
        "latency": {
            "source": "turns.e2e_latency_ms",
            "measured_turns": int(latency.measured_latency_turns or 0),
            "avg_response_ms": _round_or_none(latency.avg_e2e_ms),
            "p95_response_ms": _round_or_none(latency.p95_e2e_ms),
            "avg_stt_ms": _round_or_none(latency.avg_stt_ms),
            "avg_llm_ttft_ms": _round_or_none(latency.avg_llm_ttft_ms),
            "avg_llm_total_ms": _round_or_none(latency.avg_llm_total_ms),
            "avg_tts_ttfb_ms": _round_or_none(latency.avg_tts_ttfb_ms),
        },
        "outcomes": [
            {"outcome": row.outcome, "count": int(row.count)}
            for row in outcome_rows
        ],
        "recent_calls": [_serialize_call(row) for row in recent_rows],
    }


def _round_or_none(value: Any) -> int | None:
    return int(round(float(value))) if value is not None else None


def _empty_analytics() -> dict[str, Any]:
    return {
        "available": False,
        "total_calls": 0,
        "ended_calls": 0,
        "measured_calls": 0,
        "resolved_calls": 0,
        "transferred_calls": 0,
        "failed_calls": 0,
        "abandoned_calls": 0,
        "active_calls": 0,
        "resolution_rate": None,
        "total_cost_inr": 0,
        "measured_cost_inr": 0,
        "avg_cost_per_measured_call_inr": None,
        "cost_per_resolved_call_inr": None,
        "avg_duration_seconds": 0,
        "latency": {
            "source": "turns.e2e_latency_ms",
            "measured_turns": 0,
            "avg_response_ms": None,
            "p95_response_ms": None,
            "avg_stt_ms": None,
            "avg_llm_ttft_ms": None,
            "avg_llm_total_ms": None,
            "avg_tts_ttfb_ms": None,
        },
        "outcomes": [],
        "recent_calls": [],
    }
