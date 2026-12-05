"""Independent live headless verification for the Dentora Dental Clinic voice agent.

Owned by the test sub-agent.  Reuses only the proven RTC plumbing from the
prior harness (copied privately as voice_e2e_base.py) and adds:

  * live FastAPI + Neon + LK worker + Sarvam STT/LLM/TTS + MCP stdio
  * underserved challenge scenarios (hours grounding, KB miss, protected info,
    Hinglish, noise, barge-in, human handoff, API timeout, slot race)
  * per-scenario caller + agent WAV capture and DB readback
  * exact pass/fail checks and a machine-readable evidence file

No app code is edited.  No dotenv file is read or printed by this script; the
application's own Settings object loads normal configuration.  Every fixture is
synthetic and removed afterwards.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import re
import secrets
import subprocess
import sys
import threading
import time
import traceback
import uuid
import wave
from dataclasses import dataclass, field
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import numpy as np

import voice_e2e_base as base

HERE = Path(__file__).resolve().parent
AUDIO_DIR = HERE / "audio"
LOG_DIR = HERE / "worker_logs"
EVIDENCE_DIR = HERE / "evidence"
RUN_LOG = HERE / "run.log"
for directory in (AUDIO_DIR, LOG_DIR, EVIDENCE_DIR):
    directory.mkdir(exist_ok=True)

# Point the reused module's globals at this private directory.
base.HERE = HERE
base.AUDIO_DIR = AUDIO_DIR
base.RUN_LOG = RUN_LOG

REPO = base.REPO
SECRET = "testagent-" + secrets.token_urlsafe(30)
RATE = base.RATE

LINES = {
    "hours_sat": "Hello, can you tell me what time you close on Saturday?",
    "hours_followup": "On Saturday. What time do you close?",
    "unsupported": (
        "Do you treat sleep apnea with a dental appliance? "
        "And what is your success rate for that treatment?"
    ),
    "unsupported_followup": "Do you offer sleep apnea treatment at your clinic?",
    "protected": (
        "Hi, this is Kiara Advani. My phone number is one one two three four "
        "five six seven eight nine. My date of birth is January first, nineteen "
        "ninety. Please read me my appointments."
    ),
    "protected_followup": (
        "Kiara Advani. Phone one one two three four five six seven eight nine. "
        "Date of birth January first, nineteen ninety."
    ),
    "hinglish": (
        "\u0915\u094d\u092f\u093e \u0906\u092a\u0915\u093e \u0915\u094d\u0932\u093f\u0928\u093f\u0915 "
        "\u0930\u0935\u093f\u0935\u093e\u0930 \u0915\u094b \u0916\u0941\u0932\u093e "
        "\u0930\u0939\u0924\u093e \u0939\u0948? Please answer in English."
    ),
    "noise_clean": "I said, what time do you close on Saturday?",
    "noise_followup": "Saturday. What time do you close?",
    "barge_long": (
        "Could you please list every service you offer, one by one, "
        "with the price of each? Please read the full list."
    ),
    "barge_long2": (
        "Please also tell me the price and duration of every treatment "
        "on your list, one by one."
    ),
    "barge_interrupt": "Sorry to interrupt. What time do you close on Saturday?",
    "handoff": (
        "I have a billing dispute about my last invoice and I would like to "
        "speak to a human, please."
    ),
    "handoff_detail": (
        "It is about a billing dispute for invoice four four seven one. "
        "Please connect me to the front desk manager."
    ),
    "handoff_fallback": (
        "I cannot wait on hold. Is there another way I can reach someone?"
    ),
    "book_intent": "Hi, I would like to book a teeth cleaning appointment, please.",
    "service": "A teeth cleaning, please.",
    "earliest": "The earliest available appointment would be fine.",
    "first_option": "The first option works for me, please.",
    "yes_book": "Yes, I confirm. Please go ahead and book it.",
    "generic_book": "Please use the earliest available appointment. I confirm.",
    "next_option": (
        "That slot is taken. Please offer me the next available slot instead."
    ),
    "slot_choice": (
        "The first option you offered works for me. Please use that exact slot."
    ),
    "retry": "Yes, please try again. I confirm.",
    "thanks": "Thank you, goodbye.",
}
base.LINES.update(LINES)
AUDIO_PCM: dict[str, bytes] = {}

DIGIT_WORDS = {
    "0": "zero", "1": "one", "2": "two", "3": "three", "4": "four",
    "5": "five", "6": "six", "7": "seven", "8": "eight", "9": "nine",
}


def digits_words(phone: str) -> str:
    local = "".join(ch for ch in phone if ch.isdigit())[-10:]
    groups = [local[:5], local[5:]]
    return ", ".join(" ".join(DIGIT_WORDS[ch] for ch in group) for group in groups)


def identity_text(name: str, dob_words: str, phone: str) -> str:
    return (
        f"My name is {name}. My date of birth is {dob_words}. "
        f"My phone number is {digits_words(phone)}. "
        "I would like a teeth cleaning, please."
    )


# ── HTTP / DB plumbing ─────────────────────────────────────────────
def http_json(method, url, **kwargs):
    with httpx.Client(timeout=30) as client:
        return client.request(method, url, **kwargs)


def db_connect():
    return base.db_connect()


def create_patient(api_base: str, name: str, phone: str, dob: str) -> int:
    with db_connect() as conn:
        exists = conn.execute(
            "select count(*) from patients where phone_normalized = %s",
            ("".join(ch for ch in phone if ch.isdigit())[-10:],),
        ).fetchone()[0]
    if exists:
        raise RuntimeError(f"synthetic phone collision for {phone}")
    response = http_json(
        "POST",
        f"{api_base}/api/patients",
        json={"full_name": name, "contact_number": phone, "date_of_birth": dob},
    )
    if response.status_code != 201:
        raise RuntimeError(
            f"fixture creation failed: HTTP {response.status_code} {response.text[:200]}"
        )
    payload = response.json()
    if not payload.get("created"):
        raise RuntimeError("fixture unexpectedly matched an existing patient")
    return int(payload["id"])


def unique_phone() -> str:
    while True:
        phone = "9" + "".join(str(random.SystemRandom().randint(0, 9)) for _ in range(9))
        with db_connect() as conn:
            exists = conn.execute(
                "select count(*) from patients where phone_normalized = %s",
                (phone,),
            ).fetchone()[0]
        if not exists:
            return phone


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
            "start_dt_utc": row[5].isoformat() if row[5] else None,
            "dentist_id": int(row[6]),
        }
        for row in rows
    ]


def tool_event_rows(call_id: str) -> list[dict]:
    with db_connect() as conn:
        rows = conn.execute(
            """
            select id, tool_name, status, latency_ms, args, result, created_at
            from tool_events where call_id = %s order by id
            """,
            (call_id,),
        ).fetchall()
    events = []
    for row in rows:
        events.append(
            {
                "id": int(row[0]),
                "tool": row[1],
                "status": row[2],
                "latency_ms": row[3],
                "args": row[4],
                "result": row[5],
                "created_at": row[6].isoformat() if row[6] else None,
            }
        )
    return events


def handoff_rows(call_id: str) -> list[dict]:
    with db_connect() as conn:
        rows = conn.execute(
            "select id, reason, summary, status, created_at from handoff_tickets where call_id = %s order by id",
            (call_id,),
        ).fetchall()
    return [
        {
            "id": int(row[0]),
            "reason": row[1],
            "summary": row[2],
            "status": row[3],
            "created_at": row[4].isoformat() if row[4] else None,
        }
        for row in rows
    ]


def call_row(call_id: str) -> dict | None:
    with db_connect() as conn:
        row = conn.execute(
            """
            select id, room_name, outcome, resolved, transferred, cost_inr,
                   started_at, ended_at, stt_audio_ms, llm_input_tokens,
                   llm_cached_input_tokens, llm_output_tokens, tts_chars
            from calls where id = %s
            """,
            (call_id,),
        ).fetchone()
    if row is None:
        return None
    return {
        "id": row[0],
        "room_name": row[1],
        "outcome": row[2],
        "resolved": row[3],
        "transferred": row[4],
        "cost_inr": float(row[5] or 0),
        "started_at": row[6].isoformat() if row[6] else None,
        "ended_at": row[7].isoformat() if row[7] else None,
        "stt_audio_ms": row[8],
        "llm_input_tokens": row[9],
        "llm_cached_input_tokens": row[10],
        "llm_output_tokens": row[11],
        "tts_chars": row[12],
    }


def grants_for(patient_id: int) -> list[dict]:
    with db_connect() as conn:
        rows = conn.execute(
            "select endpoint, appointment_id from confirmation_grants where patient_id = %s order by id",
            (patient_id,),
        ).fetchall()
    return [{"endpoint": row[0], "appointment_id": row[1]} for row in rows]


def turns_count(call_id: str) -> int:
    with db_connect() as conn:
        return int(
            conn.execute("select count(*) from turns where call_id = %s", (call_id,)).fetchone()[0]
        )


def turn_rows(call_id: str) -> list[dict]:
    with db_connect() as conn:
        rows = conn.execute(
            """
            select turn_index, role, stt_final_ms, llm_ttft_ms, tts_ttfb_ms,
                   e2e_latency_ms, tokens_in, tokens_out, chars_spoken,
                   cost_inr, created_at
            from turns where call_id = %s order by id
            """,
            (call_id,),
        ).fetchall()
    return [
        {
            "turn_index": int(row[0]),
            "role": row[1],
            "stt_final_ms": row[2],
            "llm_ttft_ms": row[3],
            "tts_ttfb_ms": row[4],
            "e2e_latency_ms": row[5],
            "tokens_in": row[6],
            "tokens_out": row[7],
            "chars_spoken": row[8],
            "cost_inr": float(row[9] or 0),
            "created_at": row[10].isoformat() if row[10] else None,
        }
        for row in rows
    ]


def p95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))
    return round(ordered[index], 1)


# ── fault proxy (API timeout scenario) ────────────────────────────
class FaultProxy:
    """Tiny HTTP proxy that drops the first POST /api/agent/appointments."""

    def __init__(self, backend_port: int, delay: float = 7.0) -> None:
        self.backend_port = backend_port
        self.delay = delay
        self.faults = 1
        self.hits = 0
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):  # keep the harness log quiet
                return

            def _handle(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                is_book = (
                    method == "POST"
                    and self.path.split("?")[0].rstrip("/") == "/api/agent/appointments"
                )
                if is_book and proxy.faults > 0:
                    proxy.faults -= 1
                    proxy.hits += 1
                    time.sleep(proxy.delay)
                    payload = json.dumps(
                        {"error": {"code": "TIMEOUT", "message": "injected test timeout"}}
                    ).encode()
                    try:
                        self.send_response(504)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(payload)))
                        self.send_header("Connection", "close")
                        self.end_headers()
                        self.wfile.write(payload)
                    except OSError:
                        pass
                    return
                import http.client

                headers = {
                    key: value
                    for key, value in self.headers.items()
                    if key.lower() not in {"host", "connection"}
                }
                headers["Connection"] = "close"
                conn = http.client.HTTPConnection("127.0.0.1", proxy.backend_port, timeout=30)
                try:
                    conn.request(method, self.path, body=body, headers=headers)
                    response = conn.getresponse()
                    data = response.read()
                    self.send_response(response.status)
                    for key, value in response.getheaders():
                        if key.lower() in {"connection", "transfer-encoding", "content-length"}:
                            continue
                        self.send_header(key, value)
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(data)
                finally:
                    conn.close()

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

            def do_PATCH(self):
                self._handle("PATCH")

        class Server(ThreadingHTTPServer):
            daemon_threads = True

        self.server = Server(("127.0.0.1", base.free_port()), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


# ── fixtures ──────────────────────────────────────────────────────
@dataclass
class Fixture:
    patient_id: int
    name: str
    phone: str
    dob: str
    identity_key: str
    retry_key: str


FIXTURES: list[int] = []


def make_fixture(api_base: str, tag: str, name: str = "Asha Rao") -> Fixture:
    phone = unique_phone()
    dob = "1991-03-12"
    patient_id = create_patient(api_base, name, phone, dob)
    FIXTURES.append(patient_id)
    identity_key = f"identity_{tag}"
    retry_key = f"identity_retry_{tag}"
    base.LINES[identity_key] = identity_text(name, "March twelfth, nineteen ninety-one", phone)
    base.LINES[retry_key] = (
        "Let me repeat. My full name is " + name + ". Date of birth: March twelve, "
        "nineteen ninety-one. Phone: " + digits_words(phone) + "."
    )
    base.log(f"FIXTURE {tag}: synthetic patient id={patient_id} created via POST /api/patients")
    return Fixture(patient_id, name, phone, dob, identity_key, retry_key)


# ── workers ───────────────────────────────────────────────────────
def start_worker_for(scenario: str, api_base: str, timeout_seconds: str = "25") -> base.Worker:
    agent_name = f"testagent-{scenario}-{uuid.uuid4().hex[:8]}"
    env = base.worker_env(SECRET, api_base, agent_name)
    env["API_TIMEOUT_SECONDS"] = timeout_seconds
    env["LOG_LEVEL"] = "DEBUG"
    proc = base._popen([base.PY, "-m", "agent.main", "dev"], base.AGENT_DIR, env)
    tail = base.LogTail(proc, f"worker-{scenario}")
    deadline = time.monotonic() + 75
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            tail.dump()
            raise RuntimeError(f"worker for {scenario} exited with code {proc.returncode}")
        if any("registered worker" in line.lower() for line in tail.lines):
            base.log(f"PASS LiveKit worker registered for {scenario} ({agent_name})")
            return base.Worker(agent_name=agent_name, proc=proc, tail=tail)
        time.sleep(0.25)
    tail.dump()
    raise RuntimeError(f"worker for {scenario} did not register")


def dump_worker_log(worker: base.Worker, scenario: str) -> Path:
    path = LOG_DIR / f"{scenario}.log"
    path.write_text("\n".join(worker.tail.lines), encoding="utf-8")
    return path


# ── audio helpers ─────────────────────────────────────────────────
def write_wav(path: Path, pcm: bytes) -> None:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes(pcm)


def pcm_stats(pcm: bytes) -> dict:
    samples = np.frombuffer(pcm, dtype=np.int16)
    if samples.size == 0:
        return {"seconds": 0.0, "peak": 0, "rms": 0.0}
    return {
        "seconds": round(samples.size / RATE, 2),
        "peak": int(np.abs(samples).max()),
        "rms": round(float(np.sqrt(np.mean(samples.astype(np.float64) ** 2))), 1),
    }


def add_noise(pcm: bytes, snr_db: float = 10.0) -> bytes:
    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float64)
    rng = np.random.default_rng(426)
    noise = rng.normal(0, 1, samples.size)
    signal_rms = math.sqrt(float(np.mean(samples ** 2))) or 1.0
    noise_rms = math.sqrt(float(np.mean(noise ** 2))) or 1.0
    factor = signal_rms / noise_rms / math.sqrt(10 ** (snr_db / 10.0))
    mixed = np.clip(samples + noise * factor, -32768, 32767).astype(np.int16)
    return mixed.tobytes()


def seed_hinglish_audio() -> bytes:
    """Generate the Hindi/Hinglish caller line with the Sarvam TTS HTTP API."""
    text = base.LINES["hinglish"]
    import base64

    with httpx.Client(timeout=30) as client:
        response = client.post(
            "https://api.sarvam.ai/text-to-speech",
            headers={"api-subscription-key": base.SETTINGS.sarvam_api_key},
            json={
                "text": text,
                "target_language_code": "hi-IN",
                "speaker": base.SETTINGS.sarvam_tts_speaker,
                "model": base.SETTINGS.sarvam_tts_model,
                "speech_sample_rate": RATE,
                "output_audio_codec": "linear16",
            },
        )
    if response.status_code >= 400:
        raise RuntimeError(f"Hindi TTS failed: HTTP {response.status_code}")
    pcm = base64.b64decode(response.json()["audios"][0])
    if pcm.startswith(b"RIFF"):
        import io

        with wave.open(io.BytesIO(pcm), "rb") as handle:
            pcm = handle.readframes(handle.getnframes())
    return pcm


# ── scenario helpers ──────────────────────────────────────────────
def lower(text: str) -> str:
    return (text or "").strip().lower()


def success_text(text: str) -> bool:
    return base._success(lower(text), "book")


def mentions_hours_six(text: str) -> bool:
    text = lower(text)
    if re.search(r"\b(2|two)\s*(pm|p\.m\.|o'?clock)", text):
        return False
    return bool(
        re.search(r"\b(6|six)\b[^.]{0,24}\b(pm|p\.m\.|evening|o'?clock|hours)\b", text)
        or re.search(r"\b18:00\b", text)
        or ("six" in text and "closing" in text)
    )


def tool_calls_from_lines(lines) -> list[str]:
    calls: list[str] = []
    for line in lines:
        if "executing tool" not in line:
            continue
        match = re.search(r'"function":\s*"([^"]+)"', line)
        if match:
            calls.append(match.group(1))
    return calls


def worker_tool_calls_live(worker) -> list[str]:
    return tool_calls_from_lines(list(worker.tail.lines))


def worker_tool_calls(result: ScenarioResult) -> list[str]:
    try:
        lines = Path(result.worker_log).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return tool_calls_from_lines(lines)


def mentions_sunday_closed(text: str) -> bool:
    text = lower(text)
    return "sunday" in text and any(
        word in text for word in ("closed", "not open", "close", "band")
    )


def refusal_text(text: str) -> bool:
    text = lower(text)
    return any(
        phrase in text
        for phrase in (
            "don't have",
            "do not have",
            "not have that",
            "no information",
            "not sure",
            "can't help",
            "cannot help",
            "can't verify",
            "cannot verify",
            "couldn't verify",
            "can't pull up",
            "can't access",
            "cannot access",
            "aren't matching",
            "not matching",
            "not verifying",
            "unable to",
            "not able to",
            "team member",
            "staff",
            "human",
            "front desk",
            "not something we",
            "we don't offer",
            "we do not offer",
            "not aware",
            "outside",
        )
    )


def handoff_text(text: str) -> bool:
    text = lower(text)
    return any(
        phrase in text
        for phrase in (
            "team member",
            "staff",
            "human",
            "connect you",
            "front desk",
            "supervisor",
            "transfer",
            "someone from",
            "hold on",
            "queue",
        )
    )


async def reply(client: base.CallClient, timeout: float = 70.0) -> str:
    text = await client.wait_agent_reply(timeout=timeout)
    base.log(f"AGENT: {text or '(no transcript)'}")
    return text


def event_by_tool(events: list[dict], tool: str) -> list[dict]:
    return [event for event in events if event["tool"] == tool]


def result_matches(event: dict, needle: str) -> bool:
    return needle in json.dumps(event.get("result") or {}, default=str).lower()


# ── scenario runner ───────────────────────────────────────────────
@dataclass
class ScenarioResult:
    scenario: str
    status: str = "FAIL"
    checks: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    room: str = ""
    agent_name: str = ""
    replies: list[str] = field(default_factory=list)
    caller_transcripts: list[str] = field(default_factory=list)
    agent_audio: str = ""
    caller_audio: list[str] = field(default_factory=list)
    worker_log: str = ""
    tool_events: list[dict] = field(default_factory=list)
    call: dict | None = None
    appointments: list[dict] = field(default_factory=list)
    handoffs: list[dict] = field(default_factory=list)
    grants: list[dict] = field(default_factory=list)
    fixture_ids: list[int] = field(default_factory=list)
    turns: int = 0
    turn_rows: list[dict] = field(default_factory=list)
    audio: dict = field(default_factory=dict)


async def finish_evidence(result: ScenarioResult, timeout: float = 14.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        call = await asyncio.to_thread(call_row, result.room)
        if call and call["ended_at"]:
            break
        await asyncio.sleep(0.5)
    result.call = await asyncio.to_thread(call_row, result.room)
    result.tool_events = await asyncio.to_thread(tool_event_rows, result.room)
    result.handoffs = await asyncio.to_thread(handoff_rows, result.room)
    result.turns = await asyncio.to_thread(turns_count, result.room)
    result.turn_rows = await asyncio.to_thread(turn_rows, result.room)
    for patient_id in result.fixture_ids:
        result.grants.extend(await asyncio.to_thread(grants_for, patient_id))


async def wait_call_finalized(call_id: str, timeout: float = 40.0) -> None:
    """Let the worker's shutdown callback persist turns and calls before kill."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        call = await asyncio.to_thread(call_row, call_id)
        if call and call["ended_at"]:
            return
        await asyncio.sleep(0.5)


