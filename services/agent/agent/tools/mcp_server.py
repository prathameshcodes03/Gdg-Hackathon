"""MCP tool boundary for the agent.

Runs as a stdio subprocess spawned by LiveKit's MCPToolset. Business tools wrap
the FastAPI contract; search_knowledge reads the pgvector KB directly. Every
destructive tool verifies a code-minted confirmation reference before forwarding.
"""

from __future__ import annotations

import os
import time
from typing import Any

import asyncpg
import httpx
from mcp.server.mcpserver import MCPServer

from agent import metrics
from agent.confirmation import (
    confirmation_patient_id,
    target_for,
    verify_confirmation_ref,
)

API_BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
# Real FastAPI mounts the agent gateway under /api/agent; the mock serves the
# same contract at the root, so API_PREFIX is configurable (empty for the mock).
API_PREFIX = os.getenv("API_PREFIX", "/api/agent").rstrip("/")
API_TIMEOUT = float(os.getenv("API_TIMEOUT_SECONDS", "8"))
CONFIRMATION_SECRET = os.getenv("CONFIRMATION_SECRET", "dev-change-me")
KB_MATCH_THRESHOLD = float(os.getenv("KB_MATCH_THRESHOLD", "0.55"))
TELEMETRY_CALL_ID = os.getenv("MCP_TELEMETRY_CALL_ID", "")

mcp = MCPServer("bright-smile-tools")

_pool: asyncpg.Pool | None = None


# ── Plumbing ───────────────────────────────────────────────────────
async def _call(
    method: str,
    path: str,
    *,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=API_TIMEOUT) as client:
            response = await client.request(
                method,
                f"{API_BASE_URL}{API_PREFIX}{path}",
                json=json_body,
                headers=headers or {},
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
    return {
        "ok": False,
        "status": 403,
        "error": (
            "caller confirmation missing, expired, or not bound to this exact "
            "patient/action/target. Do not claim success. Re-arm with "
            "prepare_action and ask again."
        ),
    }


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
    return await _call("GET", "/availability", params=params)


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
    deny = _confirmation_error(
        confirmation_ref,
        call_id,
        "book",
        target_for("book", service_id=service_id, slot_id=slot_id),
    )
    if deny:
        return deny
    started = time.perf_counter()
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
        return deny
    started = time.perf_counter()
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
    deny = _confirmation_error(
        confirmation_ref,
        call_id,
        "cancel",
        target_for("cancel", appointment_id=appointment_id),
    )
    if deny:
        return deny
    started = time.perf_counter()
    result = await _call(
        "POST",
        f"/appointments/{appointment_id}/cancel",
        json_body={"idempotency_key": idempotency_key},
        headers=_auth_headers(verification_token, call_id, confirmation_ref),
    )
    await _record(call_id, "cancel_appointment", {"appointment_id": appointment_id}, result, started)
    if result.get("ok"):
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
    result = await _call(
        "POST",
        "/handoffs",
        json_body={"call_id": call_id, "reason": reason, "summary": summary},
    )
    await _record(call_id, "create_handoff_ticket", {"reason": reason}, result, started)
    if result.get("ok"):
        await metrics.mark_transferred(call_id)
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
    result = {"ok": True, "results": results, "threshold": KB_MATCH_THRESHOLD}
    await _record(call_id, "search_knowledge", {"query": query}, result, started)
    return result


if __name__ == "__main__":
    mcp.run()
