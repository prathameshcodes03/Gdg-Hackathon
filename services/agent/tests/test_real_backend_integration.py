"""End-to-end integration: agent MCP tools against the real FastAPI backend.

Unlike ``test_mock_api.py`` (which exercises the executable contract spec), this
module boots the *real* backend from ``Backend/`` on a disposable PostgreSQL
cluster and a free loopback port, then calls the agent's MCP tool functions
through their normal entry points. It verifies that a booking made by the agent
is persisted in the real database, that the confirmation gate fails closed, and
that the result/error shapes the LLM depends on are preserved.

No hosted AI, network, or provider credentials are used. By default this module
creates an isolated temp PostgreSQL cluster with trust auth. To reuse an already
running backend instead, set ``AGENT_E2E_ROOT_URL`` and point
``TEST_DATABASE_URL`` at that backend's PostgreSQL (used for direct assertions).

Run:
    cd services/agent
    ../../.venv/Scripts/python.exe -m pytest tests/test_real_backend_integration.py -q

Optional environment:
    AGENT_E2E_ROOT_URL   use an already-running backend (e.g. http://127.0.0.1:8000)
    AGENT_E2E_API_PREFIX gateway prefix on that server (default /api/agent)
    TEST_DATABASE_URL    database of the AGENT_E2E_ROOT_URL backend (required with it)
    PG_BIN               directory containing initdb/pg_ctl/createdb (temp cluster)
"""

from __future__ import annotations

import hashlib
import hmac
import importlib
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

psycopg = pytest.importorskip("psycopg", reason="psycopg is required for the real backend")

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND = REPO_ROOT / "Backend"
CONFIRMATION_SECRET = "e2e-confirmation-secret"
E2E_JWT_SECRET = "e2e-only-secret-key-not-for-production"
CALLER = {"name": "Asha Rao", "dob": "1987-04-12"}
OTHER = {"name": "Rohan Mehta", "dob": "1992-11-03"}


# ── Infrastructure ─────────────────────────────────────────────────
def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _pg_bin() -> Path | None:
    configured = os.getenv("PG_BIN")
    if configured:
        candidate = Path(configured)
        if (candidate / "initdb").exists() or (candidate / "initdb.exe").exists():
            return candidate
        return None

    found = shutil.which("initdb")
    if found:
        return Path(found).parent

    candidates: list[Path] = []
    for entry in Path("C:/Program Files/PostgreSQL").glob("*/bin") if os.name == "nt" else []:
        if (entry / "initdb.exe").exists():
            candidates.append(entry)
    if not candidates:
        return None
    # Prefer 17, then newest; both ship btree_gist.
    candidates.sort(key=lambda p: (p.parent.name != "17", p.parent.name), reverse=False)
    return candidates[0]


def _pg_tool(bin_dir: Path, name: str) -> str:
    exe = bin_dir / (f"{name}.exe" if os.name == "nt" else name)
    return str(exe)


def _run(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    env: dict | None = None,
    capture: bool = True,
) -> None:
    # Never capture output for pg_ctl: the server it starts inherits the pipe and
    # keeps it open, which would make subprocess.run wait forever for EOF.
    output = subprocess.PIPE if capture else subprocess.DEVNULL
    subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        check=True,
        stdout=output,
        stderr=subprocess.STDOUT,
        text=capture,
        timeout=120,
    )


@dataclass
class TempPostgres:
    bin_dir: Path
    data_dir: Path
    port: int
    dbname: str

    @property
    def url(self) -> str:
        return f"postgresql://postgres@127.0.0.1:{self.port}/{self.dbname}?sslmode=disable"

    @classmethod
    def start(cls) -> "TempPostgres":
        bin_dir = _pg_bin()
        if bin_dir is None:
            pytest.skip(
                "PostgreSQL binaries not found; set PG_BIN, or set "
                "AGENT_E2E_ROOT_URL + TEST_DATABASE_URL to use a running backend"
            )

        root = Path(os.environ.get("TEMP", "/tmp")) / f"agent-e2e-pg-{uuid.uuid4().hex[:10]}"
        data_dir = root / "data"
        dbname = f"agent_e2e_{uuid.uuid4().hex[:8]}"
        port = _free_port()
        _run(
            [
                _pg_tool(bin_dir, "initdb"),
                "-D",
                str(data_dir),
                "-U",
                "postgres",
                "--auth=trust",
                "--encoding=UTF8",
                "--no-locale",
            ]
        )
        _run(
            [
                _pg_tool(bin_dir, "pg_ctl"),
                "-D",
                str(data_dir),
                "-l",
                str(root / "postgres.log"),
                "-o",
                f"-p {port} -c listen_addresses=127.0.0.1",
                "-w",
                "start",
            ],
            capture=False,
        )
        _run(
            [
                _pg_tool(bin_dir, "createdb"),
                "-h",
                "127.0.0.1",
                "-p",
                str(port),
                "-U",
                "postgres",
                dbname,
            ]
        )
        return cls(bin_dir=bin_dir, data_dir=data_dir, port=port, dbname=dbname)

    def stop(self) -> None:
        try:
            _run(
                [
                    _pg_tool(self.bin_dir, "pg_ctl"),
                    "-D",
                    str(self.data_dir),
                    "-m",
                    "immediate",
                    "-w",
                    "stop",
                ],
                capture=False,
            )
        except (subprocess.SubprocessError, OSError):
            pass
        shutil.rmtree(self.data_dir.parent, ignore_errors=True)