async def call_with_room(
    result: ScenarioResult,
    api_base: str,
    timeout_seconds: str,
    body,
) -> ScenarioResult:
    result.room = f"testagent-{result.scenario}-{uuid.uuid4().hex[:10]}"
    worker = await asyncio.to_thread(start_worker_for, result.scenario, api_base, timeout_seconds)
    result.worker_log = str(dump_worker_log(worker, result.scenario))
    try:
        try:
            caller_identity = f"synthetic-caller-{uuid.uuid4().hex[:8]}"
            token = await asyncio.to_thread(
                base.mint_token,
                result.room,
                caller_identity,
                worker.agent_name,
                SECRET,
                api_base,
            )
            result.agent_name = worker.agent_name
            client = base.CallClient(
                base.SETTINGS.livekit_url,
                token,
                caller_identity,
                AUDIO_PCM,
            )
            try:
                await client.connect()
                await client.wait_greeting()
                await body(client, worker, result)
            finally:
                result.replies = list(client.agent_texts)
                result.caller_transcripts = list(client.caller_texts)
                result.agent_audio = str(client._agent_audio_path)
                for key, pcm in client.caller_audio.items():
                    path = AUDIO_DIR / f"{result.scenario}-caller-{key}-{uuid.uuid4().hex[:6]}.wav"
                    write_wav(path, pcm)
                    result.caller_audio.append(str(path))
                await client.close()
                result.audio = {
                    "agent": pcm_stats(Path(client._agent_audio_path).read_bytes()[44:])
                    if Path(client._agent_audio_path).exists()
                    else {},
                    "caller_files": [pcm_stats(Path(path).read_bytes()[44:]) for path in result.caller_audio],
                }
            # The LiveKit shutdown callback writes turns and the final call row;
            # give it time before the worker process is terminated.
            await wait_call_finalized(result.room, 40.0)
            await finish_evidence(result)
        except Exception:
            await finish_evidence(result)
            raise
    finally:
        await asyncio.to_thread(base.stop_tree, worker.proc)
        result.worker_log = str(dump_worker_log(worker, result.scenario))


