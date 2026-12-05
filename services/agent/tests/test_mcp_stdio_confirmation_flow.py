"""Focused end-to-end: the code-owned confirmation gate drives the *real* MCP
stdio subprocess against the merged FastAPI backend and a local PostgreSQL.

Unlike ``test_real_backend_integration.py`` (which imports the MCP module
in-process), this module:

1. boots the merged backend on a disposable database on the supplied test
   PostgreSQL server (``TEST_DATABASE_URL``);
2. drives ``DentalAgent``'s code-owned transcript gate with fake spoken text:
   arm an action, reject an absent confirmation, reject a negative transcript,
   then accept an affirmative transcript;
3. takes the confirmation reference the *agent* minted (never a hand-built
   token) and passes it to ``book_appointment`` over a real MCP stdio
   subprocess (``python -m agent.tools.mcp_server``);
4. verifies the booking is persisted in PostgreSQL and readable back through
   the MCP tool.

Keyless: no hosted provider keys are used and the knowledge-base embedding
path is disabled. Each run creates and drops its own database.

Run from ``services/agent`` (so ``agent`` imports resolve)::

    set -a; . /path/to/env.testdb; set +a
    ../../.venv/Scripts/python.exe -m pytest tests/test_mcp_stdio_confirmation_flow.py -q

``TEST_DATABASE_URL`` (or ``DATABASE_URL``) must point at a throwaway
PostgreSQL server; otherwise the module skips.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx
import pytest

psycopg = pytest.importorskip("psycopg", reason="psycopg is required for the real backend")
from psycopg import sql as pgsql  # noqa: E402

from mcp import Client, StdioServerParameters  # noqa: E402

from livekit.agents.llm import ToolError  # noqa: E402

from agent.agent import DentalAgent  # noqa: E402
from agent.config import Settings  # noqa: E402
from agent.confirmation import target_for, verify_confirmation_ref  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]
AGENT_ROOT = REPO_ROOT / "services" / "agent"
BACKEND = REPO_ROOT / "Backend"

# Test-only values. They exist solely for this disposable run and are never
# read from a real .env file or secret store.
CONFIRMATION_SECRET = "stdio-e2e-confirmation-secret"
JWT_SECRET = "stdio-e2e-jwt-secret-not-for-production"
CALLER_NAME = "Asha Rao"
CALLER_DOB = "1987-04-12"


# ── Base URL / database helpers ────────────────────────────────────
def _base_database_url() -> str | None:
    raw = (os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL") or "").strip()
    if not raw or raw.lower().startswith("sqlite"):
        return None
    return _normalize_scheme(raw)


def _normalize_scheme(url: str) -> str:
    """psycopg/libpq cannot parse SQLAlchemy's ``+psycopg`` driver suffix."""
    lowered = url.lower()
    if lowered.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://") :]
    for prefix in ("postgresql+psycopg2://", "postgresql+psycopg://"):
        if lowered.startswith(prefix):
            return "postgresql://" + url[len(prefix) :]
    return url


def _conn_params(url: str) -> dict[str, str]:
    return dict(psycopg.conninfo.conninfo_to_dict(url))