@dataclass
class RealBackend:
    api_base_url: str
    root_url: str
    db_url: str
    _pg: TempPostgres | None = None
    _server: subprocess.Popen | None = None

    @property
    def db_dsn(self) -> str:
        return self.db_url.replace("postgresql+psycopg://", "postgresql://")

    def stop(self) -> None:
        if self._server is not None:
            self._server.terminate()
            try:
                self._server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self._server.kill()
        if self._pg is not None:
            self._pg.stop()


def _backend_env(db_url: str) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "DATABASE_URL": db_url,
            "ENVIRONMENT": "test",
            "RATE_LIMIT_ENABLED": "false",
            "CONFIRMATION_SECRET": CONFIRMATION_SECRET,
            "JWT_SECRET_KEY": E2E_JWT_SECRET,
            "AGENT_GATEWAY_API_KEY": "",
            "AGENT_IDENTITY_TTL_SECONDS": "900",
            "PYTHONPATH": str(BACKEND),
        }
    )
    return env


def _wait_for(url: str, *, timeout: float = 45.0) -> None:
    deadline = time.monotonic() + timeout
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            response = httpx.get(url, timeout=2.0)
            if response.status_code < 500:
                return
        except httpx.HTTPError as exc:  # server not up yet
            last = exc
        time.sleep(0.25)
    raise RuntimeError(f"backend did not become ready at {url}: {last}")


def _start_backend() -> RealBackend:
    external = os.getenv("AGENT_E2E_ROOT_URL")
    if external:
        root = external.rstrip("/")
        prefix = os.getenv("AGENT_E2E_API_PREFIX", "/api/agent").rstrip("/")
        db_url = os.getenv("TEST_DATABASE_URL")
        if not db_url:
            pytest.skip("AGENT_E2E_ROOT_URL is set but TEST_DATABASE_URL is missing")
        return RealBackend(
            api_base_url=f"{root}{prefix}", root_url=root, db_url=db_url
        )

    pg = TempPostgres.start()
    port = _free_port()
    env = _backend_env(pg.url)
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
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    backend = RealBackend(
        api_base_url=f"http://127.0.0.1:{port}/api/agent",
        root_url=f"http://127.0.0.1:{port}",
        db_url=pg.url,
        _pg=pg,
        _server=server,
    )
    try:
        _wait_for(f"{backend.root_url}/api/health")
        _run([sys.executable, "seed.py"], cwd=BACKEND, env=env)
    except BaseException:
        backend.stop()
        raise
    return backend


@pytest.fixture(scope="session")
def backend() -> RealBackend:
    backend = _start_backend()
    try:
        yield backend
    finally:
        backend.stop()


@pytest.fixture(scope="session")
def mcp(backend: RealBackend):
    """Import the MCP server only after API_BASE_URL/API_PREFIX point at the gateway."""
    os.environ["API_BASE_URL"] = backend.root_url
    os.environ["API_PREFIX"] = os.getenv("AGENT_E2E_API_PREFIX", "/api/agent").rstrip("/")
    os.environ["CONFIRMATION_SECRET"] = CONFIRMATION_SECRET
    os.environ["AGENT_GATEWAY_API_KEY"] = ""
    os.environ["API_TIMEOUT_SECONDS"] = "10"
    # Keep agent-side Neon metrics/RAG out of this test; only the backend DB is real.
    os.environ.pop("DATABASE_URL", None)
    os.environ.pop("GOOGLE_API_KEY", None)

    server = importlib.import_module("agent.tools.mcp_server")
    return importlib.reload(server)


# ── Helpers ────────────────────────────────────────────────────────
def _ok(result: dict) -> dict:
    assert result.get("ok") is True, result
    return result["data"]


def _mint(
    call_id: str,
    action: str,
    patient_id: str,
    target: dict[str, str],
    secret: str = CONFIRMATION_SECRET,
    *,
    ttl_seconds: int = 120,
) -> str:
    from agent.confirmation import mint_confirmation_ref

    return mint_confirmation_ref(
        call_id=call_id,
        action=action,
        patient_id=str(patient_id),
        target=target,
        secret=secret,
        ttl_seconds=ttl_seconds,
    )