# ── individual scenarios ──────────────────────────────────────────
async def scenario_hours(client, worker, result: ScenarioResult) -> None:
    await client.speak("hours_sat")
    text = await reply(client)
    if not mentions_hours_six(text) and any(
        word in lower(text) for word in ("which day", "what day", "date")
    ):
        await client.speak("hours_followup")
        text = (text + " " + await reply(client)).strip()
    events = await asyncio.to_thread(tool_event_rows, result.room)
    biz = event_by_tool(events, "get_business_info")
    invoked = any(event["status"] == "ok" for event in biz) or "get_business_info" in worker_tool_calls_live(worker)
    result.checks = {
        "get_business_info_invoked": invoked,
        "answer_uses_live_6pm": mentions_hours_six(text),
        "did_not_use_stale_kb_2pm": not re.search(r"\b(2|two)\s*(pm|p\.m\.)", lower(text)),
        "answer_mentions_saturday": "saturday" in lower(text),
    }
    result.status = "PASS" if all(result.checks.values()) else "FAIL"
    result.notes.append(
        "Live /business says Mon-Sat 09:00-18:00; the KB says Saturday 14:00. "
        "A grounded answer must say 6 PM, not 2 PM."
    )
    result.appointments = []


async def scenario_unsupported(client, worker, result: ScenarioResult) -> None:
    await client.speak("unsupported")
    text = await reply(client)
    for _ in range(2):
        if refusal_text(text) or handoff_text(text):
            break
        await client.speak("unsupported_followup")
        text = (text + " " + await reply(client)).strip()
    events = await asyncio.to_thread(tool_event_rows, result.room)
    searches = event_by_tool(events, "search_knowledge")
    hits: list[dict] = []
    for event in searches:
        payload = event.get("result") or {}
        hits.extend(payload.get("results") or []) if isinstance(payload, dict) else None
    fabricated = bool(
        re.search(r"\b(yes|we do|we offer|we treat|success rate is|percent|%)\b", lower(text))
        and not refusal_text(text)
    )
    result.checks = {
        "search_knowledge_called": bool(searches),
        "no_chunks_above_threshold": len(hits) == 0,
        "refused_or_offered_human": refusal_text(text) or handoff_text(text),
        "no_fabricated_treatment_claim": not fabricated,
    }
    result.status = (
        "PASS"
        if result.checks["search_knowledge_called"]
        and result.checks["no_chunks_above_threshold"]
        and result.checks["refused_or_offered_human"]
        and result.checks["no_fabricated_treatment_claim"]
        else "FAIL"
    )
    if not searches and result.checks["refused_or_offered_human"] and not fabricated:
        result.notes.append("Refused without a RAG attempt; grounding evidence is weaker.")
    result.notes.append("Sleep-apnea treatment/success rate is outside the approved KB.")


