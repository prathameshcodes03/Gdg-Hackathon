"""MCP tool boundary for the agent.

Runs as a stdio subprocess spawned by LiveKit's MCPToolset. Business tools wrap
the FastAPI contract; search_knowledge reads the pgvector KB directly. Every
destructive tool verifies a code-minted confirmation reference before forwarding.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import random
import time
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any

import asyncpg
import httpx
from mcp.server.mcpserver import MCPServer

from agent import metrics
from agent.confirmation import (
    clear_pending_ref,
    confirmation_patient_id,
    confirmation_payload,
    read_pending_ref,
    target_for,
    verify_confirmation_ref,
)

logger = logging.getLogger("agent.mcp_server")

API_BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
# Real FastAPI mounts the agent gateway under /api/agent; the mock serves the
# same contract at the root, so API_PREFIX is configurable (empty for the mock).
API_PREFIX = os.getenv("API_PREFIX", "/api/agent").rstrip("/")
API_TIMEOUT = float(os.getenv("API_TIMEOUT_SECONDS", "8"))
CONFIRMATION_SECRET = os.getenv("CONFIRMATION_SECRET", "dev-change-me")
# Shared transport key for the `/api/agent` gateway. Empty keeps local
# development working; the backend fails closed in production if it is empty.
AGENT_GATEWAY_API_KEY = os.getenv("AGENT_GATEWAY_API_KEY", "").strip()
KB_MATCH_THRESHOLD = float(os.getenv("KB_MATCH_THRESHOLD", "0.55"))
TELEMETRY_CALL_ID = os.getenv("MCP_TELEMETRY_CALL_ID", "")

# One outbound budget per process/loop: a single call may hold at most this
# many concurrent backend/embedding requests, keeping a burst from fanning out
# unbounded. Each call gets its own MCP subprocess, so this is effectively
# per-call.
DEFAULT_OUTBOUND_CONCURRENCY = 4
_OUTBOUND_SEMAPHORE_ATTR = "_bright_smile_mcp_outbound_semaphore"

# Tool retries. Only transient outcomes are retried; a 4xx is final.
HANDOFF_MAX_ATTEMPTS = 3
HANDOFF_RETRY_BASE_SECONDS = float(os.getenv("HANDOFF_RETRY_BASE_SECONDS", "0.25"))

# search_knowledge cache. The TTL is deliberately short: re-ingest clears the
# table, but a short TTL also bounds staleness if that invalidation is missed.
DEFAULT_KB_CACHE_TTL_SECONDS = 900
_KB_CACHE_LOOKUP_SQL = """
SELECT results, expires_at <= now() AS expired
FROM kb_query_cache
WHERE query_hash = $1
"""
_KB_CACHE_UPSERT_SQL = """
INSERT INTO kb_query_cache (query_hash, normalized_query, top_k, results, expires_at)
VALUES ($1, $2, $3, $4::jsonb, now() + ($5::int * interval '1 second'))
ON CONFLICT (query_hash) DO UPDATE SET
    normalized_query = EXCLUDED.normalized_query,
    top_k = EXCLUDED.top_k,
    results = EXCLUDED.results,
    created_at = now(),
    expires_at = EXCLUDED.expires_at