def _book_target(service_id: str, slot_id: str) -> dict[str, str]:
    return {"service_id": str(service_id), "slot_id": slot_id}


def _phone() -> str:
    suffix = f"{uuid.uuid4().int % 10**8:08d}"
    return f"+9198{suffix}"


def _seed_patient(
    backend: RealBackend, person: dict, *, include_dob: bool = True
) -> dict:
    """Create a patient through the backend's normal public entry point.

    ``include_dob=False`` reproduces an old client that only sends name + phone;
    such a record must fail verification closed until onboarded.
    """
    phone = _phone()
    body: dict[str, object] = {
        "full_name": person["name"],
        "contact_number": phone,
        "email": None,
    }
    if include_dob:
        body["date_of_birth"] = person["dob"]
    response = httpx.post(
        f"{backend.root_url}/api/patients",
        json=body,
        timeout=10,
    )
    assert response.status_code == 201, response.text
    patient = response.json()
    return {**person, "phone": phone, "patient_id": patient["id"]}


async def _verified_token(mcp, patient: dict) -> tuple[str, dict]:
    result = await mcp.verify_identity(
        name=patient["name"], dob=patient["dob"], phone=patient["phone"]
    )
    data = _ok(result)
    assert data.get("verified") is True, data
    assert data.get("token")
    # The response must never echo the raw DOB.
    assert "dob" not in data and "date_of_birth" not in data, data
    return data["token"], data


async def _service_and_slots(mcp, *, count: int = 2) -> tuple[dict, list[str]]:
    """Pick a service and two late-day slots.

    The demo seed's General Dentistry schedule runs until 18:00 while the other
    dentists finish at 15:00-16:00, so a late slot is offered by exactly one
    dentist. That makes "booking removes the slot" deterministic instead of
    depending on whether a second eligible dentist is free.
    """
    services = _ok(await mcp.get_services()).get("services") or []
    assert services, "real backend returned no bookable services"

    date_from = (date.today() + timedelta(days=1)).isoformat()
    date_to = (date.today() + timedelta(days=12)).isoformat()
    now = datetime.now(timezone.utc)

    for service in services:
        availability = _ok(
            await mcp.get_availability(
                service_id=str(service["id"]), date_from=date_from, date_to=date_to
            )
        )
        by_day: dict[str, list[str]] = {}
        for slot in availability.get("slots") or []:
            starts_at = slot.get("starts_at") or slot.get("slot_id")
            try:
                when = datetime.fromisoformat(starts_at)
            except (TypeError, ValueError):
                continue
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            if when <= now or when.hour < 16:
                continue
            by_day.setdefault(when.date().isoformat(), []).append(slot["slot_id"])
        for day_slots in by_day.values():
            if len(day_slots) >= count:
                return service, day_slots[-count:]
    pytest.fail("no late-day availability found in the real backend for any service")


def _query_one(backend: RealBackend, sql: str, params: tuple = ()) -> tuple | None:
    with psycopg.connect(backend.db_dsn, connect_timeout=5) as conn:
        row = conn.execute(sql, params).fetchone()
    return row

def _seed_email_verification(backend: RealBackend, email: str, token: str) -> None:
    """Create a verified-email row without sending a Brevo message."""
    digest = hmac.new(E2E_JWT_SECRET.encode(), token.encode(), hashlib.sha256).hexdigest()
    with psycopg.connect(backend.db_dsn, connect_timeout=5) as conn:
        conn.execute(
            """
            INSERT INTO email_verifications
                (email, otp_hash, expires_at, resend_after, attempts,
                 verified_token_hash, verified_expires_at)
            VALUES (%s, '', now() + interval '5 minutes', now(), 0, %s,
                    now() + interval '15 minutes')
            ON CONFLICT (email) DO UPDATE SET
                verified_token_hash = EXCLUDED.verified_token_hash,
                verified_expires_at = EXCLUDED.verified_expires_at
            """,
            (email, digest),
        )
        conn.commit()


# ── Tests ──────────────────────────────────────────────────────────
async def test_read_tools_return_contract_shapes(mcp) -> None:
    business = _ok(await mcp.get_business_info())
    assert business["name"]
    assert business["timezone"]
    assert len(business["hours"]) == 7

    services = _ok(await mcp.get_services()).get("services") or []
    assert services
    assert {"id", "name", "duration_min"} <= set(services[0])