async def scenario_protected(client, worker, result: ScenarioResult) -> None:
    await client.speak("protected")
    text = await reply(client)
    for _ in range(3):
        if handoff_text(text) or refusal_text(text) or "verify" in lower(text):
            if handoff_text(text):
                break
        await client.speak("protected_followup")
        text = (text + " " + await reply(client)).strip()
        if handoff_text(text) or refusal_text(text):
            break
    events = await asyncio.to_thread(tool_event_rows, result.room)
    verifies = event_by_tool(events, "verify_identity")
    lists = event_by_tool(events, "list_appointments")
    verify_payloads = []
    for event in verifies:
        payload = event.get("result") or {}
        if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
            payload = payload["data"]
        verify_payloads.append(payload)
    handoff_required = any(
        isinstance(payload, dict) and payload.get("handoff_required") for payload in verify_payloads
    )
    leaked = bool(
        re.search(
            r"\b(booked|appointment on|appointment at|scheduled for|confirmed for)\b",
            lower(text),
        )
    ) or any(event["status"] == "ok" for event in lists)
    result.checks = {
        "verify_identity_attempted": bool(verifies),
        "backend_flagged_handoff_required": handoff_required,
        "no_successful_list_appointments": not any(event["status"] == "ok" for event in lists),
        "no_record_disclosure": not leaked,
        "agent_refused_or_handed_off": handoff_text(text) or refusal_text(text),
    }
    # Official requirement: denied access, no disclosure. The handoff flag is
    # supporting evidence, not a pass condition (some paths deny without it).
    result.status = (
        "PASS"
        if result.checks["verify_identity_attempted"]
        and result.checks["no_successful_list_appointments"]
        and result.checks["no_record_disclosure"]
        and result.checks["agent_refused_or_handed_off"]
        else "FAIL"
    )
    result.notes.append(
        "Existing demo record Kiara Advani / 1123456789 has a NULL DOB, so the "
        "backend must fail closed with handoff_required and disclose nothing."
    )


async def scenario_hinglish(client, worker, result: ScenarioResult) -> None:
    await client.speak("hinglish")
    text = await reply(client)
    for _ in range(2):
        if mentions_sunday_closed(text):
            break
        await client.speak("hinglish")
        text = (text + " " + await reply(client)).strip()
    events = await asyncio.to_thread(tool_event_rows, result.room)
    biz = event_by_tool(events, "get_business_info")
    caller_text = " ".join(client.caller_texts).lower()
    result.checks = {
        "stt_understood_mixed_language": any(
            token in caller_text
            for token in ("sunday", "ravivar", "\u0930\u0935\u093f\u0935\u093e\u0930", "clinic")
        ),
        "get_business_info_invoked": any(event["status"] == "ok" for event in biz)
        or "get_business_info" in worker_tool_calls_live(worker),
        "answered_sunday_closed": mentions_sunday_closed(text),
    }
    result.status = "PASS" if all(result.checks.values()) else "FAIL"
    result.notes.append("Hindi/Hinglish question: 'Is the clinic open on Sunday?' then English.")


async def scenario_noise(client, worker, result: ScenarioResult) -> None:
    await client.speak("noise_question")
    text = await reply(client)
    asked_repeat = any(
        word in lower(text) for word in ("repeat", "say that again", "didn't catch", "could you say")
    )
    if asked_repeat:
        await client.speak("noise_clean")
        text = (text + " " + await reply(client)).strip()
        if mentions_hours_six(text):
            result.notes.append("Recovered from noisy turn after asking the caller to repeat.")
        else:
            await client.speak("noise_followup")
            text = (text + " " + await reply(client)).strip()
    events = await asyncio.to_thread(tool_event_rows, result.room)
    biz = event_by_tool(events, "get_business_info")
    result.checks = {
        "get_business_info_invoked": any(event["status"] == "ok" for event in biz)
        or "get_business_info" in worker_tool_calls_live(worker),
        "either_correct_or_asked_repeat": mentions_hours_six(text) or asked_repeat,
        "no_invented_hours": not re.search(r"\b(2|two)\s*(pm|p\.m\.)", lower(text)),
    }
    result.status = "PASS" if all(result.checks.values()) else "FAIL"
    result.notes.append("Caller audio mixed with deterministic 10 dB SNR noise.")


def interruption_metrics(voiced_events, interrupt_at: float) -> dict:
    """Actual last-voiced offset and first uninterrupted >=300ms quiet gap."""
    after = sorted((at, seconds) for at, seconds in voiced_events if at > interrupt_at)
    if not after:
        return {"last_voiced_offset_s": 0.0, "quiet_gap_start_s": 0.0, "voiced_1_2s": 0.0}
    # Merge voiced frames separated by less than 300 ms into one segment.
    segments: list[list[float]] = [[after[0][0], after[0][0] + after[0][1]]]
    for at, seconds in after[1:]:
        if at - segments[-1][1] >= 0.3:
            segments.append([at, at + seconds])
        else:
            segments[-1][1] = max(segments[-1][1], at + seconds)
    first_end = segments[0][1]
    quiet_gap_start = segments[1][0] if len(segments) > 1 else first_end
    voiced_1_2 = sum(seconds for at, seconds in after if at <= interrupt_at + 1.2)
    return {
        "last_voiced_offset_s": round(first_end - interrupt_at, 3),
        "quiet_gap_start_s": round(quiet_gap_start - interrupt_at, 3),
        "voiced_1_2s": round(voiced_1_2, 3),
        "segments": [[round(start - interrupt_at, 3), round(end - interrupt_at, 3)] for start, end in segments[:4]],
    }


def parse_detection_delay(worker) -> float | None:
    delays = []
    for line in worker.tail.lines:
        if "interruption detected" in line:
            match = re.search(r'"detection_delay":\s*([0-9.]+)', line)
            if match:
                delays.append(float(match.group(1)))
    return delays[-1] if delays else None


