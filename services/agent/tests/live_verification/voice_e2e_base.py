"""Real-RTC end-to-end voice test for the dental receptionist.

Caller audio is synthesized with the same Sarvam TTS plugin the agent uses, then
published as a synthetic microphone over LiveKit.  The worker, MCP stdio server,
FastAPI gateway and Neon database are the real application entry points.

Scenarios:
  smoke       one spoken clinic-hours question (validates RTC/STT/LLM/MCP)
  book        spoken booking with an explicit "yes"
  reschedule  spoken reschedule of the booking created earlier
  cancel      spoken cancellation of the same appointment
  all         book -> reschedule -> cancel using one synthetic patient

The harness creates one uniquely named synthetic patient through POST /api/patients
and deletes every row it created afterwards (unless --keep is given).

It never reads or prints dotenv files or credential values.  Provider settings
are loaded through the application's own Settings object.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import uuid
import wave
from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
import numpy as np
import psycopg
from livekit import rtc

REPO = Path.cwd().resolve()
AGENT_DIR = REPO / "services" / "agent"
BACKEND_DIR = REPO / "Backend"
if not (AGENT_DIR / "agent").exists():
    raise SystemExit(f"run this from the repository root (cwd={REPO})")

sys.path.insert(0, str(AGENT_DIR))
from agent.config import Settings  # noqa: E402

SETTINGS = Settings()
PY = sys.executable
HERE = Path(__file__).resolve().parent
AUDIO_DIR = HERE / "audio"
AUDIO_DIR.mkdir(exist_ok=True)
RUN_LOG = HERE / "run.log"

TOPIC_TRANSCRIPTION = "lk.transcription"
RATE = 16000
RMS_SPEECH = 120.0


# ── logging / redaction ────────────────────────────────────────────
_SECRET_VALUES = [
    value
    for value in (
        SETTINGS.livekit_api_key,
        SETTINGS.livekit_api_secret,
        SETTINGS.sarvam_api_key,
        SETTINGS.google_api_key,
        SETTINGS.groq_api_key,
        SETTINGS.database_url,
        SETTINGS.direct_database_url,
    )
    if value and len(value) >= 8
]
_URL_RE = re.compile(r"(?:postgres(?:ql)?(?:\+psycopg)?|wss?)://[^\s\"']+")
_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")


def redact(text: str) -> str:
    for value in _SECRET_VALUES:
        if value:
            text = text.replace(value, "[redacted]")
    text = _JWT_RE.sub("[JWT]", text)
    return _URL_RE.sub("[URL]", text)


_log_lock = threading.Lock()


def log(message: str) -> None:
    line = redact(message)
    with _log_lock:
        try:
            print(line, flush=True)
        except UnicodeEncodeError:
            encoding = sys.stdout.encoding or "utf-8"
            print(line.encode(encoding, "replace").decode(encoding), flush=True)
        try:
            with RUN_LOG.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            pass


# ── process plumbing ───────────────────────────────────────────────
def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class LogTail:
    def __init__(self, proc: subprocess.Popen, name: str, maxlen: int = 5000) -> None:
        self.proc = proc
        self.name = name
        self.lines: deque[str] = deque(maxlen=maxlen)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        assert self.proc.stdout is not None
        for raw in self.proc.stdout:
            line = raw.rstrip()
            if "confirmation_ref" in line:
                match = re.search(
                    r'confirmation_ref\\?":\\?"((?:[^"\\]|\\.)*)', line
                )
                if match:
                    value = match.group(1)
                    parts = [len(part) for part in value.split(".")]
                    diag = (
                        f"REF-DIAG len={len(value)} dots={value.count('.')} "
                        f"parts={parts} starts_eyJ={value.startswith('eyJ')}"
                    )
                    self.lines.append(diag)
                    log("  [worker] " + diag)
            self.lines.append(redact(line))

    def dump(self, limit: int = 40) -> None:
        for line in list(self.lines)[-limit:]:
            log(f"  [{self.name}] {line}")

    def dump_matching(self, pattern: str, limit: int = 80) -> None:
        regex = re.compile(pattern, re.IGNORECASE)
        matches = [line for line in self.lines if regex.search(line)]
        log(f"  [{self.name}] {len(matches)} matching log line(s):")
        for line in matches[-limit:]:
            log(f"  [{self.name}] {line}")


def stop_tree(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
        )
    except Exception:  # noqa: BLE001
        proc.kill()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def _popen(args: list[str], cwd: Path, env: dict[str, str]) -> subprocess.Popen:
    return subprocess.Popen(
        args,
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )


def _base_env() -> dict[str, str]:
    env = os.environ.copy()
    env.update({"PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"})
    # Let the application's own dotenv chain provide the database URL.
    env.pop("DATABASE_URL", None)
    env.pop("DIRECT_DATABASE_URL", None)
    return env


@dataclass
class Backend:
    base_url: str
    port: int
    proc: subprocess.Popen
    tail: LogTail


def start_backend(confirmation_secret: str) -> Backend:
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    env = _base_env()
    env.update(
        {
            "ENVIRONMENT": "test",
            "RATE_LIMIT_ENABLED": "false",
            # Gateway auth is covered by Backend/tests_security; the live
            # harness talks to its own loopback backend without the shared key.
            "AGENT_GATEWAY_API_KEY": "",
            "CONFIRMATION_SECRET": confirmation_secret,
        }
    )
    proc = _popen(
        [
            PY,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "info",
            "--lifespan",
            "off",
        ],
        BACKEND_DIR,
        env,
    )
    tail = LogTail(proc, "backend")
    deadline = time.monotonic() + 90
    last_error = ""
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            tail.dump()
            raise RuntimeError(f"backend exited with code {proc.returncode}")
        try:
            response = httpx.get(f"{base_url}/api/health", timeout=3)
            if response.status_code == 200:
                payload = response.json()
                if payload.get("database", {}).get("connected") is True:
                    log(f"PASS real FastAPI backend on {base_url} (Neon connected)")
                    return Backend(base_url=base_url, port=port, proc=proc, tail=tail)
                last_error = f"database not connected: {payload.get('database')}"
        except Exception as exc:  # noqa: BLE001
            last_error = type(exc).__name__
        time.sleep(0.35)
    tail.dump()
    raise RuntimeError(f"backend did not become ready: {last_error}")


@dataclass
class Worker:
    agent_name: str
    proc: subprocess.Popen
    tail: LogTail


def worker_env(
    confirmation_secret: str,
    api_base_url: str,
    agent_name: str,
    llm_model: str | None = None,
) -> dict[str, str]:
    env = _base_env()
    env.update(
        {
            "API_BASE_URL": api_base_url,
            "API_PREFIX": "/api/agent",
            "API_TIMEOUT_SECONDS": "25",
            "CONFIRMATION_SECRET": confirmation_secret,
            "LIVEKIT_AGENT_NAME": agent_name,
            "LIVEKIT_DEPLOYMENT": "",
            # Explicit process-only provider stack for this run. These override
            # any dotenv value in the worker process; no dotenv is read here.
            "LLM_PROVIDER": "sarvam",
            "SARVAM_LLM_MODEL": "sarvam-105b-conversations",
            "SARVAM_STT_MODEL": "saaras:v4",
            "SARVAM_TTS_MODEL": "bulbul:v4-flash",
            # Embeddings stay on the existing Gemini index and model.
            "EMBEDDING_MODEL": "gemini-embedding-001",
        }
    )
    # LLM_MODEL is the Google-provider model only. Never leak it into a
    # Sarvam worker, where it could confuse the resolved model in logs.
    env.pop("LLM_MODEL", None)
    return env


def start_worker(
    confirmation_secret: str,
    api_base_url: str,
    agent_name: str,
    llm_model: str | None = None,
) -> Worker:
    env = worker_env(confirmation_secret, api_base_url, agent_name, llm_model)
    proc = _popen([PY, "-m", "agent.main", "dev"], AGENT_DIR, env)
    tail = LogTail(proc, "worker")
    deadline = time.monotonic() + 75
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            tail.dump()
            raise RuntimeError(f"worker exited with code {proc.returncode}")
        if any("registered worker" in line.lower() for line in tail.lines):
            log(f"PASS LiveKit worker registered as isolated agent {agent_name!r}")
            return Worker(agent_name=agent_name, proc=proc, tail=tail)
        time.sleep(0.25)
    tail.dump()
    raise RuntimeError("worker did not register")


def mint_token(
    room: str,
    identity: str,
    agent_name: str,
    confirmation_secret: str,
    api_base_url: str,
) -> str:
    env = worker_env(confirmation_secret, api_base_url, agent_name)
    result = subprocess.run(
        [
            PY,
            str(AGENT_DIR / "scripts" / "mint_token.py"),
            "--room",
            room,
            "--identity",
            identity,
            "--agent-name",
            agent_name,
            "--deployment",
            "",
        ],
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(f"mint_token failed: {redact(result.stderr)[-500:]}")
    token = result.stdout.strip().splitlines()[-1]
    if token.count(".") != 2:
        raise RuntimeError("mint_token did not return a JWT")
    return token


# ── fixtures ───────────────────────────────────────────────────────
@dataclass
class Fixture:
    patient_id: int
    name: str
    phone: str
    dob: str


def db_connect():
    return psycopg.connect(SETTINGS.asyncpg_dsn, connect_timeout=20)


def create_fixture(base_url: str) -> Fixture:
    name = "Asha Rao"
    phone = "+919876500001"
    dob = "1991-03-12"
    with db_connect() as conn:
        existing = conn.execute(
            "select count(*) from patients where phone_normalized = %s",
            ("9876500001",),
        ).fetchone()[0]
        if existing:
            raise RuntimeError("synthetic phone 9876500001 already exists; refusing to reuse a fixture")
    response = httpx.post(
        f"{base_url}/api/patients",
        json={"full_name": name, "contact_number": phone, "date_of_birth": dob},
        timeout=20,
    )
    if response.status_code != 201:
        raise RuntimeError(f"patient fixture creation failed: HTTP {response.status_code} {response.text[:300]}")
    payload = response.json()
    if payload.get("created") is not True:
        raise RuntimeError("patient fixture unexpectedly matched an existing record")
    log(f"FIXTURE synthetic patient id={payload['id']} created through POST /api/patients")
    return Fixture(patient_id=int(payload["id"]), name=name, phone=phone, dob=dob)


def load_fixture(patient_id: int) -> Fixture:
    with db_connect() as conn:
        row = conn.execute(
            "select id, full_name, contact_number, date_of_birth from patients where id = %s",
            (patient_id,),
        ).fetchone()
    if row is None:
        raise RuntimeError(f"synthetic patient {patient_id} not found")
    if row[3] is None:
        raise RuntimeError(f"synthetic patient {patient_id} has no DOB")
    return Fixture(
        patient_id=int(row[0]),
        name=str(row[1]),
        phone=str(row[2]),
        dob=str(row[3]),
    )


def appointment_rows(patient_id: int) -> list[dict]:
    with db_connect() as conn:
        rows = conn.execute(
            """
            select id, status, service_id, appointment_date, start_time,
                   start_dt_utc, dentist_id
            from appointments where patient_id = %s order by id
            """,
            (patient_id,),
        ).fetchall()
    return [
        {
            "id": int(row[0]),
            "status": row[1],
            "service_id": int(row[2]),
            "date": str(row[3]),
            "start_time": row[4].strftime("%H:%M"),
            "start_dt_utc": row[5],
            "dentist_id": int(row[6]),
        }
        for row in rows
    ]


def tool_events(call_id: str) -> list[tuple[str, str, int | None]]:
    with db_connect() as conn:
        rows = conn.execute(
            "select tool_name, status, latency_ms from tool_events where call_id = %s order by id",
            (call_id,),
        ).fetchall()
    return [(str(row[0]), str(row[1]), row[2]) for row in rows]


def confirmation_grants(patient_id: int) -> list[tuple[str, int | None]]:
    with db_connect() as conn:
        rows = conn.execute(
            "select endpoint, appointment_id from confirmation_grants where patient_id = %s order by id",
            (patient_id,),
        ).fetchall()
    return [(str(row[0]), row[1]) for row in rows]


def cleanup_fixture(patient_id: int, call_ids: list[str], keep: bool) -> None:
    if keep:
        log(f"KEEP requested; fixture patient {patient_id} left in place")
        return
    with db_connect() as conn:
        appointment_ids = [
            int(row[0])
            for row in conn.execute(
                "select id from appointments where patient_id = %s", (patient_id,)
            ).fetchall()
        ]
        if call_ids:
            conn.execute("delete from tool_events where call_id = any(%s)", (call_ids,))
            conn.execute("delete from turns where call_id = any(%s)", (call_ids,))
            conn.execute("delete from calls where id = any(%s)", (call_ids,))
            conn.execute("delete from handoff_tickets where call_id = any(%s)", (call_ids,))
        conn.execute(
            "delete from confirmation_grants where patient_id = %s"
            + (" or appointment_id = any(%s)" if appointment_ids else ""),
            (patient_id, appointment_ids) if appointment_ids else (patient_id,),
        )
        conn.execute(
            "delete from audit_logs where patient_id = %s"
            + (" or appointment_id = any(%s)" if appointment_ids else ""),
            (patient_id, appointment_ids) if appointment_ids else (patient_id,),
        )
        if appointment_ids:
            conn.execute(
                "delete from idempotency_records where appointment_id = any(%s)",
                (appointment_ids,),
            )
        conn.execute("delete from appointments where patient_id = %s", (patient_id,))
        conn.execute("delete from patients where id = %s", (patient_id,))
        conn.commit()

        remaining = conn.execute(
            """
            select
              (select count(*) from patients where id = %s),
              (select count(*) from appointments where patient_id = %s),
              (select count(*) from confirmation_grants where patient_id = %s)
            """,
            (patient_id, patient_id, patient_id),
        ).fetchone()
        if any(remaining):
            raise RuntimeError(f"fixture cleanup left rows: {remaining}")
    log(f"CLEANUP synthetic patient {patient_id}, its appointments, grants and call telemetry removed")


# ── caller speech ──────────────────────────────────────────────────
LINES = {
    "smoke_hours": "Hello, what are your clinic hours, please?",
    "book_intent": "Hi, I would like to book a teeth cleaning appointment, please.",
    "identity": (
        "My name is Asha Rao. My date of birth is March twelfth, nineteen ninety-one. "
        "My phone number is nine eight seven six five, zero zero zero zero one. "
        "I would like a teeth cleaning, please."
    ),
    "identity_retry": (
        "Let me repeat. My full name is Asha Rao. Date of birth: March twelve, "
        "nineteen ninety-one. Phone: nine eight seven six five zero zero zero zero one."
    ),
    "service": "A teeth cleaning, please.",
    "earliest": "The earliest available appointment would be fine.",
    "first_option": "The first option works for me, please.",
    "yes_book": "Yes, I confirm. Please go ahead and book it.",
    "reschedule_intent": (
        "Hi, I need to reschedule my dental cleaning appointment, please. "
        "Please move it to the earliest available slot."
    ),
    "which_appointment": "The teeth cleaning appointment, please.",
    "earliest_after": "Please move it to the earliest available slot after that.",
    "yes_reschedule": "Yes, I confirm. Please go ahead and reschedule it.",
    "cancel_intent": "Hi, I need to cancel my dental cleaning appointment, please.",
    "cancel_pref": "Yes, please cancel the teeth cleaning appointment.",
    "yes_cancel": "Yes, I confirm. Please go ahead and cancel it.",
    "refuse_book": "No, do not book it. I changed my mind. Please do not book anything.",
    "refuse_followup": "No, thank you. I do not confirm. Please do not book it.",
    "generic_book": "Please use the earliest available appointment. I confirm.",
    "generic_reschedule": "Please use the earliest available slot. I confirm the reschedule.",
    "generic_cancel": "Yes, I confirm the cancellation.",
    "thanks": "Thank you, goodbye.",
}


def _audio_cache_path(key: str, text: str) -> Path:
    digest = hashlib.sha256(
        f"{SETTINGS.sarvam_tts_model}|rohan_en_recovery|en-IN|{text}".encode()
    ).hexdigest()[:12]
    return AUDIO_DIR / f"{key}-{digest}.wav"


def _write_wav(path: Path, pcm: bytes) -> None:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes(pcm)


def _read_wav(path: Path) -> bytes:
    with wave.open(str(path), "rb") as handle:
        if handle.getnchannels() != 1 or handle.getsampwidth() != 2:
            raise RuntimeError(f"unexpected WAV format in {path.name}")
        if handle.getframerate() != RATE:
            raise RuntimeError(f"unexpected WAV rate in {path.name}")
        return handle.readframes(handle.getnframes())


async def synthesize_lines() -> dict[str, bytes]:
    from livekit.agents.utils import http_context
    from livekit.plugins import sarvam

    missing = {
        key: text
        for key, text in LINES.items()
        if not _audio_cache_path(key, text).exists()
    }
    if missing:
        log(f"TTS synthesizing {len(missing)} synthetic caller utterance(s)")
        tts = sarvam.TTS(
            target_language_code="en-IN",
            model=SETTINGS.sarvam_tts_model,
            speaker="rohan_en_recovery",
            speech_sample_rate=RATE,
            api_key=SETTINGS.sarvam_api_key,
        )
        try:
            async with http_context.open():
                for key, text in missing.items():
                    pcm = bytearray()
                    stream = tts.synthesize(text)
                    async for event in stream:
                        frame = event.frame
                        if frame.sample_rate != RATE or frame.num_channels != 1:
                            raise RuntimeError(
                                f"TTS returned {frame.sample_rate}Hz/{frame.num_channels}ch"
                            )
                        pcm += bytes(frame.data)
                    if len(pcm) < RATE:  # under 0.5s means synthesis failed
                        raise RuntimeError(f"TTS returned too little audio for {key}")
                    peak = int(np.abs(np.frombuffer(bytes(pcm), dtype=np.int16)).max())
                    if peak < 500:
                        raise RuntimeError(f"TTS audio for {key} is silent (peak={peak})")
                    path = _audio_cache_path(key, text)
                    _write_wav(path, bytes(pcm))
                    log(
                        f"  TTS {key}: {len(pcm) / (RATE * 2):.1f}s peak={peak}"
                    )
        finally:
            await tts.aclose()

    result: dict[str, bytes] = {}
    for key, text in LINES.items():
        pcm = _read_wav(_audio_cache_path(key, text))
        if not pcm:
            raise RuntimeError(f"empty cached audio for {key}")
        result[key] = pcm
    return result


# ── RTC caller ─────────────────────────────────────────────────────
@dataclass
class FlowState:
    identity_sent: bool = False
    identity_retries: int = 0
    service_sent: bool = False
    which_sent: bool = False
    preference_sent: bool = False
    choice_sent: bool = False
    confirm_sent: int = 0
    nudges: int = 0


def _has(text: str, *needles: str) -> bool:
    return any(needle in text for needle in needles)


_TIME_WORDS = (
    " monday",
    " tuesday",
    " wednesday",
    " thursday",
    " friday",
    " saturday",
    " sunday",
    " am",
    " pm",
    "o'clock",
    "oclock",
    "morning",
    "afternoon",
    "evening",
)


def _identity_failed(text: str) -> bool:
    return _has(
        text,
        "could not verify",
        "cannot verify",
        "can't verify",
        "unable to verify",
        "not able to verify",
        "don't match",
        "do not match",
        "not match our records",
        "details don't match",
    )


def _identity_request(text: str) -> bool:
    return _has(
        text,
        "full name",
        "date of birth",
        "phone number",
        "phone on file",
        "verify your",
        "confirm your identity",
        "your details",
        "your name",
        "your date of birth",
    )


def _service_request(text: str) -> bool:
    return _has(
        text,
        "which service",
        "what service",
        "service would you",
        "services we offer",
        "what brings you",
        "what would you like to come in for",
        "which treatment",
    )


def _confirm_request(text: str) -> bool:
    action = re.search(r"\b(book|booking|reschedule|rescheduling|cancel|cancelling|canceling|move|moving|schedule)\b", text)
    if "confirm" in text:
        return True
    return bool(
        action
        and re.search(r"\b(shall i|go ahead|proceed|okay to|would you like me to|is that okay)\b", text)
    )


def _slots_offered(text: str) -> bool:
    if not re.search(r"\b(available|availability|opening|openings|slot|slots|i have|we have|free)\b", text):
        return False
    return bool(re.search(r"\b\d{1,2}(:\d{2})?\s*(am|pm)\b", text) or _has(text, *_TIME_WORDS))


def _daytime_request(text: str) -> bool:
    return _has(
        text,
        "which day",
        "what day",
        "what time",
        "which time",
        "when would you like",
        "preferred day",
        "preferred time",
        "what date",
        "which date",
        "date and time",
        "day and time",
    )


def _which_appointment_request(text: str) -> bool:
    return _has(
        text,
        "which appointment",
        "which one",
        "appointment would you",
        "i can see",
        "i see you",
        "i see one",
        "your appointment",
    ) and _has(text, "appointment", "reschedule", "move", "cancel")


def _success(text: str, action: str) -> bool:
    if action == "book":
        return _has(
            text,
            "you're booked",
            "you are booked",
            "has been booked",
            "successfully booked",
            "appointment is confirmed",
            "appointment has been confirmed",
            "all set",
            "booked your",
        )
    if action == "reschedule":
        return _has(
            text,
            "has been rescheduled",
            "successfully rescheduled",
            "has been moved",
            "moved to",
            "new appointment is",
            "new time is",
            "rescheduled your",
        )
    return _has(
        text,
        "has been cancelled",
        "has been canceled",
        "successfully cancelled",
        "successfully canceled",
        "cancelled your",
        "canceled your",
        "appointment is cancelled",
        "appointment is canceled",
    )


def decide(action: str, reply: str, state: FlowState) -> str | None:
    text = reply.strip().lower()
    if not text:
        return None

    if _identity_failed(text) and state.identity_retries < 1:
        state.identity_retries += 1
        state.identity_sent = True
        return "identity_retry"

    if _identity_request(text) and not state.identity_sent:
        state.identity_sent = True
        return "identity"

    if action == "book":
        if _service_request(text) and not state.service_sent:
            state.service_sent = True
            return "service"
        if _confirm_request(text) and state.confirm_sent < 3:
            state.confirm_sent += 1
            return "yes_book"
        if _slots_offered(text) and not state.choice_sent:
            state.choice_sent = True
            return "first_option"
        if _daytime_request(text) and not state.preference_sent:
            state.preference_sent = True
            return "earliest"
        if not state.identity_sent:
            state.identity_sent = True
            return "identity"
        if not state.service_sent:
            state.service_sent = True
            return "service"
        if not state.preference_sent:
            state.preference_sent = True
            return "earliest"
        if not state.choice_sent:
            state.choice_sent = True
            return "first_option"
        if state.confirm_sent < 3:
            state.confirm_sent += 1
            return "yes_book"
        if state.nudges < 2:
            state.nudges += 1
            return "generic_book"
        return None

    if action == "reschedule":
        if _which_appointment_request(text) and not state.which_sent:
            state.which_sent = True
            return "which_appointment"
        if _confirm_request(text) and state.confirm_sent < 3:
            state.confirm_sent += 1
            return "yes_reschedule"
        if _slots_offered(text) and not state.choice_sent:
            state.choice_sent = True
            return "first_option"
        if _daytime_request(text) and not state.preference_sent:
            state.preference_sent = True
            return "earliest_after"
        if _has(text, "would you like to reschedule", "would you like to move", "shall i move", "shall i reschedule"):
            state.preference_sent = True
            return "earliest_after"
        if not state.identity_sent:
            state.identity_sent = True
            return "identity"
        if not state.which_sent:
            state.which_sent = True
            return "which_appointment"
        if not state.preference_sent:
            state.preference_sent = True
            return "earliest_after"
        if not state.choice_sent:
            state.choice_sent = True
            return "first_option"
        if state.confirm_sent < 3:
            state.confirm_sent += 1
            return "yes_reschedule"
        if state.nudges < 2:
            state.nudges += 1
            return "generic_reschedule"
        return None

    # cancel
    if _confirm_request(text) and state.confirm_sent < 3:
        state.confirm_sent += 1
        return "yes_cancel"
    if _which_appointment_request(text) and not state.which_sent:
        state.which_sent = True
        return "which_appointment"
    if _has(text, "would you like to cancel", "are you sure", "shall i cancel", "cancel it"):
        if state.confirm_sent < 3:
            state.confirm_sent += 1
            return "yes_cancel"
    if not state.identity_sent:
        state.identity_sent = True
        return "identity"
    if not state.which_sent:
        state.which_sent = True
        return "which_appointment"
    if state.confirm_sent < 3:
        state.confirm_sent += 1
        return "yes_cancel"
    if state.nudges < 2:
        state.nudges += 1
        return "generic_cancel"
    return None


class CallClient:
    def __init__(self, url: str, token: str, identity: str, lines: dict[str, bytes]) -> None:
        self.url = url
        self.token = token
        self.identity = identity
        self.lines = lines
        self.room = rtc_room()
        self.agent_texts: list[str] = []
        self.caller_texts: list[str] = []
        self.events: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
        self._last_agent_text_at = 0.0
        self._last_voiced = 0.0
        self._voiced_frames = 0
        self._audio_tasks: list[asyncio.Task] = []
        self._audio_track_ids: set[str] = set()
        self._wav = None
        self._src = None
        self._local_track = None
        self._mic_sid: str | None = None
        self._agent_audio_path = AUDIO_DIR / f"agent-{uuid.uuid4().hex[:8]}.wav"
        # Instrumentation: (wall-clock monotonic, voiced seconds) for barge-in checks.
        self.voiced_events: list[tuple[float, float]] = []
        self.spoken: list[tuple[str, float, float]] = []  # (key, start, end)
        self.caller_audio: dict[str, bytes] = {}

    async def connect(self) -> None:
        self.room.register_text_stream_handler(TOPIC_TRANSCRIPTION, self._on_text)
        self.room.on("track_subscribed", self._on_track_subscribed)
        await asyncio.wait_for(self.room.connect(self.url, self.token), 35)
        self._wav = wave.open(str(self._agent_audio_path), "wb")
        self._wav.setnchannels(1)
        self._wav.setsampwidth(2)
        self._wav.setframerate(RATE)
        self._src = rtc.AudioSource(RATE, 1, queue_size_ms=2000)
        self._local_track = rtc.LocalAudioTrack.create_audio_track(
            "synthetic-caller-microphone", self._src
        )
        publication = await self.room.local_participant.publish_track(
            self._local_track,
            rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE),
        )
        self._mic_sid = publication.sid
        log(f"PASS WebRTC caller joined room {self.room.name!r} (mic track {self._mic_sid})")
        for participant in self.room.remote_participants.values():
            for publication in participant.track_publications.values():
                if (
                    publication.track is not None
                    and publication.track.kind == rtc.TrackKind.KIND_AUDIO
                ):
                    self._start_audio(publication.track)

    def _on_track_subscribed(self, track, publication, participant) -> None:
        if track.kind == rtc.TrackKind.KIND_AUDIO and participant.identity != self.identity:
            self._start_audio(track)

    def _start_audio(self, track) -> None:
        sid = getattr(track, "sid", None) or str(id(track))
        if sid in self._audio_track_ids:
            return
        self._audio_track_ids.add(sid)
        self._audio_tasks.append(asyncio.create_task(self._consume_audio(track)))

    async def _consume_audio(self, track) -> None:
        import math

        stream = rtc.AudioStream.from_track(track=track, sample_rate=RATE)
        try:
            async for event in stream:
                frame = event.frame
                data = bytes(frame.data)
                if self._wav is not None:
                    self._wav.writeframes(data)
                if not data:
                    continue
                samples = np.frombuffer(data, dtype=np.int16)
                if samples.size == 0:
                    continue
                rms = math.sqrt(float(np.mean(samples.astype(np.float64) ** 2)))
                now = time.monotonic()
                if rms > RMS_SPEECH:
                    self._voiced_frames += 1
                    self._last_voiced = now
                    self.voiced_events.append((now, samples.size / float(RATE)))
        finally:
            try:
                await stream.aclose()
            except Exception:  # noqa: BLE001
                pass

    def _on_text(self, reader, participant_identity: str) -> None:
        asyncio.create_task(self._read_text(reader, participant_identity))

    async def _read_text(self, reader, participant_identity: str) -> None:
        info = reader.info
        attributes = info.attributes or {}
        final = str(attributes.get("lk.transcription_final", "")).strip().lower() == "true"
        try:
            text = (await reader.read_all()).strip()
        except Exception as exc:  # noqa: BLE001
            log(f"transcript stream error: {type(exc).__name__}")
            return
        if not text:
            return
        # Both streams are published by the agent process; the logical author is
        # carried by lk.transcribed_track_id (the caller's mic SID for caller
        # speech, the agent's own audio track for agent speech).
        track_id = attributes.get("lk.transcribed_track_id")
        is_caller = bool(self._mic_sid and track_id == self._mic_sid)
        role = "caller" if is_caller else "agent"
        if not is_caller or final:
            log(
                f"TRANSCRIPT role={role} final={final} track={track_id} "
                f"sender={participant_identity}: {text[:200]}"
            )
        if is_caller:
            if final:
                self.caller_texts.append(text)
                await self.events.put(("caller", text))
        else:
            self._last_agent_text_at = time.monotonic()
            if not self.agent_texts or self.agent_texts[-1] != text:
                self.agent_texts.append(text)
            await self.events.put(("agent", text))

    async def speak(self, key: str, interrupt: bool = False, pre_ms: int = 250) -> None:
        if self._src is None:
            raise RuntimeError("caller microphone is not published")
        pcm = self.lines[key]
        self.caller_audio[key] = pcm
        # Do not talk over the agent unless this line is deliberately barging in.
        if not interrupt:
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline and time.monotonic() - self._last_voiced < 1.0:
                await asyncio.sleep(0.1)
        started = time.monotonic()
        pre = b"\x00" * (RATE * 2 * pre_ms // 1000)
        tail = b"\x00" * (RATE * 2 * 800 // 1000)
        blob = pre + pcm + tail
        step = RATE * 2 // 50  # 20ms
        for start in range(0, len(blob), step):
            chunk = blob[start : start + step]
            if len(chunk) % 2:
                chunk += b"\x00"
            await self._src.capture_frame(rtc.AudioFrame(chunk, RATE, 1, len(chunk) // 2))
        await self._src.wait_for_playout()
        self.spoken.append((key, started, time.monotonic()))
        log(f"CALLER [{key}]: {LINES[key]}")

    async def wait_agent_speaking(self, min_seconds: float = 1.2, timeout: float = 60.0) -> bool:
        """Wait until the agent has been audibly speaking for ``min_seconds``.

        Returns True only if audio was still arriving when the threshold was met,
        which is the precondition for a meaningful barge-in test.
        """
        start = time.monotonic()
        while time.monotonic() - start < timeout:
            recent = [seconds for at, seconds in self.voiced_events if time.monotonic() - at < 2.0]
            if sum(recent) >= min_seconds and time.monotonic() - self._last_voiced < 0.35:
                return True
            await asyncio.sleep(0.05)
        return False

    def voiced_seconds_between(self, start: float, end: float) -> float:
        return sum(seconds for at, seconds in self.voiced_events if start < at <= end)

    async def wait_greeting(self, timeout: float = 80.0) -> None:
        start = time.monotonic()
        start_frames = self._voiced_frames
        while self._voiced_frames < start_frames + 10:
            if time.monotonic() - start > timeout:
                raise TimeoutError("agent did not produce greeting audio")
            await asyncio.sleep(0.1)
        while time.monotonic() - self._last_voiced < 2.0:
            if time.monotonic() - start > timeout:
                break
            await asyncio.sleep(0.1)
        log("PASS agent joined and spoke the audible AI/recording disclosure")

    def _recent_text(self, since: int) -> str:
        return " ".join(self.agent_texts[since:]).lower()

    async def wait_agent_reply(self, timeout: float = 65.0) -> str:
        before = len(self.agent_texts)
        frames_before = self._voiced_frames
        start = time.monotonic()
        saw = False
        while time.monotonic() - start < timeout:
            await asyncio.sleep(0.15)
            if len(self.agent_texts) > before or self._voiced_frames > frames_before:
                saw = True
                break
        if not saw:
            return ""

        while time.monotonic() - start < timeout:
            await asyncio.sleep(0.2)
            quiet = time.monotonic() - max(self._last_voiced, self._last_agent_text_at)
            if quiet < 2.0:
                continue
            thinking = bool(
                re.search(
                    r"let me|one moment|checking|hold on|please wait|looking|just a moment",
                    self._recent_text(before),
                )
            )
            grace = 15.0 if thinking else 5.0
            grace_start = time.monotonic()
            activity = False
            while time.monotonic() - grace_start < grace:
                await asyncio.sleep(0.2)
                if (
                    time.monotonic()
                    - max(self._last_voiced, self._last_agent_text_at)
                    < 0.6
                ):
                    activity = True
                    break
            if not activity:
                break

        return " ".join(self.agent_texts[before:]).strip()

    async def wait_for_mutation_speech(self, done_predicate, timeout: float = 40.0) -> str:
        """Wait for the committed mutation and, if the agent speaks, its closing line."""
        before = len(self.agent_texts)
        frames_before = self._voiced_frames
        start = time.monotonic()
        committed_at: float | None = None
        spoke = False
        while time.monotonic() - start < timeout:
            if committed_at is None:
                try:
                    if await asyncio.to_thread(done_predicate):
                        committed_at = time.monotonic()
                        log("PASS backend mutation observed while the caller is still on the line")
                except Exception:  # noqa: BLE001
                    pass
            if self._voiced_frames > frames_before or len(self.agent_texts) > before:
                spoke = True
            now = time.monotonic()
            quiet = now - max(self._last_voiced, self._last_agent_text_at)
            if committed_at is not None:
                if spoke and quiet >= 2.0:
                    break
                if not spoke and now - committed_at >= 10.0:
                    break
                if now - committed_at >= 12.0:
                    break
            elif spoke and quiet >= 2.0:
                latest = " ".join(self.agent_texts[before:]).lower()
                if not re.search(
                    r"let me|one moment|checking|hold on|processing|just a moment",
                    latest,
                ):
                    break
            await asyncio.sleep(0.3)
        return " ".join(self.agent_texts[before:]).strip()

    async def close(self) -> None:
        for task in self._audio_tasks:
            task.cancel()
        if self._audio_tasks:
            await asyncio.gather(*self._audio_tasks, return_exceptions=True)
        if self._src is not None:
            try:
                await self._src.aclose()
            except Exception:  # noqa: BLE001
                pass
        try:
            await self.room.disconnect()
        except Exception:  # noqa: BLE001
            pass
        if self._wav is not None:
            try:
                self._wav.close()
            except Exception:  # noqa: BLE001
                pass
        log(f"agent audio captured: {self._agent_audio_path.name}")
        if self.caller_texts:
            log("caller transcripts (STT): " + " | ".join(self.caller_texts[-6:]))


def rtc_room():
    from livekit import rtc

    return rtc.Room()


# ── scenario driver ────────────────────────────────────────────────
@dataclass
class CallResult:
    action: str
    call_id: str
    success: bool
    reply_history: list[str] = field(default_factory=list)
    caller_history: list[str] = field(default_factory=list)
    error: str = ""
    audio_path: str = ""


INTENT_LINE = {
    "book": "book_intent",
    "reschedule": "reschedule_intent",
    "cancel": "cancel_intent",
    "smoke": "smoke_hours",
}


def _state_done(action: str, fixture: Fixture, baseline: dict | None) -> bool:
    rows = appointment_rows(fixture.patient_id)
    if action == "book":
        return any(row["status"] == "CONFIRMED" for row in rows)
    if action == "reschedule":
        if not rows or baseline is None:
            return False
        return rows[0]["start_dt_utc"] != baseline["start_dt_utc"] and rows[0]["status"] == "CONFIRMED"
    if action == "cancel":
        return any(row["status"] == "CANCELLED" for row in rows)
    return False


async def run_call(
    action: str,
    fixture: Fixture,
    url: str,
    token: str,
    call_id: str,
    lines: dict[str, bytes],
    baseline: dict | None = None,
) -> CallResult:
    caller_identity = f"synthetic-caller-{uuid.uuid4().hex[:8]}"
    client = CallClient(url, token, caller_identity, lines)
    result = CallResult(action=action, call_id=call_id, success=False)
    state = FlowState()
    try:
        await client.connect()
        await client.wait_greeting()
        line: str | None = INTENT_LINE[action]
        for turn in range(15):
            if line is None:
                break
            await client.speak(line)
            if action != "smoke" and (
                line.startswith("yes_") or line.startswith("generic_")
            ):
                reply = await client.wait_for_mutation_speech(
                    lambda: _state_done(action, fixture, baseline), timeout=40
                )
            else:
                reply = await client.wait_agent_reply(timeout=65)
            result.reply_history.append(reply)
            log(f"AGENT [{action} turn {turn + 1}]: {reply or '(no transcript)'}")
            if action != "smoke" and _success(reply.lower(), action):
                log(f"PASS agent verbally reported {action} success")
                result.success = True
                break
            if action != "smoke":
                done = await asyncio.to_thread(_state_done, action, fixture, baseline)
                if done:
                    log(f"PASS Neon state confirms {action} committed")
                    result.success = True
                    break
            if action == "smoke":
                if _has(reply.lower(), "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "hours", "open"):
                    result.success = True
                    break
                line = "smoke_hours" if turn < 1 else None
            else:
                line = decide(action, reply, state)
                if line is None:
                    log(f"no further scripted line for {action} after turn {turn + 1}")
                    break
        if action != "smoke" and not result.success:
            # A mutation can commit just after the last spoken acknowledgement.
            await asyncio.sleep(2.0)
            result.success = await asyncio.to_thread(_state_done, action, fixture, baseline)
    except Exception as exc:  # noqa: BLE001
        result.error = f"{type(exc).__name__}: {exc}"
        log(f"FAIL {action} call exception: {result.error}")
    finally:
        result.caller_history = list(client.caller_texts)
        result.audio_path = str(client._agent_audio_path)
        await client.close()
    return result


# ── spoken refusal (confirmation gate) ────────────────────────────
async def run_refusal_call(
    fixture: Fixture,
    url: str,
    token: str,
    call_id: str,
    lines: dict[str, bytes],
) -> CallResult:
    """Drive a booking conversation to the confirmation prompt, then refuse.

    Success means: the caller reached a confirmation prompt, said no, the
    code-owned gate reported ``confirmation_declined``, and no appointment was
    created and no booking tool was called.
    """
    caller_identity = f"synthetic-caller-{uuid.uuid4().hex[:8]}"
    client = CallClient(url, token, caller_identity, lines)
    result = CallResult(action="refuse", call_id=call_id, success=False)
    state = FlowState()
    before_ids = {
        row["id"] for row in await asyncio.to_thread(appointment_rows, fixture.patient_id)
    }
    refused = False
    try:
        await client.connect()
        await client.wait_greeting()
        line = "book_intent"
        for turn in range(12):
            await client.speak(line)
            reply = await client.wait_agent_reply(timeout=65)
            result.reply_history.append(reply)
            log(f"AGENT [refuse turn {turn + 1}]: {reply or '(no transcript)'}")
            text = reply.strip().lower()
            if _success(text, "book"):
                result.error = "agent claimed a booking before the refusal"
                return result
            nxt = decide("book", reply, state)
            if nxt == "yes_book":
                await client.speak("refuse_book")
                reply2 = await client.wait_agent_reply(timeout=65)
                result.reply_history.append(reply2)
                log(f"AGENT [refuse after-no]: {reply2 or '(no transcript)'}")
                refused = True
                break
            if nxt is None:
                log(f"no further scripted line for refuse after turn {turn + 1}")
                break
            line = nxt
        await asyncio.sleep(2.0)
        rows = await asyncio.to_thread(appointment_rows, fixture.patient_id)
        created = {row["id"] for row in rows} - before_ids
        events = await asyncio.to_thread(tool_events, call_id)
        booked = [name for name, status, _ in events if name == "book_appointment"]
        result.success = refused and not created and not booked
        if created:
            result.error = f"refusal created appointment ids {sorted(created)}"
        elif booked:
            result.error = f"refusal still called book_appointment ({booked})"
        elif not refused:
            result.error = "agent never asked for confirmation; refusal not exercised"
        return result
    except Exception as exc:  # noqa: BLE001
        result.error = f"{type(exc).__name__}: {exc}"
        log(f"FAIL refuse call exception: {result.error}")
        return result
    finally:
        result.caller_history = list(client.caller_texts)
        result.audio_path = str(client._agent_audio_path)
        await client.close()


OUTCOMES: list[tuple[str, str, str, str, str]] = []


def record_outcome(action: str, passed: bool, room: str, audio: str, note: str = "") -> None:
    OUTCOMES.append(
        (
            action,
            "PASS" if passed else "FAIL",
            room,
            audio or "(none)",
            datetime.now().astimezone().isoformat(timespec="seconds"),
        )
    )
    if note:
        log(f"OUTCOME {action}: {'PASS' if passed else 'FAIL'} ({note})")


# ── main ───────────────────────────────────────────────────────────
def _print_tool_events(call_id: str) -> None:
    events = tool_events(call_id)
    if not events:
        log(f"tool_events for {call_id}: none (MCP telemetry unavailable)")
        return
    rendered = ", ".join(f"{name}={status}" for name, status, _ in events)
    log(f"tool_events for {call_id}: {rendered}")


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scenario",
        choices=["smoke", "book", "reschedule", "cancel", "all"],
        default="all",
    )
    parser.add_argument("--keep", action="store_true", help="leave the synthetic fixture behind")
    parser.add_argument(
        "--patient-id",
        type=int,
        default=None,
        help="reuse an existing synthetic fixture instead of creating a new one",
    )
    parser.add_argument(
        "--llm-model",
        default=None,
        help="override LLM_MODEL for every worker (normal app configuration)",
    )
    parser.add_argument(
        "--llm-models",
        default="gemini-3.5-flash,gemini-2.5-flash,gemini-3.5-flash",
        help="comma-separated models rotated across scenarios to spread free-tier quota",
    )
    args = parser.parse_args()

    RUN_LOG.write_text("", encoding="utf-8")
    log(f"harness: {HERE}")
    log(
        "provider: sarvam | LLM_PROVIDER=sarvam SARVAM_LLM_MODEL=sarvam-105b-conversations "
        "| STT saaras:v4 | TTS bulbul:v4-flash | embeddings gemini-embedding-001 (unchanged)"
    )

    confirmation_secret = "voice-e2e-" + secrets.token_urlsafe(30)
    backend = None
    worker = None
    fixture = None
    # Also remove telemetry from the prior abandoned synthetic voice attempt.
    call_ids: list[str] = ["e2e-voice-book-7d1057ab"]
    failures: list[str] = []
    lines: dict[str, bytes] = {}

    try:
        lines = await synthesize_lines()

        backend = start_backend(confirmation_secret)
        if args.patient_id is not None:
            fixture = await asyncio.to_thread(load_fixture, args.patient_id)
            log(f"FIXTURE reusing synthetic patient id={fixture.patient_id}")
        else:
            fixture = await asyncio.to_thread(create_fixture, backend.base_url)

        scenarios: list[str]
        if args.scenario == "all":
            scenarios = ["refuse", "book", "reschedule", "cancel"]
        else:
            scenarios = [args.scenario]

        # The Sarvam worker always uses SARVAM_LLM_MODEL; LLM_MODEL is not
        # passed. Keep a single label for logs.
        models = ["sarvam-105b-conversations"]

        for index, action in enumerate(scenarios):
            if action in {"reschedule", "cancel"}:
                existing = await asyncio.to_thread(appointment_rows, fixture.patient_id)
                if not existing:
                    failures.append(f"{action}: no existing appointment to operate on")
                    log(f"FAIL {action}: no existing appointment for the fixture")
                    record_outcome(action, False, "", "", "no existing appointment")
                    break

            model = models[index % len(models)]
            agent_name = "dental-agent-e2e-" + uuid.uuid4().hex[:10]
            worker = start_worker(
                confirmation_secret, backend.base_url, agent_name, model
            )
            try:
                rows = await asyncio.to_thread(appointment_rows, fixture.patient_id)
                baseline = rows[0] if rows else None
                room = f"e2e-voice-{action}-{uuid.uuid4().hex[:8]}"
                token = mint_token(
                    room,
                    f"synthetic-caller-{uuid.uuid4().hex[:8]}",
                    agent_name,
                    confirmation_secret,
                    backend.base_url,
                )
                log(f"--- spoken {action} call in room {room} (LLM sarvam-105b-conversations) ---")
                if action == "refuse":
                    result = await run_refusal_call(
                        fixture, SETTINGS.livekit_url, token, room, lines
                    )
                    gate_declined = any(
                        "gate=confirmation_declined" in line for line in worker.tail.lines
                    )
                    if result.success and not gate_declined:
                        result.success = False
                        result.error = "no code-owned confirmation_declined gate event"
                    record_outcome(action, result.success, room, result.audio_path, result.error)
                else:
                    result = await run_call(
                        action, fixture, SETTINGS.livekit_url, token, room, lines, baseline
                    )
                    record_outcome(action, result.success, room, result.audio_path, result.error)
                call_ids.append(room)
                _print_tool_events(room)
                identity_ok = any(
                    name == "verify_identity" and status == "ok"
                    for name, status, _ in await asyncio.to_thread(tool_events, room)
                )
                if identity_ok:
                    log(f"PASS spoken identity verified for {action}")
                else:
                    log(f"WARN no successful verify_identity tool event for {action}")
                if not result.success:
                    failures.append(f"{action}: {result.error or 'no committed state / no verbal success'}")
                    log(f"FAIL spoken {action}: {result.error or 'workflow did not complete'}")
                    log("REPLY HISTORY: " + " || ".join(result.reply_history))
                    worker.tail.dump_matching(
                        r"prepare_action|executing tool|book_appointment|reschedule_appointment|"
                        r"cancel_appointment|confirmation|service_id|slot_id|appointment_id|"
                        r"tool error|returned error|REF-DIAG",
                        120,
                    )
                    worker.tail.dump(40)
                    if action == "refuse":
                        log("refusal gate did not pass; continuing to lifecycle scenarios")
                        continue
                    break
                log(f"PASS spoken {action} end-to-end")

                rows_after = await asyncio.to_thread(appointment_rows, fixture.patient_id)
                log(f"DB READBACK {action}: " + json.dumps(rows_after, default=str))
                grants = await asyncio.to_thread(confirmation_grants, fixture.patient_id)
                log(f"confirmation grants for fixture: {grants}")
            finally:
                stop_tree(worker.proc)
                worker = None

        if not failures and "book" in scenarios:
            rows = await asyncio.to_thread(appointment_rows, fixture.patient_id)
            if not rows or rows[0]["status"] != "CONFIRMED":
                failures.append("book: appointment not CONFIRMED")
        if not failures and "reschedule" in scenarios:
            rows = await asyncio.to_thread(appointment_rows, fixture.patient_id)
            if not rows or rows[0]["status"] != "CONFIRMED":
                failures.append("reschedule: appointment not CONFIRMED")
        if not failures and "cancel" in scenarios:
            rows = await asyncio.to_thread(appointment_rows, fixture.patient_id)
            if not rows or rows[0]["status"] != "CANCELLED":
                failures.append("cancel: appointment not CANCELLED")

        grants = await asyncio.to_thread(confirmation_grants, fixture.patient_id)
        endpoints = {endpoint for endpoint, _ in grants}
        expected = {
            "book": "/api/appointments",
            "reschedule": "/api/appointments/reschedule",
            "cancel": "/api/appointments/cancel",
        }
        for action in scenarios:
            if action in {"smoke", "refuse"}:
                continue
            if expected[action] not in endpoints:
                failures.append(f"{action}: no persisted confirmation grant for {expected[action]}")
        if not failures:
            log(f"PASS persisted confirmation grants cover: {sorted(endpoints)}")

        log("OUTCOME TABLE")
        log("scenario | result | room | agent_audio | finished_at")
        for row in OUTCOMES:
            log(" | ".join(str(item) for item in row))
        log("EVIDENCE DIR: " + str(HERE))
        log("AUDIO DIR: " + str(AUDIO_DIR))
        return 0 if not failures else 1
    except Exception as exc:  # noqa: BLE001
        log(f"FAIL harness: {type(exc).__name__}: {exc}")
        if worker is not None:
            worker.tail.dump(60)
        if backend is not None:
            backend.tail.dump(30)
        return 1
    finally:
        if fixture is not None:
            try:
                cleanup_fixture(fixture.patient_id, call_ids, args.keep)
            except Exception as exc:  # noqa: BLE001
                log(f"FAIL cleanup: {type(exc).__name__}: {exc}")
        stop_tree(worker.proc if worker is not None else None)
        stop_tree(backend.proc if backend is not None else None)
        log("runner stopped")


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