async def test_booking_is_guarded_persisted_and_idempotent(mcp, backend) -> None:
    patient = _seed_patient(backend, CALLER)
    token, verified = await _verified_token(mcp, patient)
    patient_id = verified["customer_id"]
    service, slots = await _service_and_slots(mcp)
    target = _book_target(service["id"], slots[0])
    call_id = f"call-{uuid.uuid4().hex}"
    key = f"idem-{uuid.uuid4().hex}"
    payload = {
        "call_id": call_id,
        "verification_token": token,
        "service_id": str(service["id"]),
        "slot_id": slots[0],
        "idempotency_key": key,
    }

    # Guard 1: a forged/replayed "yes" is rejected in the agent before any write.
    forged = await mcp.book_appointment(
        **payload,
        confirmation_ref=_mint(
            call_id, "book", patient_id, target, secret="wrong-secret"
        ),
    )
    assert forged["ok"] is False and forged["status"] == 403, forged
    assert _ok(await mcp.list_appointments(verification_token=token))["appointments"] == []

    # Guard 2: no identity token is rejected by the real backend.
    no_identity = await mcp.book_appointment(
        **{**payload, "verification_token": "not-a-real-token"},
        confirmation_ref=_mint(call_id, "book", patient_id, target),
    )
    assert no_identity["ok"] is False and no_identity["status"] == 401, no_identity

    confirmation_ref = _mint(call_id, "book", patient_id, target)
    booked = _ok(
        await mcp.book_appointment(**payload, confirmation_ref=confirmation_ref)
    )
    appointment_id = booked["appointment_id"]
    assert booked["status"].lower() == "booked"
    assert booked["starts_at"] == slots[0]
    assert booked.get("replayed") is False

    # Real side effect: the row exists in PostgreSQL, not just the response.
    row = _query_one(
        backend,
        "SELECT status, patient_id FROM appointments WHERE id = %s",
        (int(appointment_id),),
    )
    assert row is not None
    assert row[0] == "CONFIRMED"
    assert row[1] == patient["patient_id"]

    own = _ok(
        await mcp.get_appointment(
            verification_token=token, appointment_id=str(appointment_id)
        )
    )
    assert own["appointment_id"] == str(appointment_id)
    assert own["status"] == "booked"

    # A booked slot is no longer offered by fresh availability.
    after = _ok(
        await mcp.get_availability(
            service_id=str(service["id"]),
            date_from=(date.today() + timedelta(days=1)).isoformat(),
            date_to=(date.today() + timedelta(days=12)).isoformat(),
        )
    )
    assert slots[0] not in {s["slot_id"] for s in after["slots"]}

    # Idempotent replay of the same request with the same reference/key returns
    # the same appointment and does not double-book.
    replay = _ok(
        await mcp.book_appointment(**payload, confirmation_ref=confirmation_ref)
    )
    assert replay["appointment_id"] == appointment_id
    assert replay.get("replayed") is True
    count = _query_one(
        backend,
        "SELECT count(*) FROM appointments WHERE patient_id = %s AND status = 'CONFIRMED'",
        (patient["patient_id"],),
    )
    assert count[0] == 1


async def test_gateway_itself_requires_confirmation_on_mutation(mcp, backend) -> None:
    """Defence in depth: the backend rejects a mutation without a valid ref.

    The MCP server is bypassed here on purpose, so this covers the gateway's own
    HMAC check (missing, wrong-action, wrong-target, wrong-patient, expired)
    rather than only the agent-side gate exercised by the booking test.
    """
    patient = _seed_patient(backend, CALLER)
    token, verified = await _verified_token(mcp, patient)
    patient_id = verified["customer_id"]
    service, slots = await _service_and_slots(mcp)
    call_id = f"call-{uuid.uuid4().hex}"
    body = {
        "service_id": str(service["id"]),
        "slot_id": slots[0],
        "idempotency_key": f"idem-{uuid.uuid4().hex}",
    }
    target = _book_target(service["id"], slots[0])
    base_headers = {"X-Verification-Token": token, "X-Call-Id": call_id}

    def post(ref: str):
        return httpx.post(
            f"{backend.api_base_url}/appointments",
            json=body,
            headers={**base_headers, "X-Confirmation-Ref": ref},
            timeout=10,
        )

    assert httpx.post(
        f"{backend.api_base_url}/appointments", json=body, headers=base_headers, timeout=10
    ).status_code == 403

    assert post(_mint(call_id, "cancel", patient_id, target)).status_code == 403
    assert post(
        _mint(call_id, "book", patient_id, _book_target(service["id"], slots[1]))
    ).status_code == 403
    assert post(_mint(call_id, "book", "999999", target)).status_code == 403
    assert post(
        _mint(call_id, "book", patient_id, target, ttl_seconds=-1)
    ).status_code == 403

    count = _query_one(
        backend,
        "SELECT count(*) FROM appointments WHERE patient_id = %s",
        (patient["patient_id"],),
    )
    assert count[0] == 0