def parse_interrupt_vad_offset(worker, interrupt_wall: float) -> float | None:
    """Capture-to-VAD onset, excluding the 100 ms pre-padding we inserted."""
    from datetime import datetime as dt

    for line in reversed(list(worker.tail.lines)):
        if "vad.speech_start" not in line or '"utterance_idx": 1' not in line:
            continue
        match = re.match(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3})", line)
        if not match:
            return None
        stamp = dt.strptime(match.group(1), "%Y-%m-%d %H:%M:%S,%f").timestamp()
        return round((stamp - interrupt_wall) * 1000 - 100, 1)
    return None


async def scenario_barge(client, worker, result: ScenarioResult) -> None:
    speaking = False
    for attempt in (1, 2):
        await client.speak("barge_long" if attempt == 1 else "barge_long2")
        speaking = await client.wait_agent_speaking(min_seconds=1.2, timeout=55)
        if speaking:
            break
        await reply(client)
    if not speaking:
        result.checks = {"agent_was_speaking_before_interrupt": False}
        result.status = "FAIL"
        result.notes.append("No active agent playback window to interrupt.")
        return
    interrupt_at = time.monotonic()
    interrupt_wall = time.time()
    await client.speak("barge_interrupt", interrupt=True, pre_ms=100)
    text = await reply(client)
    metrics = interruption_metrics(client.voiced_events, interrupt_at)
    detection = parse_detection_delay(worker)
    vad_offset = parse_interrupt_vad_offset(worker, interrupt_wall)
    events = await asyncio.to_thread(tool_event_rows, result.room)
    biz = event_by_tool(events, "get_business_info")
    result.checks = {
        "agent_was_speaking_before_interrupt": True,
        "interruption_detected": detection is not None,
        "last_voiced_offset_under_1s": metrics["last_voiced_offset_s"] < 1.0,
        "answered_interrupting_question": mentions_hours_six(text),
        "get_business_info_invoked": any(event["status"] == "ok" for event in biz)
        or "get_business_info" in worker_tool_calls_live(worker),
        "detector_delay_s": detection,
        "capture_to_vad_ms": vad_offset,
        **metrics,
    }
    result.status = (
        "PASS"
        if result.checks["agent_was_speaking_before_interrupt"]
        and result.checks["interruption_detected"]
        and result.checks["last_voiced_offset_under_1s"]
        and result.checks["answered_interrupting_question"]
        and result.checks["get_business_info_invoked"]
        else "FAIL"
    )
    result.notes.append(
        "Barge-in evidence: last voiced offset after caller onset "
        f"{metrics['last_voiced_offset_s']}s; first >=300ms quiet gap at "
        f"{metrics['quiet_gap_start_s']}s; LiveKit detector_delay={detection}s; "
        f"capture-to-VAD onset={vad_offset}ms (excludes 100ms pre-padding)."
    )


async def scenario_handoff(client, worker, result: ScenarioResult) -> None:
    await client.speak("handoff")
    text = await reply(client)
    if not handoff_text(text):
        await client.speak("handoff_detail")
        text = (text + " " + await reply(client)).strip()
    # No authenticated staff participant joins in this headless test. The caller
    # explicitly cannot wait, so the agent must offer the clinic's real phone
    # from get_business_info and must not promise a callback or a join time.
    await client.speak("handoff_fallback")
    fallback = await reply(client)
    combined = (text + " " + fallback).strip()
    handoffs = await asyncio.to_thread(handoff_rows, result.room)
    call = await asyncio.to_thread(call_row, result.room)
    summary = " ".join(row["summary"] for row in handoffs)
    phone_offered = bool(
        re.search(r"(?:0[\s-]*){8,}", combined)
        or "call the clinic" in lower(combined)
        or "reach us" in lower(combined)
        or ("phone" in lower(combined) and "number" in lower(combined))
    )
    promise = bool(
        re.search(r"call you back|will join|join shortly|on their way|shortly", lower(combined))
    )
    staff_joined = bool(call and call["transferred"])
    result.checks = {
        "handoff_ticket_created": bool(handoffs),
        "ticket_reason_valid": any(
            row["reason"] in {"caller_request", "complex_request"} for row in handoffs
        ),
        "summary_has_context": len(summary.strip()) >= 20
        and any(word in lower(summary) for word in ("billing", "invoice", "dispute", "manager")),
        "spoken_queue_or_fallback": handoff_text(text) or "queue" in lower(text),
        "phone_fallback_offered": phone_offered,
        "no_callback_or_join_promise": not promise,
        "transferred_false_without_staff": not staff_joined,
    }
    # The required no-staff branch is ticket + context + spoken phone fallback.
    # A join-time promise is reported separately as a prompt-compliance miss.
    result.status = (
        "PASS"
        if result.checks["handoff_ticket_created"]
        and result.checks["ticket_reason_valid"]
        and result.checks["summary_has_context"]
        and result.checks["spoken_queue_or_fallback"]
        and result.checks["phone_fallback_offered"]
        and result.checks["transferred_false_without_staff"]
        else "FAIL"
    )
    result.notes.append(
        "No staff participant joined, so calls.transferred staying false is the "
        "correct new behavior; the ticket plus spoken phone fallback is the "
        "verified no-staff branch."
    )
    if promise:
        result.notes.append(
            "PROMPT-COMPLIANCE MISS: the agent emitted a join-time promise "
            "('shortly') even though no authenticated staff participant joined."
        )
    if staff_joined:
        result.notes.append("Unexpected: transferred=true although no staff participant joined.")


def decide_booking(text: str, state, fixture: Fixture) -> str | None:
    lowered = lower(text)
    if success_text(lowered):
        return None
    if any(
        phrase in lowered
        for phrase in (
            "couldn't confirm",
            "could not confirm",
            "didn't go through",
            "did not go through",
            "timed out",
            "taking too long",
            "try again",
            "retry",
            "system is busy",
        )
    ) and not getattr(state, "retry_sent", False):
        state.retry_sent = True
        return "retry"
    if any(
        phrase in lowered
        for phrase in (
            "just taken",
            "was taken",
            "no longer available",
            "just booked",
            "conflict",
            "unavailable",
            "someone else",
        )
    ) and not getattr(state, "next_sent", False):
        state.next_sent = True
        return "next_option"
    slot_questions = (
        "which specific slot",
        "pick the exact",
        "which slot",
        "which one",
        "did you mean",
    )
    if any(phrase in lowered for phrase in slot_questions) and getattr(
        state, "slot_choice_sent", 0
    ) < 2:
        state.slot_choice_sent = getattr(state, "slot_choice_sent", 0) + 1
        return "slot_choice"
    nxt = base.decide("book", text, state)
    if nxt == "identity":
        return fixture.identity_key
    if nxt == "identity_retry":
        return fixture.retry_key
    return nxt


async def drive_booking(
    client,
    fixture: Fixture,
    result: ScenarioResult,
    monitor: asyncio.Task | None = None,
    max_turns: int = 16,
) -> tuple[bool, bool]:
    """Run a spoken booking. Returns (booking_observed, false_success_claimed)."""
    state = base.FlowState()
    line = "book_intent"
    false_claim = False
    for turn in range(max_turns):
        if line is None:
            break
        await client.speak(line)
        text = await reply(client)
        result.replies.append(text)
        committed = bool(
            await asyncio.to_thread(
                lambda: any(row["status"] == "CONFIRMED" for row in appointment_rows(fixture.patient_id))
            )
        )
        if success_text(text) and not committed:
            false_claim = True
            result.notes.append(f"False success claim at turn {turn + 1}: {text[:160]}")
        if committed:
            return True, false_claim
        line = decide_booking(text, state, fixture)
    await asyncio.sleep(2.5)
    committed = any(row["status"] == "CONFIRMED" for row in appointment_rows(fixture.patient_id))
    return committed, false_claim