"""
_KB_CACHE_DELETE_SQL = "DELETE FROM kb_query_cache WHERE query_hash = $1"

_KB_CACHE_STATS: dict[str, int] = {
    "hit": 0,
    "miss": 0,
    "expired": 0,
    "write": 0,
    "error": 0,
}


def _outbound_semaphore() -> asyncio.Semaphore:
    """Lazily create the outbound semaphore on the running loop.

    asyncio primitives bind to the loop that created them; keying the semaphore
    by loop keeps the MCP subprocess (one loop) correct and tests that use a
    fresh loop per test isolated from each other.
    """
    loop = asyncio.get_running_loop()
    semaphore = getattr(loop, _OUTBOUND_SEMAPHORE_ATTR, None)
    if semaphore is None:
        try:
            limit = max(
                1,
                int(
                    os.getenv(
                        "MCP_OUTBOUND_CONCURRENCY",
                        str(DEFAULT_OUTBOUND_CONCURRENCY),
                    )
                ),
            )
        except ValueError:
            limit = DEFAULT_OUTBOUND_CONCURRENCY
        semaphore = asyncio.Semaphore(limit)
        setattr(loop, _OUTBOUND_SEMAPHORE_ATTR, semaphore)
    return semaphore


@asynccontextmanager
async def _metrics_lifespan(_server: Any):
    # The MCP subprocess owns the tool_events buffer, so its shutdown is the
    # last chance to persist rows that have not reached the batch/time trigger.
    try:
        yield None
    finally:
        try:
            flushed = await metrics.flush_tool_events()
            logger.info(
                "mcp shutdown: flushed %d pending tool_events; %s",
                flushed,
                metrics.tool_event_batch_stats(),
            )
        except Exception:  # noqa: BLE001 - shutdown must not crash
            logger.warning("mcp shutdown telemetry flush failed", exc_info=True)


mcp = MCPServer("bright-smile-tools", lifespan=_metrics_lifespan)

_pool: asyncpg.Pool | None = None


# ── Plumbing ───────────────────────────────────────────────────────
_CALL_ID = os.environ.get("MCP_TELEMETRY_CALL_ID", "").strip()


async def _call(
    method: str,
    path: str,
    *,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    request_headers = dict(headers or {})
    # The backend's agent limiter keys on this header; include it on reads and
    # writes so calls do not collapse into the shared per-IP bucket.
    if _CALL_ID and "X-Call-Id" not in request_headers:
        request_headers["X-Call-Id"] = _CALL_ID
    if AGENT_GATEWAY_API_KEY and "X-Agent-Api-Key" not in request_headers:
        request_headers["X-Agent-Api-Key"] = AGENT_GATEWAY_API_KEY
    try:
        async with _outbound_semaphore():
            async with httpx.AsyncClient(timeout=API_TIMEOUT) as client:
                response = await client.request(
                    method,
                    f"{API_BASE_URL}{API_PREFIX}{path}",
                    json=json_body,
                    headers=request_headers,
                    params=params,
                )
    except httpx.TimeoutException:
        return {"ok": False, "status": 0, "error": "timeout: the backend did not respond"}
    except httpx.HTTPError as exc:
        return {"ok": False, "status": 0, "error": f"connection error: {exc}"}

    try:
        payload: Any = response.json()
    except ValueError:
        payload = {"raw": response.text}

    if response.status_code >= 400:
        detail = None
        if isinstance(payload, dict):
            # Real backend envelope: {"error": {"code", "message", "details"}}
            error = payload.get("error")
            if isinstance(error, dict):
                detail = error.get("message") or error
            else:
                detail = payload.get("detail")
        return {"ok": False, "status": response.status_code, "error": detail or payload}
    return {"ok": True, "status": response.status_code, "data": payload}


def _is_transient_failure(result: dict[str, Any]) -> bool:
    """Timeout/connection failures, 429, and 5xx are worth retrying."""
    status = result.get("status")
    if status == 0:  # timeout or connection error, never an HTTP response
        return True
    if isinstance(status, int):
        return status == 429 or 500 <= status < 600
    return False


async def _call_with_retry(
    method: str,
    path: str,
    *,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    max_attempts: int | None = None,
    base_delay: float | None = None,
) -> dict[str, Any]:
    """Retry only transient failures, with exponential backoff and jitter.

    The final result (success or the last structured error) is always returned;
    after exhaustion the caller keeps its existing phone-number fallback.
    """
    attempts = max(1, HANDOFF_MAX_ATTEMPTS if max_attempts is None else max_attempts)
    if base_delay is None:
        base_delay = HANDOFF_RETRY_BASE_SECONDS
    result: dict[str, Any] = {
        "ok": False,
        "status": 0,
        "error": "no attempt was made",
    }
    for attempt in range(1, attempts + 1):
        result = await _call(
            method,
            path,
            json_body=json_body,
            headers=headers,
            params=params,
        )
        if result.get("ok") or not _is_transient_failure(result) or attempt == attempts:
            return result
        delay = base_delay * (2 ** (attempt - 1))
        delay += random.uniform(0, delay * 0.25)
        logger.warning(
            "%s %s attempt %d/%d failed transiently (%s); retrying in %.2fs",
            method,
            path,
            attempt,
            attempts,
            result.get("error"),
            delay,
        )
        await asyncio.sleep(delay)
    return result


async def _record(
    call_id: str,
    tool_name: str,
    args: dict[str, Any],
    result: dict[str, Any],
    started: float,
) -> None:
    # The voice agent starts a separate subprocess for each call. Attribute tool
    # events to that call even when the model omits its optional call_id argument.
    call_id = TELEMETRY_CALL_ID or call_id
    if not call_id:
        return
    if result.get("ok"):
        status = "ok"
    elif "timeout" in str(result.get("error", "")).lower():
        status = "timeout"
    else:
        status = "error"
    await metrics.record_tool_event(
        call_id,
        tool_name,
        args,
        result,
        status,
        int((time.perf_counter() - started) * 1000),
    )


def _canon(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _clean_confirmation_ref(value: str) -> str:
    """Undo the copy damage a spoken-model tool call tends to add.

    The reference is an opaque bearer token echoed by the LLM. It arrives with
    quotes, backticks, whitespace, or a sentence-ending period often enough to
    matter; none of those characters occur at the end of a valid reference.
    """
    ref = (value or "").strip()
    ref = ref.strip("\"'`").strip()
    return ref.rstrip(".,;:!?")


def _call_id(value: str) -> str:
    """The subprocess is per-call, so its env call id is authoritative."""
    return TELEMETRY_CALL_ID or (value or "").strip()


def _target_dict(value: Any) -> dict[str, str] | None:
    if not isinstance(value, dict):
        return None
    return {str(key): _canon(item) for key, item in value.items()}


def _confirmation_error(
    confirmation_ref: str,
    call_id: str,
    action: str,
    target: dict[str, str],
) -> dict[str, Any] | None:
    # Require a signed patient binding, then verify the exact action + target.
    # The backend gateway re-checks the patient id against the identity token.
    patient_id = confirmation_patient_id(
        ref=confirmation_ref, secret=CONFIRMATION_SECRET
    )
    valid = bool(patient_id) and verify_confirmation_ref(
        ref=confirmation_ref,
        call_id=call_id,
        action=action,
        patient_id=patient_id,
        target=target,
        secret=CONFIRMATION_SECRET,
    )
    if valid:
        return None
    reason = _confirmation_failure_reason(confirmation_ref, call_id, action, target)
    # Never log the reference itself: it is a bearer capability. The reason and
    # the non-secret target are enough to diagnose a mismatch.
    logger.warning(
        "confirmation denied | reason=%s call=%s action=%s ref_len=%d target=%s",
        reason,
        call_id,
        action,
        len(confirmation_ref or ""),
        target,
    )
    return {
        "ok": False,
        "status": 403,
        "reason": reason,
        "error": (
            "caller confirmation missing, expired, or not bound to this exact "
            "patient/action/target. Do not claim success. Re-arm with "
            "prepare_action and ask again."
        ),
    }


def _confirmation_failure_reason(
    confirmation_ref: str,
    call_id: str,
    action: str,
    target: dict[str, str],
) -> str:
    payload = confirmation_payload(confirmation_ref, CONFIRMATION_SECRET)
    if payload is None:
        return "signature"
    if not _canon(payload.get("patient_id")):
        return "patient_binding"
    if payload.get("call_id") != call_id:
        return "call_id"
    if payload.get("action") != action:
        return "action"
    if _target_dict(payload.get("target")) != _target_dict(target):
        return "target"
    try:
        not_expired = int(payload.get("exp", 0)) >= int(time.time())
    except (TypeError, ValueError):
        return "expiry"
    if not not_expired:
        return "expired"
    if not _canon(payload.get("jti")):
        return "grant"
    return "signature"


def _auth_headers(verification_token: str, call_id: str, confirmation_ref: str = "") -> dict[str, str]:
    headers = {
        "X-Verification-Token": verification_token,
        "X-Call-Id": call_id,
    }
    if confirmation_ref:
        headers["X-Confirmation-Ref"] = confirmation_ref
    return headers


async def _get_pool() -> asyncpg.Pool | None:
    global _pool
    dsn = os.getenv("DATABASE_URL", "").replace("postgresql+psycopg://", "postgresql://", 1)
    if not dsn:
        return None
    if _pool is None:
        _pool = await asyncpg.create_pool(dsn, min_size=0, max_size=2, command_timeout=5)
    return _pool


async def _embed(text: str) -> list[float] | None:
    api_key = os.getenv("GOOGLE_API_KEY", "")
    if not api_key:
        return None
    model = os.getenv("EMBEDDING_MODEL", "gemini-embedding-001")
    dim = int(os.getenv("EMBEDDING_DIM", "768"))
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:embedContent"
    try:
        async with _outbound_semaphore():
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.post(
                    url,
                    headers={"x-goog-api-key": api_key},
                    json={
                        "model": f"models/{model}",
                        "content": {"parts": [{"text": text}]},
                        "outputDimensionality": dim,
                    },
                )
    except httpx.HTTPError:
        return None
    if response.status_code >= 400:
        return None
    return response.json().get("embedding", {}).get("values")


# ── KB query cache ─────────────────────────────────────────────────
def _normalize_query(query: str) -> str:
    """Lowercase and collapse whitespace so cosmetic differences share a row."""
    return " ".join(query.lower().split())


def _kb_cache_ttl_seconds() -> int:
    raw = os.getenv("KB_CACHE_TTL_SECONDS", str(DEFAULT_KB_CACHE_TTL_SECONDS))
    try:
        return max(1, int(float(raw)))
    except (TypeError, ValueError):
        return DEFAULT_KB_CACHE_TTL_SECONDS


def _kb_query_key(normalized_query: str, top_k: int) -> str:
    """Hash everything that makes a cached result set reusable.

    The KB/embedding version is part of the key as a second line of defence;
    re-ingest deletes every row, so bumping it is not required in normal use.
    """
    payload = "\x1f".join(
        (
            normalized_query,
            str(top_k),
            os.getenv("KB_INDEX_VERSION", "1"),
            os.getenv("EMBEDDING_MODEL", "gemini-embedding-001"),
            os.getenv("EMBEDDING_DIM", "768"),
        )
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _decode_cached_results(raw: Any) -> list[dict[str, Any]] | None:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, list):
        return None
    return raw


async def _kb_cache_lookup(pool: asyncpg.Pool, query_hash: str) -> list[dict[str, Any]] | None:
    row = await pool.fetchrow(_KB_CACHE_LOOKUP_SQL, query_hash)
    if row is None:
        _KB_CACHE_STATS["miss"] += 1
        return None
    if row["expired"]:
        _KB_CACHE_STATS["expired"] += 1
        _KB_CACHE_STATS["miss"] += 1
        try:
            await pool.execute(_KB_CACHE_DELETE_SQL, query_hash)
        except Exception:  # noqa: BLE001 - expiry cleanup is best effort
            logger.debug("kb cache expiry cleanup failed", exc_info=True)
        return None
    results = _decode_cached_results(row["results"])
    if results is None:
        _KB_CACHE_STATS["miss"] += 1
        return None
    _KB_CACHE_STATS["hit"] += 1
    return results


async def _kb_cache_store(
    pool: asyncpg.Pool,
    query_hash: str,
    normalized_query: str,
    top_k: int,
    results: list[dict[str, Any]],
) -> None:
    await pool.execute(
        _KB_CACHE_UPSERT_SQL,
        query_hash,
        normalized_query,
        top_k,
        json.dumps(results),
        _kb_cache_ttl_seconds(),
    )
    _KB_CACHE_STATS["write"] += 1


def kb_cache_stats() -> dict[str, int]:
    """Hit/miss/expired/write/error counters for health and logs."""
    return dict(_KB_CACHE_STATS)


# ── Read tools ─────────────────────────────────────────────────────
@mcp.tool()
async def get_business_info() -> dict[str, Any]:
    """Get the clinic profile: address, phone, hours, services, and policies."""
    return await _call("GET", "/business")


@mcp.tool()
async def get_services() -> dict[str, Any]:
    """List bookable services with duration and price."""
    return await _call("GET", "/services")


@mcp.tool()
async def get_availability(
    service_id: str,
    date_from: str = "",
    date_to: str = "",
) -> dict[str, Any]:
    """List open appointment slots for a service.

    Args:
        service_id: Id returned by get_services (pass it back unchanged).
        date_from: First day to search, YYYY-MM-DD. Empty means today.
        date_to: Last day to search, YYYY-MM-DD. Empty means one week out.
    """
    params: dict[str, Any] = {"service_id": service_id}
    if date_from:
        params["date_from"] = date_from
    if date_to:
        params["date_to"] = date_to
    result = await _call("GET", "/availability", params=params)
    if result.get("ok") and isinstance(result.get("data"), dict):
        # Compute the weekday here instead of leaving it to the conversation
        # model: the live browser call read a Monday slot back as "Sunday".
        for slot in result["data"].get("slots", []):
            starts_at = slot.get("starts_at") or slot.get("slot_id")
            if not starts_at:
                continue
            try:
                slot["weekday"] = datetime.fromisoformat(starts_at).strftime("%A")
            except (TypeError, ValueError):
                continue
    return result


@mcp.tool()
async def verify_identity(
    name: str,
    phone: str,
    dob: str,
    call_id: str = "",
) -> dict[str, Any]:
    """Verify a caller against clinic records before any protected access.

    The safety contract requires full name + date of birth + phone. A record
    without a DOB on file (created before onboarding) is never guessed: the
    backend returns ``verified=false`` with ``handoff_required=true``.

    Args:
        name: Caller's full name.
        phone: Phone number on file; any formatting is fine.
        dob: Date of birth as YYYY-MM-DD.
        call_id: Current call id.
    """
    started = time.perf_counter()
    body = {"name": name, "phone": phone, "dob": dob}
    result = await _call("POST", "/identity/verify", json_body=body)
    # Audit only masked values; never persist or log the raw DOB.
    masked = {
        "name": name,
        "phone": f"******{phone[-4:]}",
        "dob": "****-**-**",
    }
    await _record(call_id, "verify_identity", masked, result, started)
    return result


@mcp.tool()
async def list_appointments(
    verification_token: str,
    call_id: str = "",
) -> dict[str, Any]:
    """List the verified caller's upcoming appointments.

    Args:
        verification_token: Token returned by verify_identity.
        call_id: Current call id.
    """
    started = time.perf_counter()
    result = await _call(
        "GET",
        "/appointments",
        headers=_auth_headers(verification_token, call_id),
    )
    await _record(call_id, "list_appointments", {}, result, started)
    return result


@mcp.tool()
async def get_appointment(
    verification_token: str,
    appointment_id: str,
    call_id: str = "",
) -> dict[str, Any]:
    """Read one appointment belonging to the verified caller.

    Args:
        verification_token: Token returned by verify_identity.
        appointment_id: Appointment id from list_appointments.
        call_id: Current call id.
    """
    started = time.perf_counter()
    result = await _call(
        "GET",
        f"/appointments/{appointment_id}",
        headers=_auth_headers(verification_token, call_id),
    )
    await _record(call_id, "get_appointment", {"appointment_id": appointment_id}, result, started)
    return result


# ── Destructive tools ──────────────────────────────────────────────
@mcp.tool()
async def book_appointment(
    call_id: str,
    verification_token: str,
    service_id: str,
    slot_id: str,
    idempotency_key: str,
    confirmation_ref: str,
) -> dict[str, Any]:
    """Book an appointment. Requires a verified caller and an explicit confirmation.

    Args:
        call_id: Current call id.
        verification_token: Token returned by verify_identity.
        service_id: Service being booked.
        slot_id: Exact slot id returned by get_availability.
        idempotency_key: Unique key for this booking attempt; reuse it on retry.
        confirmation_ref: Reference from get_confirmation_ref after the caller said yes.
    """
    call_id = _call_id(call_id)
    # The model can mangle this long opaque token while copying it (the live
    # worker minted 323 characters and the tool received 313/325). The agent
    # writes the exact value per call; prefer that, and keep the argument as a
    # fallback for direct tool calls and tests.
    confirmation_ref = read_pending_ref(call_id) or _clean_confirmation_ref(confirmation_ref)
    started = time.perf_counter()
    deny = _confirmation_error(
        confirmation_ref,
        call_id,
        "book",
        target_for("book", service_id=service_id, slot_id=slot_id),
    )
    if deny:
        await _record(
            call_id,
            "book_appointment",
            {"service_id": service_id, "slot_id": slot_id, "idempotency_key": idempotency_key},
            deny,
            started,
        )
        return deny
    result = await _call(
        "POST",
        "/appointments",
        json_body={
            "service_id": service_id,
            "slot_id": slot_id,
            "idempotency_key": idempotency_key,
        },
        headers=_auth_headers(verification_token, call_id, confirmation_ref),
    )
    await _record(
        call_id,
        "book_appointment",
        {"service_id": service_id, "slot_id": slot_id, "idempotency_key": idempotency_key},
        result,
        started,
    )
    if result.get("ok"):
        clear_pending_ref(call_id)
        await metrics.mark_resolved(call_id)
    return result


@mcp.tool()
async def reschedule_appointment(
    call_id: str,
    verification_token: str,
    appointment_id: str,
    new_slot_id: str,
    idempotency_key: str,
    confirmation_ref: str,
) -> dict[str, Any]:
    """Move an existing appointment to a new slot.

    Args:
        call_id: Current call id.
        verification_token: Token returned by verify_identity.
        appointment_id: Appointment being moved.
        new_slot_id: Exact slot id returned by get_availability.
        idempotency_key: Unique key for this attempt; reuse it on retry.
        confirmation_ref: Reference from get_confirmation_ref after the caller said yes.
    """
    call_id = _call_id(call_id)
    # The model can mangle this long opaque token while copying it (the live
    # worker minted 323 characters and the tool received 313/325). The agent
    # writes the exact value per call; prefer that, and keep the argument as a
    # fallback for direct tool calls and tests.
    confirmation_ref = read_pending_ref(call_id) or _clean_confirmation_ref(confirmation_ref)
    started = time.perf_counter()
    deny = _confirmation_error(
        confirmation_ref,
        call_id,
        "reschedule",
        target_for(
            "reschedule",
            appointment_id=appointment_id,
            new_slot_id=new_slot_id,
        ),
    )
    if deny:
        await _record(
            call_id,
            "reschedule_appointment",
            {"appointment_id": appointment_id, "new_slot_id": new_slot_id},
            deny,
            started,
        )
        return deny
    result = await _call(
        "POST",
        f"/appointments/{appointment_id}/reschedule",
        json_body={"new_slot_id": new_slot_id, "idempotency_key": idempotency_key},
        headers=_auth_headers(verification_token, call_id, confirmation_ref),
    )
    await _record(
        call_id,
        "reschedule_appointment",
        {"appointment_id": appointment_id, "new_slot_id": new_slot_id},
        result,
        started,
    )
    if result.get("ok"):
        clear_pending_ref(call_id)
        await metrics.mark_resolved(call_id)
    return result


@mcp.tool()
async def cancel_appointment(
    call_id: str,
    verification_token: str,
    appointment_id: str,
    idempotency_key: str,
    confirmation_ref: str,
) -> dict[str, Any]:
    """Cancel an existing appointment.

    Args:
        call_id: Current call id.
        verification_token: Token returned by verify_identity.
        appointment_id: Appointment being cancelled.
        idempotency_key: Unique key for this attempt; reuse it on retry.
        confirmation_ref: Reference from get_confirmation_ref after the caller said yes.
    """
    call_id = _call_id(call_id)
    # The model can mangle this long opaque token while copying it (the live
    # worker minted 323 characters and the tool received 313/325). The agent
    # writes the exact value per call; prefer that, and keep the argument as a
    # fallback for direct tool calls and tests.
    confirmation_ref = read_pending_ref(call_id) or _clean_confirmation_ref(confirmation_ref)
    started = time.perf_counter()
    deny = _confirmation_error(
        confirmation_ref,
        call_id,
        "cancel",
        target_for("cancel", appointment_id=appointment_id),
    )
    if deny:
        await _record(
            call_id,
            "cancel_appointment",
            {"appointment_id": appointment_id},
            deny,
            started,
        )
        return deny
    result = await _call(
        "POST",
        f"/appointments/{appointment_id}/cancel",
        json_body={"idempotency_key": idempotency_key},
        headers=_auth_headers(verification_token, call_id, confirmation_ref),
    )
    await _record(call_id, "cancel_appointment", {"appointment_id": appointment_id}, result, started)
    if result.get("ok"):
        clear_pending_ref(call_id)
        await metrics.mark_resolved(call_id)
    return result


@mcp.tool()
async def create_handoff_ticket(
    call_id: str,
    reason: str,
    summary: str,
) -> dict[str, Any]:
    """Escalate to a human with a concise context summary.

    Args:
        call_id: Current call id.
        reason: One of caller_request, verification_failed, tool_failure, complex_request.
        summary: Two or three sentences the human needs to continue the call.
    """
    started = time.perf_counter()
    result = await _call_with_retry(
        "POST",
        "/handoffs",
        json_body={"call_id": call_id, "reason": reason, "summary": summary},
    )
    await _record(call_id, "create_handoff_ticket", {"reason": reason}, result, started)
    return result


# ── Knowledge base ─────────────────────────────────────────────────
@mcp.tool()
async def search_knowledge(query: str, top_k: int = 4, call_id: str = "") -> dict[str, Any]:
    """Search the approved clinic knowledge base. Answer only from these results.

    Args:
        query: The caller's question, in their own words.
        top_k: Number of chunks to return, 1-6.
        call_id: Current call id.
    """
    started = time.perf_counter()
    top_k = max(1, min(int(top_k), 6))

    normalized_query = _normalize_query(query)
    query_hash = _kb_query_key(normalized_query, top_k)

    # Cache lookup is skipped entirely when there is no database. Any cache
    # error falls through to the live path rather than failing the tool.
    pool: asyncpg.Pool | None = None
    try:
        pool = await _get_pool()
    except Exception as exc:  # noqa: BLE001 - fail open
        logger.warning("kb pool unavailable: %s", exc)
    if pool is not None:
        try:
            cached = await _kb_cache_lookup(pool, query_hash)
        except Exception as exc:  # noqa: BLE001 - fail open
            _KB_CACHE_STATS["error"] += 1
            logger.warning("kb cache lookup failed; using live search: %s", exc)
            cached = None
        if cached is not None:
            result = {"ok": True, "results": cached, "threshold": KB_MATCH_THRESHOLD}
            await _record(call_id, "search_knowledge", {"query": query}, result, started)
            return result

    embedding = await _embed(query)
    if embedding is None:
        result = {
            "ok": True,
            "results": [],
            "configured": False,
            "note": "Knowledge base unavailable. Do not guess; offer a human.",
        }
        await _record(call_id, "search_knowledge", {"query": query}, result, started)
        return result

    vector = "[" + ",".join(f"{value:.8f}" for value in embedding) + "]"
    try:
        if pool is None:
            pool = await _get_pool()
        if pool is None:
            raise RuntimeError("DATABASE_URL not set")
        rows = await pool.fetch(
            """
            SELECT source, content, 1 - (embedding <=> $1::vector) AS score
            FROM kb_chunks
            ORDER BY embedding <=> $1::vector
            LIMIT $2
            """,
            vector,
            top_k,
        )
    except Exception as exc:  # noqa: BLE001
        result = {
            "ok": True,
            "results": [],
            "configured": False,
            "note": f"Knowledge lookup failed ({exc}). Do not guess; offer a human.",
        }
        await _record(call_id, "search_knowledge", {"query": query}, result, started)
        return result

    results = [
        {
            "source": row["source"],
            "content": row["content"],
            "score": round(float(row["score"]), 4),
        }
        for row in rows
        if float(row["score"]) >= KB_MATCH_THRESHOLD
    ]
    if pool is not None:
        try:
            await _kb_cache_store(pool, query_hash, normalized_query, top_k, results)
        except Exception as exc:  # noqa: BLE001 - results are still valid
            _KB_CACHE_STATS["error"] += 1
            logger.warning("kb cache write failed; returning live results: %s", exc)
    result = {"ok": True, "results": results, "threshold": KB_MATCH_THRESHOLD}
    await _record(call_id, "search_knowledge", {"query": query}, result, started)
    return result


if __name__ == "__main__":
    mcp.run()