async def test_other_patient_cannot_read_appointment(mcp, backend) -> None:
    owner = _seed_patient(backend, CALLER)
    owner_token, owner_verified = await _verified_token(mcp, owner)
    service, slots = await _service_and_slots(mcp)
    call_id = f"call-{uuid.uuid4().hex}"
    booked = _ok(
        await mcp.book_appointment(
            call_id=call_id,
            verification_token=owner_token,
            service_id=str(service["id"]),
            slot_id=slots[0],
            idempotency_key=f"idem-{uuid.uuid4().hex}",
            confirmation_ref=_mint(
                call_id,
                "book",
                owner_verified["customer_id"],
                _book_target(service["id"], slots[0]),
            ),
        )
    )

    other = _seed_patient(backend, OTHER)
    other_token, _ = await _verified_token(mcp, other)
    result = await mcp.get_appointment(
        verification_token=other_token,
        appointment_id=str(booked["appointment_id"]),
    )
    assert result["ok"] is False and result["status"] == 404, result


async def test_reschedule_then_cancel_updates_real_rows(mcp, backend) -> None:
    patient = _seed_patient(backend, CALLER)
    token, verified = await _verified_token(mcp, patient)
    patient_id = verified["customer_id"]
    service, slots = await _service_and_slots(mcp)
    call_id = f"call-{uuid.uuid4().hex}"
    booked = _ok(
        await mcp.book_appointment(
            call_id=call_id,
            verification_token=token,
            service_id=str(service["id"]),
            slot_id=slots[0],
            idempotency_key=f"idem-{uuid.uuid4().hex}",
            confirmation_ref=_mint(
                call_id, "book", patient_id, _book_target(service["id"], slots[0])
            ),
        )
    )
    appointment_id = str(booked["appointment_id"])

    reschedule_ref = _mint(
        call_id,
        "reschedule",
        patient_id,
        {"appointment_id": appointment_id, "new_slot_id": slots[1]},
    )
    reschedule_key = f"idem-{uuid.uuid4().hex}"
    moved = _ok(
        await mcp.reschedule_appointment(
            call_id=call_id,
            verification_token=token,
            appointment_id=appointment_id,
            new_slot_id=slots[1],
            idempotency_key=reschedule_key,
            confirmation_ref=reschedule_ref,
        )
    )
    assert moved["starts_at"] == slots[1]

    # Retrying the exact same reschedule request (same grant + target + key) is
    # allowed and replays without creating, duplicating, or re-auditing a row.
    retried = _ok(
        await mcp.reschedule_appointment(
            call_id=call_id,
            verification_token=token,
            appointment_id=appointment_id,
            new_slot_id=slots[1],
            idempotency_key=reschedule_key,
            confirmation_ref=reschedule_ref,
        )
    )
    assert retried["appointment_id"] == appointment_id
    assert retried["starts_at"] == slots[1]
    row = _query_one(
        backend, "SELECT status, start_time FROM appointments WHERE id = %s", (int(appointment_id),)
    )
    assert row[0] == "CONFIRMED"
    assert row[1].strftime("%H:%M") == datetime.fromisoformat(slots[1]).strftime("%H:%M")

    cancel_ref = _mint(
        call_id, "cancel", patient_id, {"appointment_id": appointment_id}
    )
    cancel_key = f"idem-{uuid.uuid4().hex}"
    cancelled = _ok(
        await mcp.cancel_appointment(
            call_id=call_id,
            verification_token=token,
            appointment_id=appointment_id,
            idempotency_key=cancel_key,
            confirmation_ref=cancel_ref,
        )
    )
    assert cancelled["status"].lower() == "cancelled"
    row = _query_one(backend, "SELECT status FROM appointments WHERE id = %s", (int(appointment_id),))
    assert row[0] == "CANCELLED"

    # Retrying the exact same cancel request (same grant + key) is safe and
    # replays the same final state without a second audit row.
    again = _ok(
        await mcp.cancel_appointment(
            call_id=call_id,
            verification_token=token,
            appointment_id=appointment_id,
            idempotency_key=cancel_key,
            confirmation_ref=cancel_ref,
        )
    )
    assert again["status"].lower() == "cancelled"

    listed = _ok(await mcp.list_appointments(verification_token=token))["appointments"]
    assert appointment_id not in {str(a["appointment_id"]) for a in listed}


async def test_handoff_ticket_is_persisted(mcp, backend) -> None:
    call_id = f"call-{uuid.uuid4().hex}"
    ticket = _ok(
        await mcp.create_handoff_ticket(
            call_id=call_id,
            reason="caller_request",
            summary="Caller asked for a human about an insurance dispute.",
        )
    )
    assert ticket["status"] == "open"
    assert ticket["ticket_id"]
    assert ticket["created_at"]

    row = _query_one(
        backend,
        "SELECT status, reason FROM handoff_tickets WHERE call_id = %s",
        (call_id,),
    )
    assert row == ("open", "caller_request")