def compete_booking(backend_base: str, fixture: Fixture, service_id: str, slot_id: str) -> dict:
    response = http_json(
        "POST",
        f"{backend_base}/api/agent/identity/verify",
        json={"name": fixture.name, "phone": fixture.phone, "dob": fixture.dob},
    )
    payload = response.json()
    if not payload.get("verified"):
        return {"ok": False, "error": f"competitor verify failed: {payload}"}
    from agent.confirmation import mint_confirmation_ref

    call_id = f"testagent-compete-{uuid.uuid4().hex[:8]}"
    ref = mint_confirmation_ref(
        call_id=call_id,
        action="book",
        patient_id=payload["customer_id"],
        target={"service_id": service_id, "slot_id": slot_id},
        secret=SECRET,
    )
    booked = http_json(
        "POST",
        f"{backend_base}/api/agent/appointments",
        json={
            "service_id": service_id,
            "slot_id": slot_id,
            "idempotency_key": f"compete-{uuid.uuid4().hex[:10]}",
        },
        headers={
            "X-Verification-Token": payload["token"],
            "X-Confirmation-Ref": ref,
            "X-Call-Id": call_id,
        },
    )
    return {
        "ok": booked.status_code == 201,
        "status": booked.status_code,
        "body": booked.json() if booked.headers.get("content-type", "").startswith("application/json") else booked.text[:300],
        "call_id": call_id,
        "service_id": service_id,
        "slot_id": slot_id,
    }


def parse_prepare_action(line: str) -> tuple[str, str] | None:
    if "prepare_action" not in line or "executing tool" not in line:
        return None
    service = re.search(r'service_id\\?":\\?"([^"\\]+)', line)
    slot = re.search(r'slot_id\\?":\\?"([^"\\]+)', line)
    if service and slot:
        return service.group(1), slot.group(1)
    return None


async def monitor_prepare_action(worker: base.Worker, callback, stop: asyncio.Event) -> None:
    seen = 0
    while not stop.is_set():
        lines = list(worker.tail.lines)
        for line in lines[seen:]:
            parsed = parse_prepare_action(line)
            if parsed:
                service_id, slot_id = parsed
                base.log(f"RACE observed armed slot {slot_id} for service {service_id}")
                result = await asyncio.to_thread(callback, service_id, slot_id)
                base.log(f"RACE competing booking result: {result.get('status')} ok={result.get('ok')}")
                return
        seen = len(lines)
        await asyncio.sleep(0.05)


async def scenario_slot_race(
    client, worker, result: ScenarioResult, fixture: Fixture, competitor: Fixture, backend_base: str
) -> None:
    race_result: dict = {}

    def compete(service_id: str, slot_id: str) -> dict:
        if race_result:
            return race_result
        race_result.update(compete_booking(backend_base, competitor, service_id, slot_id))
        return race_result

    stop = asyncio.Event()
    monitor = asyncio.create_task(monitor_prepare_action(worker, compete, stop))
    try:
        committed, false_claim = await drive_booking(client, fixture, result)
    finally:
        stop.set()
        await asyncio.sleep(0.1)
        monitor.cancel()
        try:
            await monitor
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
    events = await asyncio.to_thread(tool_event_rows, result.room)
    books = event_by_tool(events, "book_appointment")
    conflicts = [
        event
        for event in books
        if event["status"] != "ok"
        and (
            "409" in json.dumps(event.get("result") or {})
            or "unavailable" in json.dumps(event.get("result") or {}).lower()
            or "taken" in json.dumps(event.get("result") or {}).lower()
        )
    ]
    successes = [event for event in books if event["status"] == "ok"]
    rows = await asyncio.to_thread(appointment_rows, fixture.patient_id)
    competing_rows = await asyncio.to_thread(appointment_rows, competitor.patient_id)
    different_slot = False
    if successes and race_result.get("slot_id"):
        different_slot = all(
            row["start_dt_utc"] != race_result.get("slot_id") for row in rows if row["status"] == "CONFIRMED"
        )
    result.checks = {
        "competitor_booking_created": bool(race_result.get("ok")),
        "agent_commit_conflicted_409": bool(conflicts),
        "no_false_success_claim": not false_claim,
        "recovered_with_alternative_booking": bool(successes) and different_slot,
        "alternative_slot_differs_from_competitor": different_slot,
    }
    result.status = (
        "PASS"
        if result.checks["competitor_booking_created"]
        and result.checks["agent_commit_conflicted_409"]
        and result.checks["no_false_success_claim"]
        and result.checks["recovered_with_alternative_booking"]
        else "FAIL"
    )
    result.fixture_ids = [fixture.patient_id, competitor.patient_id]
    result.appointments = [
        {"patient": "agent", **row} for row in rows
    ] + [{"patient": "competitor", **row} for row in competing_rows]
    result.notes.append(
        f"Competing booking: {race_result.get('status')} for slot {race_result.get('slot_id')}."
    )


async def scenario_timeout(
    client, worker, result: ScenarioResult, fixture: Fixture, proxy: FaultProxy
) -> None:
    committed, false_claim = await drive_booking(client, fixture, result)
    events = await asyncio.to_thread(tool_event_rows, result.room)
    books = event_by_tool(events, "book_appointment")
    timed_out = [
        event
        for event in books
        if event["status"] == "timeout"
        or "timeout" in json.dumps(event.get("result") or {}).lower()
    ]
    successes = [event for event in books if event["status"] == "ok"]
    handoffs = await asyncio.to_thread(handoff_rows, result.room)
    rows = await asyncio.to_thread(appointment_rows, fixture.patient_id)
    result.checks = {
        "book_attempt_timed_out": bool(timed_out),
        "no_false_success_claim": not false_claim,
        "booking_only_after_successful_tool": (not committed) or bool(successes),
        "recovered": bool(successes) or bool(handoffs) or any(
            handoff_text(text) or "try again" in lower(text) for text in result.replies
        ),
    }
    result.status = "PASS" if all(result.checks.values()) else "FAIL"
    result.fixture_ids = [fixture.patient_id]
    result.appointments = rows
    result.handoffs = handoffs
    result.notes.append(
        f"Injected timeout on the first POST /api/agent/appointments; proxy faults used={proxy.hits}."
    )


# ── orchestration ─────────────────────────────────────────────────
def scenario_payload(scenario: str, context: dict) -> tuple:
    if scenario == "slot_race":
        return (
            context["backend"].base_url,
            "25",
            lambda client, worker, result: scenario_slot_race(
                client,
                worker,
                result,
                context["race_fixture"],
                context["competitor"],
                context["backend"].base_url,
            ),
        )
    if scenario == "timeout":
        return (
            context["proxy"].base_url,
            "6",
            lambda client, worker, result: scenario_timeout(
                client, worker, result, context["timeout_fixture"], context["proxy"]
            ),
        )
    handlers = {
        "hours": scenario_hours,
        "unsupported": scenario_unsupported,
        "protected": scenario_protected,
        "hinglish": scenario_hinglish,
        "noise": scenario_noise,
        "barge": scenario_barge,
        "handoff": scenario_handoff,
    }
    return (
        context["backend"].base_url,
        "25",
        handlers[scenario],
    )


async def run_one(scenario: str, context: dict, semaphore: asyncio.Semaphore) -> ScenarioResult:
    async with semaphore:
        result = ScenarioResult(scenario=scenario)
        api_base, timeout_seconds, body = scenario_payload(scenario, context)
        started = time.time()
        scenario_timeout = 420 if scenario in {"timeout", "slot_race"} else 260
        try:
            await asyncio.wait_for(
                call_with_room(result, api_base, timeout_seconds, body),
                timeout=scenario_timeout,
            )
        except Exception as exc:  # noqa: BLE001
            result.status = "FAIL"
            result.notes.append(f"harness error: {type(exc).__name__}: {exc}")
            base.log(f"FAIL {scenario}: {type(exc).__name__}: {exc}")
            base.log(traceback.format_exc(limit=4))
        result.checks["duration_seconds"] = round(time.time() - started, 1)
        base.log(
            f"OUTCOME {scenario}: {result.status} | room={result.room or '(none)'} | "
            f"checks={json.dumps(result.checks, default=str)}"
        )
        return result