def _with_database(url: str, name: str) -> str:
    """Return ``url`` pointing at another database, keeping its credentials/options."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, "/" + name, parts.query, parts.fragment))


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for(url: str, *, timeout: float = 45.0, process: subprocess.Popen | None = None) -> None:
    deadline = time.monotonic() + timeout
    last: Exception | None = None
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            raise RuntimeError(f"backend exited with code {process.returncode} before becoming ready")
        try:
            response = httpx.get(url, timeout=2.0)
            if response.status_code < 500:
                return
        except httpx.HTTPError as exc:  # server not up yet
            last = exc
        time.sleep(0.25)
    raise RuntimeError(f"backend did not become ready ({last!r})")


@dataclass
class BackendRuntime:
    root_url: str
    api_base_url: str
    database_name: str
    database_params: dict[str, str]
    admin_params: dict[str, str]
    log_path: Path | None = None
    _server: subprocess.Popen | None = None
    _log_handle: object | None = field(default=None, repr=False)

    @property
    def database_dsn(self) -> str:
        return psycopg.conninfo.make_conninfo(**self.database_params)

    def stop(self) -> None:
        if self._server is not None:
            self._server.terminate()
            try:
                self._server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self._server.kill()
                self._server.wait(timeout=5)
            self._server = None
        if self._log_handle is not None:
            try:
                self._log_handle.close()  # type: ignore[attr-defined]
            finally:
                self._log_handle = None
        with psycopg.connect(**self.admin_params, autocommit=True, connect_timeout=10) as conn:
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = %s AND pid <> pg_backend_pid()",
                (self.database_name,),
            )
            conn.execute(
                pgsql.SQL("DROP DATABASE IF EXISTS {}").format(
                    pgsql.Identifier(self.database_name)
                )
            )
        if self.log_path is not None:
            try:
                self.log_path.unlink()
            except OSError:
                pass


def _backend_env(database_dsn: str) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "DATABASE_URL": database_dsn,
            "ENVIRONMENT": "test",
            "RATE_LIMIT_ENABLED": "false",
            "CONFIRMATION_SECRET": CONFIRMATION_SECRET,
            "JWT_SECRET_KEY": JWT_SECRET,
            "AGENT_IDENTITY_TTL_SECONDS": "900",
            "PYTHONPATH": str(BACKEND),
        }
    )
    # Keep the backend keyless; its agent gateway never embeds.
    env.pop("GOOGLE_API_KEY", None)
    env.pop("GEMINI_API_KEY", None)
    return env


def _start_backend(base_url: str) -> BackendRuntime:
    admin_params = _conn_params(base_url)
    database_name = f"agent_stdio_{uuid.uuid4().hex[:12]}"
    database_params = {**admin_params, "dbname": database_name}

    with psycopg.connect(**admin_params, autocommit=True, connect_timeout=10) as conn:
        conn.execute(
            pgsql.SQL("CREATE DATABASE {}").format(
                pgsql.Identifier(database_name)
            )
        )

    env = _backend_env(_with_database(base_url, database_name))
    port = _free_port()
    log_path = Path(tempfile.gettempdir()) / f"agent-stdio-backend-{database_name}.log"
    log_handle = open(log_path, "w", encoding="utf-8", errors="replace")  # noqa: SIM115

    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=str(BACKEND),
        env=env,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
    )
    runtime = BackendRuntime(
        root_url=f"http://127.0.0.1:{port}",
        api_base_url=f"http://127.0.0.1:{port}/api/agent",
        database_name=database_name,
        database_params=database_params,
        admin_params=admin_params,
        log_path=log_path,
        _server=server,
        _log_handle=log_handle,
    )
    try:
        _wait_for(f"{runtime.root_url}/api/health", process=server)
        subprocess.run(
            [sys.executable, "seed.py"],
            cwd=str(BACKEND),
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=120,
        )
    except BaseException:
        runtime.stop()
        raise
    return runtime


@pytest.fixture(scope="session")
def backend_runtime() -> BackendRuntime:
    base_url = _base_database_url()
    if base_url is None:
        pytest.skip("TEST_DATABASE_URL/DATABASE_URL must point at a throwaway PostgreSQL")
    runtime = _start_backend(base_url)
    try:
        yield runtime
    finally:
        runtime.stop()


# ── Real MCP stdio subprocess ──────────────────────────────────────
def _stdio_server_params(runtime: BackendRuntime) -> StdioServerParameters:
    """Describe the actual MCP server subprocess and its keyless environment.

    The client is entered inside the test coroutine (not an async fixture) so the
    AnyIO task group is entered and exited in the same task.
    """
    env = dict(os.environ)
    env.update(
        {
            "API_BASE_URL": runtime.root_url,
            "API_PREFIX": "/api/agent",
            "API_TIMEOUT_SECONDS": "10",
            "CONFIRMATION_SECRET": CONFIRMATION_SECRET,
            # Disable the KB/embedding path and Neon-style metrics: keyless run.
            "DATABASE_URL": "",
            "GOOGLE_API_KEY": "",
        }
    )
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "agent.tools.mcp_server"],
        cwd=str(AGENT_ROOT),
        env=env,
    )


# ── Small helpers ──────────────────────────────────────────────────
async def _call_tool(client: Client, name: str, arguments: dict) -> dict:
    result = await client.call_tool(name, arguments)
    assert result.is_error is False, (name, result.content)
    payload = result.structured_content
    assert isinstance(payload, dict), (name, payload)
    return payload


def _ok(payload: dict) -> dict:
    assert payload.get("ok") is True, payload
    return payload["data"]


def _fetch_one(runtime: BackendRuntime, sql: str, params: tuple = ()) -> tuple | None:
    with psycopg.connect(runtime.database_dsn, connect_timeout=10) as conn:
        return conn.execute(sql, params).fetchone()


def _register_patient(runtime: BackendRuntime) -> tuple[int, str]:
    phone = f"+9198{uuid.uuid4().int % 10**8:08d}"
    response = httpx.post(
        f"{runtime.root_url}/api/patients",
        json={
            "full_name": CALLER_NAME,
            "contact_number": phone,
            "email": None,
            "date_of_birth": CALLER_DOB,
        },
        timeout=10,
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"]), phone


async def _pick_slot(client: Client, services: list[dict]) -> tuple[dict, str] | None:
    """Return the first service/slot offered in the next ten days."""
    date_from = (date.today() + timedelta(days=1)).isoformat()
    date_to = (date.today() + timedelta(days=10)).isoformat()
    for service in services:
        availability = _ok(
            await _call_tool(
                client,
                "get_availability",
                {
                    "service_id": str(service["id"]),
                    "date_from": date_from,
                    "date_to": date_to,
                },
            )
        )
        slots = availability.get("slots") or []
        if slots:
            return service, slots[0]["slot_id"]
    return None


# ── The test ───────────────────────────────────────────────────────
async def test_agent_issued_confirmation_books_through_real_mcp_subprocess(
    backend_runtime: BackendRuntime,
) -> None:
    call_id = f"call-{uuid.uuid4().hex}"

    async with Client(_stdio_server_params(backend_runtime)) as mcp_stdio:
        # ── 1. Verify identity (name + DOB + phone) and pick a real slot. ──
        patient_id, phone = _register_patient(backend_runtime)
        verified = _ok(
            await _call_tool(
                mcp_stdio,
                "verify_identity",
                {
                    "name": CALLER_NAME,
                    "phone": phone,
                    "dob": CALLER_DOB,
                    "call_id": call_id,
                },
            )
        )
        assert verified["verified"] is True
        customer_id = verified["customer_id"]
        verification_token = verified["token"]

        services = _ok(await _call_tool(mcp_stdio, "get_services", {}))["services"]
        assert services, "real backend returned no services"
        slot = await _pick_slot(mcp_stdio, services)
        assert slot is not None, "real backend offered no availability in the next ten days"
        service, slot_id = slot
        service_id = str(service["id"])
        target = target_for("book", service_id=service_id, slot_id=slot_id)

        # ── 2. Code-owned gate: arm, reject absent, reject negative, accept yes. ──
        settings = Settings(
            api_base_url=backend_runtime.root_url,
            api_prefix="/api/agent",
            api_timeout_seconds=10,
            confirmation_secret=CONFIRMATION_SECRET,
            database_url="",
            google_api_key="",
        )
        agent = DentalAgent(call_id=call_id, settings=settings)
        summary = f"Book {service['name']} at Dentora Dental Clinic."

        armed = await agent.prepare_action(
            None,
            "book",
            summary,
            patient_id=customer_id,
            service_id=service_id,
            slot_id=slot_id,
        )
        assert "armed" in armed.lower()
        assert agent.state.pending_action == "book"
        assert agent.state.pending_patient_id == customer_id
        assert agent.state.pending_target == target
        assert agent.state.confirmed is False

        # Absent confirmation: the agent must not mint a reference.
        with pytest.raises(ToolError):
            await agent.get_confirmation_ref(None)

        # A negative spoken response disarms the pending action.
        assert agent.handle_transcript("no, not that one, change it") == "confirmation_declined"
        assert agent.state.pending_action is None
        assert agent.state.confirmed is False

        # Re-arm and accept a fake affirmative transcript.
        await agent.prepare_action(
            None,
            "book",
            summary,
            patient_id=customer_id,
            service_id=service_id,
            slot_id=slot_id,
        )
        assert agent.handle_transcript("Okay.") == "none"
        assert agent.handle_transcript("Right.") == "none"
        assert agent.handle_transcript("Yes if it's Friday.") == "none"
        assert agent.handle_transcript("yes, please book it") == "confirmation_granted"
        assert agent.state.confirmed is True

        # The tool result itself must be the reference passed to MCP.
        confirmation_ref = await agent.get_confirmation_ref(None)
        assert verify_confirmation_ref(
            ref=confirmation_ref,
            call_id=call_id,
            action="book",
            patient_id=customer_id,
            target=target,
            secret=CONFIRMATION_SECRET,
        )
        with pytest.raises(ToolError):  # single use
            await agent.get_confirmation_ref(None)

        # ── 3. Negative path over the subprocess: an absent ref is refused. ──
        denied = await _call_tool(
            mcp_stdio,
            "book_appointment",
            {
                "call_id": call_id,
                "verification_token": verification_token,
                "service_id": service_id,
                "slot_id": slot_id,
                "idempotency_key": f"idem-{uuid.uuid4().hex}",
                "confirmation_ref": "",
            },
        )
        assert denied["ok"] is False and denied["status"] == 403, denied
        assert _fetch_one(
            backend_runtime,
            "SELECT count(*) FROM appointments WHERE patient_id = %s",
            (patient_id,),
        ) == (0,)

        # ── 4. Happy path: agent-issued ref -> real MCP mutation. ──
        booked = _ok(
            await _call_tool(
                mcp_stdio,
                "book_appointment",
                {
                    "call_id": call_id,
                    "verification_token": verification_token,
                    "service_id": service_id,
                    "slot_id": slot_id,
                    "idempotency_key": f"idem-{uuid.uuid4().hex}",
                    "confirmation_ref": confirmation_ref,
                },
            )
        )
        appointment_id = booked["appointment_id"]
        assert booked["status"].lower() == "booked"
        assert booked["starts_at"] == slot_id
        assert booked.get("replayed") is False

        # ── 5. Persistence in PostgreSQL + read-back through MCP. ──
        row = _fetch_one(
            backend_runtime,
            "SELECT status, patient_id FROM appointments WHERE id = %s",
            (int(appointment_id),),
        )
        assert row == ("CONFIRMED", patient_id), row

        own = _ok(
            await _call_tool(
                mcp_stdio,
                "get_appointment",
                {
                    "verification_token": verification_token,
                    "appointment_id": appointment_id,
                    "call_id": call_id,
                },
            )
        )
        assert own["appointment_id"] == appointment_id
        assert own["status"] == "booked"