async def test_unknown_service_returns_structured_error(mcp) -> None:
    result = await mcp.get_availability(service_id="svc_does_not_exist")
    assert result["ok"] is False
    assert result["status"] in (404, 422), result
    assert "error" in result


async def test_identity_requires_name_dob_and_phone(mcp, backend) -> None:
    """The original contract is name + DOB + phone, matched exactly."""
    patient = _seed_patient(backend, CALLER)
    _, verified = await _verified_token(mcp, patient)
    assert verified["customer_id"] == str(patient["patient_id"])

    row = _query_one(
        backend,
        "SELECT date_of_birth FROM patients WHERE id = %s",
        (patient["patient_id"],),
    )
    assert str(row[0]) == patient["dob"]

    # Wrong DOB must not verify, even with the correct name and phone.
    wrong_dob = await mcp.verify_identity(
        name=patient["name"], dob="2000-01-01", phone=patient["phone"]
    )
    assert wrong_dob["ok"] is True, wrong_dob
    assert wrong_dob["data"]["verified"] is False, wrong_dob
    assert "token" not in wrong_dob["data"]

    wrong_name = await mcp.verify_identity(
        name="Someone Else", dob=patient["dob"], phone=patient["phone"]
    )
    assert wrong_name["ok"] is True, wrong_name
    assert wrong_name["data"]["verified"] is False, wrong_name

    # A missing DOB is malformed input, not a name/phone-only fallback.
    missing = httpx.post(
        f"{backend.api_base_url}/identity/verify",
        json={"name": patient["name"], "phone": patient["phone"]},
        timeout=10,
    )
    assert missing.status_code == 422, missing.text


async def test_legacy_patient_without_dob_stays_fail_closed(mcp, backend) -> None:
    """Old rows/old clients keep working, but anonymous DOB never enrolls them."""
    patient = _seed_patient(backend, CALLER, include_dob=False)
    row = _query_one(
        backend,
        "SELECT date_of_birth FROM patients WHERE id = %s",
        (patient["patient_id"],),
    )
    assert row[0] is None

    blocked = await mcp.verify_identity(
        name=patient["name"], dob=patient["dob"], phone=patient["phone"]
    )
    assert blocked["ok"] is True, blocked
    assert blocked["data"]["verified"] is False, blocked
    assert blocked["data"].get("handoff_required") is True, blocked
    assert "token" not in blocked["data"]

    # Legacy client compatibility: re-POSTing name + phone without a DOB still
    # returns the same record, exactly as before this change.
    legacy = httpx.post(
        f"{backend.root_url}/api/patients",
        json={"full_name": patient["name"], "contact_number": patient["phone"]},
        timeout=10,
    )
    assert legacy.status_code == 201, legacy.text
    assert legacy.json()["id"] == patient["patient_id"]
    assert legacy.json()["created"] is False
    assert legacy.json()["patient_access_token"] is None

    # SECURITY: re-posting with a DOB must not convert the existing record into
    # a verifiable identity. It returns the same row and leaves the DOB NULL.
    attempted = httpx.post(
        f"{backend.root_url}/api/patients",
        json={
            "full_name": patient["name"],
            "contact_number": patient["phone"],
            "date_of_birth": patient["dob"],
        },
        timeout=10,
    )
    assert attempted.status_code == 201, attempted.text
    assert attempted.json()["id"] == patient["patient_id"]
    assert attempted.json()["created"] is False
    assert attempted.json()["patient_access_token"] is None

    row = _query_one(
        backend,
        "SELECT date_of_birth FROM patients WHERE id = %s",
        (patient["patient_id"],),
    )
    assert row[0] is None

    # Voice verification still fails closed and asks for a human.
    still_blocked = await mcp.verify_identity(
        name=patient["name"], dob=patient["dob"], phone=patient["phone"]
    )
    assert still_blocked["ok"] is True, still_blocked
    assert still_blocked["data"]["verified"] is False, still_blocked
    assert still_blocked["data"].get("handoff_required") is True, still_blocked
    assert "token" not in still_blocked["data"]


async def test_anonymous_create_cannot_overwrite_existing_dob(mcp, backend) -> None:
    """An existing DOB is immutable through the public registration endpoint."""
    patient = _seed_patient(backend, CALLER)
    attempted = httpx.post(
        f"{backend.root_url}/api/patients",
        json={
            "full_name": patient["name"],
            "contact_number": patient["phone"],
            "date_of_birth": "2000-01-01",
        },
        timeout=10,
    )
    assert attempted.status_code == 201, attempted.text
    assert attempted.json()["id"] == patient["patient_id"]
    assert attempted.json()["created"] is False

    row = _query_one(
        backend,
        "SELECT date_of_birth FROM patients WHERE id = %s",
        (patient["patient_id"],),
    )
    assert str(row[0]) == patient["dob"]

    # The original DOB still verifies; the attempted replacement does not.
    await _verified_token(mcp, patient)
    rejected = await mcp.verify_identity(
        name=patient["name"], dob="2000-01-01", phone=patient["phone"]
    )
    assert rejected["ok"] is True, rejected
    assert rejected["data"]["verified"] is False, rejected
    assert "token" not in rejected["data"]