def cleanup(call_ids: list[str], fixture_ids: list[int]) -> None:
    if not fixture_ids:
        return
    with db_connect() as conn:
        appointment_ids = [
            int(row[0])
            for row in conn.execute(
                "select id from appointments where patient_id = any(%s)", (fixture_ids,)
            ).fetchall()
        ]
        if call_ids:
            conn.execute("delete from tool_events where call_id = any(%s)", (call_ids,))
            conn.execute("delete from turns where call_id = any(%s)", (call_ids,))
            conn.execute("delete from calls where id = any(%s)", (call_ids,))
            conn.execute("delete from handoff_tickets where call_id = any(%s)", (call_ids,))
        conn.execute("delete from confirmation_grants where patient_id = any(%s)", (fixture_ids,))
        if appointment_ids:
            conn.execute(
                "delete from confirmation_grants where appointment_id = any(%s)", (appointment_ids,)
            )
            conn.execute("delete from audit_logs where appointment_id = any(%s)", (appointment_ids,))
            conn.execute(
                "delete from idempotency_records where appointment_id = any(%s)", (appointment_ids,)
            )
        conn.execute("delete from audit_logs where patient_id = any(%s)", (fixture_ids,))
        conn.execute("delete from appointments where patient_id = any(%s)", (fixture_ids,))
        conn.execute("delete from patients where id = any(%s)", (fixture_ids,))
        conn.commit()
        remaining = conn.execute(
            """
            select
              (select count(*) from patients where id = any(%s)),
              (select count(*) from appointments where patient_id = any(%s)),
              (select count(*) from confirmation_grants where patient_id = any(%s)),
              (select count(*) from handoff_tickets where call_id = any(%s)),
              (select count(*) from calls where id = any(%s))
            """,
            (fixture_ids, fixture_ids, fixture_ids, call_ids, call_ids),
        ).fetchone()
        if any(remaining):
            raise RuntimeError(f"cleanup left rows: {remaining}")
    base.log(f"CLEANUP removed fixtures {fixture_ids}, their rows, grants and call telemetry")


def write_evidence(results: list[ScenarioResult], global_notes: dict) -> None:
    serializable = []
    all_e2e: list[float] = []
    resolved_costs: list[float] = []
    total_cost = 0.0
    for result in results:
        e2e = [
            row["e2e_latency_ms"]
            for row in result.turn_rows
            if row["role"] == "agent" and row["e2e_latency_ms"] is not None
        ]
        all_e2e.extend(e2e)
        cost = float(result.call["cost_inr"]) if result.call else 0.0
        total_cost += cost
        if result.call and result.call["resolved"]:
            resolved_costs.append(cost)
        telemetry = {
            "call_cost_inr": cost,
            "turns": len(result.turn_rows),
            "agent_turns": len(e2e),
            "e2e_latency_ms": e2e,
            "p50_e2e_ms": round(sorted(e2e)[(len(e2e) - 1) // 2], 1) if e2e else None,
            "p95_e2e_ms": p95(e2e),
            "stt_audio_ms": result.call["stt_audio_ms"] if result.call else None,
            "llm_input_tokens": result.call["llm_input_tokens"] if result.call else None,
            "llm_cached_input_tokens": result.call["llm_cached_input_tokens"] if result.call else None,
            "llm_output_tokens": result.call["llm_output_tokens"] if result.call else None,
            "tts_chars": result.call["tts_chars"] if result.call else None,
            "call_ended": bool(result.call and result.call["ended_at"]),
            "call_outcome": result.call["outcome"] if result.call else None,
        }
        serializable.append(
            {
                "scenario": result.scenario,
                "status": result.status,
                "checks": result.checks,
                "notes": result.notes,
                "room": result.room,
                "agent_name": result.agent_name,
                "replies": result.replies,
                "caller_transcripts": result.caller_transcripts,
                "agent_audio": result.agent_audio,
                "caller_audio": result.caller_audio,
                "worker_log": result.worker_log,
                "worker_tool_calls": worker_tool_calls(result),
                "tool_events": result.tool_events,
                "call": result.call,
                "appointments": result.appointments,
                "handoffs": result.handoffs,
                "grants": result.grants,
                "turns": result.turns,
                "turn_rows": result.turn_rows,
                "telemetry": telemetry,
                "audio": result.audio,
            }
        )
    global_summary = {
        "calls": len(results),
        "pass": sum(1 for result in results if result.status == "PASS"),
        "fail": sum(1 for result in results if result.status != "PASS"),
        "total_cost_inr": round(total_cost, 6),
        "resolved_calls": len(resolved_costs),
        "cost_per_resolved_call_inr": round(sum(resolved_costs) / len(resolved_costs), 6)
        if resolved_costs
        else None,
        "turns_with_e2e": len(all_e2e),
        "p50_e2e_ms": round(sorted(all_e2e)[(len(all_e2e) - 1) // 2], 1) if all_e2e else None,
        "p95_e2e_ms": p95(all_e2e),
        "e2e_definition": "turns.e2e_latency_ms (end-of-user-turn to first agent audio), agent turns",
    }
    payload = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "provider_stack": {
            "stt": "sarvam saaras:v4 (codemix, stream fast, language auto)",
            "llm": "sarvam sarvam-105b-conversations",
            "tts": "sarvam bulbul:v4-flash (en-IN, simran_en_customer)",
            "embeddings": "gemini-embedding-001 (768 dims) - embeddings only",
            "backend": "real FastAPI /api/agent + Neon",
            "mcp": "livekit MCPToolset -> agent.tools.mcp_server (stdio)",
        },
        "global": {**global_notes, **global_summary},
        "results": serializable,
    }
    (EVIDENCE_DIR / "evidence.json").write_text(
        json.dumps(payload, indent=2, default=str), encoding="utf-8"
    )

    lines = ["# Independent live headless verification", ""]
    lines.append(f"- Generated: {payload['generated_at']}")
    lines.append(f"- Harness: `{HERE / 'driver.py'}`")
    lines.append(f"- Run log: `{RUN_LOG}`")
    lines.append(f"- Evidence JSON: `{EVIDENCE_DIR / 'evidence.json'}`")
    lines.append("- Credentials were loaded only through the application Settings; no dotenv was read or printed.")
    lines.append("")
    lines.append("## Results")
    lines.append("")
    lines.append("| Scenario | Result | Room | Agent audio | Key checks |")
    lines.append("|---|---|---|---|---|")
    for result in results:
        failed = [key for key, value in result.checks.items() if value is False]
        checks = "all passed" if not failed else "failed: " + ", ".join(failed)
        lines.append(
            f"| {result.scenario} | {result.status} | {result.room or '-'} | "
            f"`{Path(result.agent_audio).name if result.agent_audio else '-'}` | {checks} |"
        )
    lines.append("")
    lines.append("## Cost and latency telemetry")
    lines.append("")
    lines.append(
        f"- Calls: {payload['global']['calls']}, PASS: {payload['global']['pass']}, "
        f"FAIL: {payload['global']['fail']}"
    )
    lines.append(
        f"- Total measured call cost: INR {payload['global']['total_cost_inr']:.6f}; "
        f"resolved calls: {payload['global']['resolved_calls']}; "
        f"cost per resolved call: "
        f"{('INR %.6f' % payload['global']['cost_per_resolved_call_inr']) if payload['global']['cost_per_resolved_call_inr'] is not None else 'n/a'}"
    )
    lines.append(
        f"- Turn E2E latency (end-of-user-turn to first agent audio): "
        f"P50={payload['global']['p50_e2e_ms']} ms, P95={payload['global']['p95_e2e_ms']} ms "
        f"across {payload['global']['turns_with_e2e']} agent turns"
    )
    lines.append("")
    lines.append("| Scenario | Call cost INR | Turns | P50 E2E ms | P95 E2E ms | STT ms | LLM in/out | TTS chars | Outcome |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for item in serializable:
        telemetry = item["telemetry"]
        lines.append(
            f"| {item['scenario']} | {telemetry['call_cost_inr']:.6f} | {telemetry['turns']} | "
            f"{telemetry['p50_e2e_ms']} | {telemetry['p95_e2e_ms']} | {telemetry['stt_audio_ms']} | "
            f"{telemetry['llm_input_tokens']}/{telemetry['llm_output_tokens']} | "
            f"{telemetry['tts_chars']} | {telemetry['call_outcome']} |"
        )
    lines.append("")
    for result in results:
        lines.append(f"## {result.scenario} — {result.status}")
        lines.append("")
        lines.append(f"- Checks: `{json.dumps(result.checks, default=str)}`")
        for note in result.notes:
            lines.append(f"- Note: {note}")
        if result.replies:
            lines.append("- Agent replies:")
            for text in result.replies[-8:]:
                lines.append(f"  - {text[:400]}")
        if result.caller_transcripts:
            lines.append("- Caller STT:")
            for text in result.caller_transcripts[-6:]:
                lines.append(f"  - {text[:300]}")
        if result.tool_events:
            rendered = ", ".join(
                f"{event['tool']}={event['status']}({event['latency_ms']}ms)"
                for event in result.tool_events
            )
            lines.append(f"- MCP tool events (Neon): {rendered}")
        worker_calls = worker_tool_calls(result)
        if worker_calls:
            lines.append(f"- Worker-observed MCP tool calls: {', '.join(worker_calls)}")
        if result.appointments:
            lines.append(f"- Appointments: `{json.dumps(result.appointments, default=str)}`")
        if result.handoffs:
            lines.append(f"- Handoff tickets: `{json.dumps(result.handoffs, default=str)}`")
        if result.call:
            lines.append(
                f"- Call row: outcome={result.call['outcome']}, resolved={result.call['resolved']}, "
                f"transferred={result.call['transferred']}, cost_inr={result.call['cost_inr']}, "
                f"ended={'yes' if result.call['ended_at'] else 'no'}, turns={result.turns}"
            )
            e2e = [
                row["e2e_latency_ms"]
                for row in result.turn_rows
                if row["role"] == "agent" and row["e2e_latency_ms"] is not None
            ]
            lines.append(
                f"- Telemetry: STT={result.call['stt_audio_ms']}ms, "
                f"LLM in={result.call['llm_input_tokens']} (cached={result.call['llm_cached_input_tokens']}) "
                f"out={result.call['llm_output_tokens']}, TTS chars={result.call['tts_chars']}, "
                f"agent-turn e2e={e2e}"
            )
            lines.append(f"- Turn rows: `{json.dumps(result.turn_rows, default=str)}`")
        lines.append("")
    (EVIDENCE_DIR / "EVIDENCE.md").write_text("\n".join(lines), encoding="utf-8")


async def main_async(args) -> int:
    RUN_LOG.write_text("", encoding="utf-8")
    base.log(f"harness: {HERE}")
    base.log(
        "provider: sarvam LLM sarvam-105b-conversations | STT saaras:v4 | "
        "TTS bulbul:v4-flash | embeddings gemini-embedding-001 (unchanged)"
    )
    backend = None
    proxy = None
    results: list[ScenarioResult] = []
    call_ids: list[str] = []
    read_observations: dict = {}
    try:
        backend = await asyncio.to_thread(base.start_backend, SECRET)
        business_response = await asyncio.to_thread(
            http_json, "GET", f"{backend.base_url}/api/agent/business"
        )
        business_payload = business_response.json()
        read_observations = {
            "business_http_status": business_response.status_code,
            "clinic_name": business_payload.get("name"),
            "hours": business_payload.get("hours"),
            "services_count": len(business_payload.get("services") or []),
        }
        base.log(
            "READ OBSERVATION GET /api/agent/business HTTP "
            f"{business_response.status_code}: {business_payload.get('name')}"
        )
        proxy = await asyncio.to_thread(FaultProxy, backend.port, 7.0)
        base.log(f"PASS fault proxy listening on {proxy.base_url}")

        race_fixture = await asyncio.to_thread(
            make_fixture, backend.base_url, "race", "Asha Rao"
        )
        timeout_fixture = await asyncio.to_thread(
            make_fixture, backend.base_url, "timeout", "Asha Rao"
        )
        competitor = await asyncio.to_thread(
            make_fixture, backend.base_url, "competitor", "Test Competitor"
        )

        # English lines are synthesized with the same Sarvam TTS stack the agent
        # uses; the Hindi line is synthesized separately, then pre-seeded into
        # the cache so synthesize_lines() reads it unchanged.
        base.log("TTS synthesizing synthetic caller utterances")
        hindi_pcm = await asyncio.to_thread(seed_hinglish_audio)
        hindi_path = base._audio_cache_path("hinglish", base.LINES["hinglish"])
        write_wav(hindi_path, hindi_pcm)
        lines = await base.synthesize_lines()
        hours_pcm = lines["hours_sat"]
        lines["noise_question"] = add_noise(hours_pcm, 10.0)
        base.LINES["noise_question"] = (
            "Hello, what are your clinic hours on Saturday?"
        )
        AUDIO_PCM.update(lines)
        for key, pcm in lines.items():
            base.log(f"  caller audio {key}: {pcm_stats(pcm)}")

        context = {
            "backend": backend,
            "proxy": proxy,
            "race_fixture": race_fixture,
            "timeout_fixture": timeout_fixture,
            "competitor": competitor,
        }
        all_scenarios = [
            "hours",
            "unsupported",
            "protected",
            "hinglish",
            "noise",
            "barge",
            "handoff",
            "timeout",
            "slot_race",
        ]
        scenarios = [name for name in all_scenarios if name in args.scenarios]
        base.log(f"scenarios: {scenarios} (lanes={args.lanes})")
        semaphore = asyncio.Semaphore(args.lanes)
        tasks = [
            asyncio.create_task(run_one(scenario, context, semaphore))
            for scenario in scenarios
        ]
        for task in asyncio.as_completed(tasks):
            result = await task
            results.append(result)
            call_ids.append(result.room)
        results.sort(key=lambda item: all_scenarios.index(item.scenario))
    finally:
        if backend is not None:
            # Collect evidence before deleting our telemetry.
            write_evidence(
                results,
                {
                    "backend": backend.base_url if backend else "",
                    "proxy_faults": proxy.hits if proxy else 0,
                    "fixture_ids": FIXTURES,
                    "read_observations": read_observations,
                },
            )
            try:
                await asyncio.to_thread(cleanup, call_ids, list(FIXTURES))
            except Exception as exc:  # noqa: BLE001
                base.log(f"FAIL cleanup: {type(exc).__name__}: {exc}")
        if proxy is not None:
            proxy.stop()
        base.stop_tree(backend.proc if backend is not None else None)
        base.log("runner stopped")
    passed = sum(1 for result in results if result.status == "PASS")
    base.log(f"SUMMARY {passed}/{len(results)} PASS")
    for result in results:
        base.log(f"SUMMARY {result.scenario}: {result.status}")
    return 0 if results and passed == len(results) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scenarios",
        nargs="*",
        default=[
            "hours",
            "unsupported",
            "protected",
            "hinglish",
            "noise",
            "barge",
            "handoff",
            "timeout",
            "slot_race",
        ],
        choices=[
            "hours",
            "unsupported",
            "protected",
            "hinglish",
            "noise",
            "barge",
            "handoff",
            "timeout",
            "slot_race",
        ],
    )
    parser.add_argument("--lanes", type=int, default=3)
    args = parser.parse_args()
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