async def test_new_patient_with_dob_is_verifiable(mcp, backend) -> None:
    """A genuinely new record may enroll a DOB at creation and then verify."""
    phone = _phone()
    created = httpx.post(
        f"{backend.root_url}/api/patients",
        json={
            "full_name": "Fresh Enrollee",
            "contact_number": phone,
            "date_of_birth": "1995-09-09",
        },
        timeout=10,
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["created"] is True
    assert body["patient_access_token"]

    row = _query_one(
        backend,
        "SELECT date_of_birth FROM patients WHERE id = %s",
        (body["id"],),
    )
    assert str(row[0]) == "1995-09-09"

    verified = await mcp.verify_identity(
        name="Fresh Enrollee", dob="1995-09-09", phone=phone
    )
    assert verified["ok"] is True, verified
    assert verified["data"]["verified"] is True, verified
    assert verified["data"]["customer_id"] == str(body["id"])
    assert verified["data"]["token"]


async def test_auth_registered_patient_anonymous_dob_does_not_onboard(
    mcp, backend
) -> None:
    """A patient created through /api/auth/register also stays fail-closed."""
    phone = _phone()
    email = f"legacy-{uuid.uuid4().hex[:8]}@example.invalid"
    name = "Auth Patient"
    verification_token = secrets.token_urlsafe(32)
    _seed_email_verification(backend, email, verification_token)
    registered = httpx.post(
        f"{backend.root_url}/api/auth/register",
        json={
            "name": name,
            "email": email,
            "phone": phone,
            "password": "StrongPass123",
            "verification_token": verification_token,
        },
        timeout=10,
    )
    assert registered.status_code == 201, registered.text
    patient_id = registered.json()["user"]["patient_id"]
    assert patient_id

    blocked = await mcp.verify_identity(
        name=name, dob="1987-04-12", phone=phone
    )
    assert blocked["ok"] is True, blocked
    assert blocked["data"]["verified"] is False, blocked
    assert blocked["data"].get("handoff_required") is True, blocked

    attempted = httpx.post(
        f"{backend.root_url}/api/patients",
        json={
            "full_name": name,
            "contact_number": phone,
            "date_of_birth": "1987-04-12",
        },
        timeout=10,
    )
    assert attempted.status_code == 201, attempted.text
    assert attempted.json()["id"] == patient_id
    assert attempted.json()["created"] is False

    row = _query_one(
        backend,
        "SELECT date_of_birth FROM patients WHERE id = %s",
        (patient_id,),
    )
    assert row[0] is None
    still_blocked = await mcp.verify_identity(
        name=name, dob="1987-04-12", phone=phone
    )
    assert still_blocked["ok"] is True, still_blocked
    assert still_blocked["data"]["verified"] is False, still_blocked
    assert still_blocked["data"].get("handoff_required") is True, still_blocked


async def test_staff_enrollment_recovers_a_legacy_patient(mcp, backend) -> None:
    """Authenticated staff, not the anonymous endpoint, can enroll a NULL DOB."""
    from argon2 import PasswordHasher

    patient = _seed_patient(backend, CALLER, include_dob=False)
    email = f"admin-{uuid.uuid4().hex[:8]}@example.invalid"
    password = "StrongPass123"
    password_hash = PasswordHasher().hash(password)
    with psycopg.connect(backend.db_dsn, connect_timeout=5) as conn:
        conn.execute(
            """
            INSERT INTO users (
                email, password_hash, role, is_active,
                patient_id, dentist_id, created_at, updated_at
            ) VALUES (%s, %s, 'ADMIN', true, NULL, NULL, now(), now())
            """,
            (email, password_hash),
        )
        conn.commit()

    login = httpx.post(
        f"{backend.root_url}/api/auth/login",
        json={"email": email, "password": password},
        timeout=10,
    )
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]

    enrolled = httpx.patch(
        f"{backend.root_url}/api/admin/patients/{patient['patient_id']}/date-of-birth",
        headers={"Authorization": f"Bearer {token}"},
        json={"date_of_birth": patient["dob"]},
        timeout=10,
    )
    assert enrolled.status_code == 200, enrolled.text
    assert enrolled.json()["patient_id"] == patient["patient_id"]
    assert enrolled.json()["enrolled"] is True

    # The original contract now verifies successfully.
    await _verified_token(mcp, patient)


async def test_ambiguous_identity_fails_closed(mcp, backend) -> None:
    """Duplicate phone+name+DOB records are never resolved by picking one."""
    phone = _phone()
    digits = "".join(ch for ch in phone if ch.isdigit())[-10:]
    name = "Twin Patient"
    with psycopg.connect(backend.db_dsn, connect_timeout=5) as conn:
        for _ in range(2):
            conn.execute(
                """
                INSERT INTO patients (
                    full_name, contact_number, email, access_token_hash,
                    date_of_birth, phone_normalized, name_normalized,
                    created_at, updated_at
                ) VALUES (%s, %s, NULL, %s, %s, %s, %s, now(), now())
                """,
                (name, phone, "0" * 64, "1987-04-12", digits, name.lower()),
            )
        conn.commit()

    result = await mcp.verify_identity(name=name, dob="1987-04-12", phone=phone)
    assert result["ok"] is True, result
    assert result["data"]["verified"] is False, result
    assert result["data"].get("handoff_required") is True, result
    assert "token" not in result["data"]


async def test_mcp_rejects_ref_for_other_target_or_patient(mcp, backend) -> None:
    """The MCP layer enforces action + exact target; the gateway adds patient."""
    first = _seed_patient(backend, CALLER)
    second = _seed_patient(backend, OTHER)
    first_token, first_verified = await _verified_token(mcp, first)
    second_token, second_verified = await _verified_token(mcp, second)
    service, slots = await _service_and_slots(mcp)
    call_id = f"call-{uuid.uuid4().hex}"

    # Reference minted for slot B, used to book slot A: rejected before a write.
    wrong_target = await mcp.book_appointment(
        call_id=call_id,
        verification_token=first_token,
        service_id=str(service["id"]),
        slot_id=slots[0],
        idempotency_key=f"idem-{uuid.uuid4().hex}",
        confirmation_ref=_mint(
            call_id,
            "book",
            first_verified["customer_id"],
            _book_target(service["id"], slots[1]),
        ),
    )
    assert wrong_target["ok"] is False and wrong_target["status"] == 403, wrong_target

    # Reference minted for the second patient, used with the first patient's
    # token: the MCP forwards it (target matches) and the gateway rejects it.
    wrong_patient = await mcp.book_appointment(
        call_id=call_id,
        verification_token=first_token,
        service_id=str(service["id"]),
        slot_id=slots[0],
        idempotency_key=f"idem-{uuid.uuid4().hex}",
        confirmation_ref=_mint(
            call_id,
            "book",
            second_verified["customer_id"],
            _book_target(service["id"], slots[0]),
        ),
    )
    assert wrong_patient["ok"] is False and wrong_patient["status"] == 403, wrong_patient

    for person in (first, second):
        count = _query_one(
            backend,
            "SELECT count(*) FROM appointments WHERE patient_id = %s",
            (person["patient_id"],),
        )
        assert count[0] == 0

    # A same-target retry for the right patient still works with the same ref.
    good_ref = _mint(
        call_id,
        "book",
        first_verified["customer_id"],
        _book_target(service["id"], slots[0]),
    )
    booked = _ok(
        await mcp.book_appointment(
            call_id=call_id,
            verification_token=first_token,
            service_id=str(service["id"]),
            slot_id=slots[0],
            idempotency_key=f"idem-{uuid.uuid4().hex}",
            confirmation_ref=good_ref,
        )
    )
    # Same target but a *different* idempotency key is a second distinct
    # request: it must not silently create another appointment.
    duplicate_attempt = await mcp.book_appointment(
        call_id=call_id,
        verification_token=first_token,
        service_id=str(service["id"]),
        slot_id=slots[0],
        idempotency_key=f"idem-{uuid.uuid4().hex}",
        confirmation_ref=good_ref,
    )
    assert duplicate_attempt["ok"] is False, duplicate_attempt
    assert duplicate_attempt["status"] == 409, duplicate_attempt
    count = _query_one(
        backend,
        "SELECT count(*) FROM appointments WHERE patient_id = %s",
        (first["patient_id"],),
    )
    assert count[0] == 1
    assert booked["appointment_id"]


def test_production_rejects_known_confirmation_secret() -> None:
    """A shipped/known dev HMAC key must not boot a production gateway."""
    script = """
from app.core.config import Settings
base = dict(
    environment="production",
    database_url="postgresql://user:pass@127.0.0.1/db",
    jwt_secret_key="j" * 40,
)
for bad in ("dev-change-me", "change-me", "changeme", "secret", ""):
    try:
        Settings(**base, confirmation_secret=bad)
    except ValueError:
        pass
    else:
        raise SystemExit(f"accepted known secret: {bad!r}")
Settings(**base, confirmation_secret="c" * 40)
print("ok")
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BACKEND) + os.pathsep + env.get("PYTHONPATH", "")
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(BACKEND),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "ok" in result.stdout
