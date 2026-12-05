#!/usr/bin/env python3
"""Two-live-call worker-distribution evidence for the Dentora agent pool.

Starts the real FastAPI backend, starts two workers through
``services/agent/scripts/run_workers.py`` under one unique LiveKit agent name,
places two short concurrent "hours" calls with cached synthetic caller speech,
and records which worker handled each room. If both concurrent rooms land on
the same worker, one more short call is made and reported honestly.

No booking is attempted and no patient fixture is created. The script reuses
the live-verification harness read-only (token minting, CallClient, cached
caller audio); every artifact it writes lives under this directory.

Run from anywhere:

    .venv/Scripts/python.exe services/agent/tests/resilience/two_call_distribution.py
    .venv/Scripts/python.exe services/agent/tests/resilience/two_call_distribution.py --preflight-only

The caller WAVs are cached, so synthesis is skipped when the cache exists.
Each real call still uses Sarvam STT/LLM/TTS through the agent. The script never
reads or prints dotenv values; the application's Settings object loads them.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import secrets
import shutil
import signal
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
RESULTS = HERE / "results"
RESULT_JSON = RESULTS / "worker_distribution.json"
RESULT_MD = RESULTS / "worker_distribution.md"
SUPERVISOR_LOG = RESULTS / "worker_distribution_supervisor.log"

if Path.cwd().resolve() != REPO:
    os.chdir(REPO)
sys.path.insert(0, str(REPO / "services" / "agent" / "tests" / "live_verification"))
sys.path.insert(0, str(HERE))

RESULTS.mkdir(parents=True, exist_ok=True)
AUDIO_OUT = RESULTS / "audio"
AUDIO_OUT.mkdir(parents=True, exist_ok=True)

import voice_e2e_base as base  # noqa: E402

# Redirect every harness write away from live_verification/.
CACHED_AUDIO_SRC = base.AUDIO_DIR
base.RUN_LOG = RESULTS / "worker_distribution_run.log"
base.AUDIO_DIR = AUDIO_OUT

import load_test as resilience  # noqa: E402  (telemetry parser in this directory)

HOURS_LINE = "Hello, can you tell me what time you close on Saturday?"
FOLLOWUP_LINE = "On Saturday. What time do you close?"
CALLER_LINES = {"hours_sat": HOURS_LINE, "hours_followup": FOLLOWUP_LINE}
base.LINES.update(CALLER_LINES)

SIX_PM_RE = re.compile(
    r"\b(6|six)\b[^.]{0,24}\b(pm|p\.m\.|evening|o'?clock|hours)\b", re.IGNORECASE
)
ASKS_DAY_RE = re.compile(r"which day|what day|date", re.IGNORECASE)
WORKER_PREFIX_RE = re.compile(r"^\[(worker-\d+)\]")
STARTED_RE = re.compile(r"\[run_workers\] started worker=(worker-\d+) pid=(\d+)")
CALL_STARTED_RE = re.compile(
    r"^\[(worker-\d+)\].*\bcall started:\s*(\S+)", re.IGNORECASE
)

SECRET = ""
AGENT_NAME = ""
BACKEND_URL = ""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def mentions_six_pm(text: str) -> bool:
    return bool(SIX_PM_RE.search(text or ""))


async def prepare_caller_lines() -> tuple[dict[str, bytes], str]:
    """Reuse the cached hours audio, synthesizing only missing lines."""
    cached = 0
    for key, text in CALLER_LINES.items():
        destination = base._audio_cache_path(key, text)
        source = CACHED_AUDIO_SRC / destination.name
        if destination.exists():
            cached += 1
        elif source.exists():
            shutil.copy2(source, destination)
            cached += 1
    if cached < len(CALLER_LINES):
        saved = dict(base.LINES)
        base.LINES.clear()
        base.LINES.update(
            {
                key: text
                for key, text in CALLER_LINES.items()
                if not base._audio_cache_path(key, text).exists()
            }
        )
        try:
            await base.synthesize_lines()
        finally:
            base.LINES.clear()
            base.LINES.update(saved)
    lines = {
        key: base._read_wav(base._audio_cache_path(key, text))
        for key, text in CALLER_LINES.items()
    }
    return lines, "cached" if cached == len(CALLER_LINES) else "synthesized"


def registered_workers(lines) -> set[str]:
    found: set[str] = set()
    for line in lines:
        if "registered worker" not in line.lower():
            continue
        match = WORKER_PREFIX_RE.match(line)
        if match:
            found.add(match.group(1))
    return found


def worker_pids(lines) -> dict[str, int]:
    pids: dict[str, int] = {}
    for line in lines:
        match = STARTED_RE.search(line)
        if match:
            pids[match.group(1)] = int(match.group(2))
    return pids


def call_worker_map(lines) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for line in lines:
        match = CALL_STARTED_RE.match(line)
        if match:
            mapping[match.group(2).strip()] = match.group(1)
    return mapping


def start_supervisor(api_base: str, agent_name: str):
    env = base.worker_env(SECRET, api_base, agent_name)
    env["AGENT_WORKERS"] = "2"
    proc = base._popen(
        [
            base.PY,
            str(base.AGENT_DIR / "scripts" / "run_workers.py"),
            "--workers",
            "2",
            "--grace-seconds",
            "10",
        ],
        base.REPO,
        env,
    )
    tail = base.LogTail(proc, "supervisor", maxlen=200_000)
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            tail.dump(80)
            raise RuntimeError(f"worker supervisor exited with code {proc.returncode}")
        registered = registered_workers(tail.lines)
        if len(registered) >= 2:
            base.log(
                f"PASS two workers registered under agent name {agent_name!r}: "
                + ", ".join(sorted(registered))
            )
            return proc, tail, registered
        time.sleep(0.5)
    tail.dump(80)
    raise RuntimeError("both workers did not register before the timeout")


def stop_supervisor(proc) -> None:
    if proc is None or proc.poll() is not None:
        return
    if os.name == "nt":
        base.stop_tree(proc)
        return
    try:
        proc.send_signal(signal.SIGINT)
        proc.wait(timeout=20)
    except Exception:  # noqa: BLE001
        base.stop_tree(proc)


async def wait_for_mapping(tail, rooms: list[str], timeout: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout
    mapping = call_worker_map(tail.lines)
    while time.monotonic() < deadline and not all(room in mapping for room in rooms):
        await asyncio.sleep(0.25)
        mapping = call_worker_map(tail.lines)
    return mapping


async def mint(room: str, identity: str) -> str:
    return await asyncio.to_thread(
        base.mint_token, room, identity, AGENT_NAME, SECRET, BACKEND_URL
    )


async def run_call(
    label: str, room: str, identity: str, token: str, lines: dict[str, bytes]
) -> dict:
    record: dict = {
        "label": label,
        "room": room,
        "caller_identity": identity,
        "started_at": now_iso(),
        "connected": False,
        "greeting": False,
        "grounded_hours": False,
        "mentions_saturday": False,
        "turns": [],
        "reply": "",
        "error": "",
        "outcome": "error",
    }
    client = base.CallClient(base.SETTINGS.livekit_url, token, identity, lines)
    started = time.monotonic()
    try:
        await client.connect()
        record["connected"] = True
        await client.wait_greeting(timeout=95)
        record["greeting"] = True
        record["greeting_ms"] = round((time.monotonic() - started) * 1000.0, 1)

        for attempt, key in enumerate(("hours_sat", "hours_followup")):
            if attempt == 1 and not ASKS_DAY_RE.search(record["reply"]):
                break
            spoke = time.monotonic()
            await client.speak(key)
            reply = await client.wait_agent_reply(timeout=75)
            record["turns"].append(
                {
                    "line": key,
                    "reply": reply,
                    "reply_round_trip_ms": round(
                        (time.monotonic() - spoke) * 1000.0, 1
                    ),
                }
            )
            record["reply"] = " ".join(
                turn["reply"] for turn in record["turns"] if turn["reply"]
            ).strip()
            record["grounded_hours"] = mentions_six_pm(record["reply"])
            record["mentions_saturday"] = "saturday" in record["reply"].lower()
            if record["grounded_hours"]:
                break
        record["outcome"] = (
            "answered" if record["grounded_hours"] else "answered_unverified"
        )
        base.log(
            f"call {label} room={room} greeting={record['greeting']} "
            f"grounded={record['grounded_hours']} reply={record['reply'][:160]!r}"
        )
    except Exception as exc:  # noqa: BLE001
        record["error"] = f"{type(exc).__name__}: {exc}"
        record["outcome"] = "error"
        base.log(f"FAIL call {label} ({room}): {record['error']}")
    finally:
        record["agent_texts"] = list(client.agent_texts)
        record["caller_texts"] = list(client.caller_texts)
        try:
            await client.close()
        except Exception as exc:  # noqa: BLE001
            record["close_error"] = f"{type(exc).__name__}: {exc}"
        record["total_ms"] = round((time.monotonic() - started) * 1000.0, 1)
        record["finished_at"] = now_iso()
    return record


def call_row(call_id: str) -> dict | None:
    try:
        with base.db_connect() as conn:
            row = conn.execute(
                "select ended_at, outcome, resolved, transferred, cost_inr, "
                "stt_audio_ms, tts_chars from calls where id = %s",
                (call_id,),
            ).fetchone()
    except Exception:  # noqa: BLE001
        return None
    if row is None:
        return None
    return {
        "ended_at": row[0].isoformat() if row[0] else None,
        "outcome": row[1],
        "resolved": bool(row[2]),
        "transferred": bool(row[3]),
        "cost_inr": float(row[4] or 0),
        "stt_audio_ms": row[5],
        "tts_chars": row[6],
    }


def turn_rows(call_ids: list[str]) -> list[dict]:
    try:
        with base.db_connect() as conn:
            rows = conn.execute(
                "select call_id, role, e2e_latency_ms, stt_final_ms, llm_ttft_ms, "
                "llm_total_ms, tts_ttfb_ms from turns "
                "where call_id = any(%s) order by call_id, turn_index",
                (call_ids,),
            ).fetchall()
    except Exception:  # noqa: BLE001
        return []
    return [
        {
            "call_id": row[0],
            "role": row[1],
            "e2e_latency_ms": row[2],
            "stt_final_ms": row[3],
            "llm_ttft_ms": row[4],
            "llm_total_ms": row[5],
            "tts_ttfb_ms": row[6],
        }
        for row in rows
    ]


def wait_for_ended(rooms: list[str], timeout: float = 35.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rows = {room: call_row(room) for room in rooms}
        if all(rows[room] and rows[room].get("ended_at") for room in rooms):
            return
        time.sleep(0.5)


def cleanup_calls(call_ids: list[str]) -> tuple[bool, str]:
    try:
        with base.db_connect() as conn:
            conn.execute("delete from tool_events where call_id = any(%s)", (call_ids,))
            conn.execute("delete from turns where call_id = any(%s)", (call_ids,))
            conn.execute("delete from calls where id = any(%s)", (call_ids,))
            conn.execute(
                "delete from handoff_tickets where call_id = any(%s)", (call_ids,)
            )
            conn.commit()
            remaining = conn.execute(
                "select count(*) from calls where id = any(%s)", (call_ids,)
            ).fetchone()[0]
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"
    return remaining == 0, "" if remaining == 0 else f"{remaining} call row(s) remain"


async def delete_rooms(rooms: list[str]) -> str:
    if not rooms:
        return "no rooms"
    try:
        from livekit import api

        client = api.LiveKitAPI(
            base.SETTINGS.livekit_url,
            base.SETTINGS.livekit_api_key,
            base.SETTINGS.livekit_api_secret,
        )
        accepted = 0
        errors: list[str] = []
        still_present: list[str] | None = None
        try:
            for room in rooms:
                try:
                    await client.room.delete_room(api.DeleteRoomRequest(room=room))
                    accepted += 1
                except Exception as exc:  # noqa: BLE001 - already deleted is fine
                    errors.append(f"{room}:{type(exc).__name__}")
            try:
                listed = await client.room.list_rooms(api.ListRoomsRequest(names=rooms))
                names = {room.name for room in listed.rooms}
                still_present = [room for room in rooms if room in names]
            except Exception:  # noqa: BLE001
                still_present = None
        finally:
            await client.aclose()
        if still_present == []:
            return (
                f"delete accepted for {accepted}/{len(rooms)}; "
                "RoomService list confirms both rooms absent"
            )
        if still_present:
            return (
                f"delete accepted for {accepted}/{len(rooms)}; "
                f"still present: {still_present}"
            )
        return (
            f"delete accepted for {accepted}/{len(rooms)}; "
            f"absence check unavailable ({len(errors)} delete error(s))"
        )
    except Exception as exc:  # noqa: BLE001
        return f"best-effort cleanup failed: {type(exc).__name__}: {exc}"


def write_worker_logs(lines) -> dict[str, str]:
    by_worker: dict[str, list[str]] = {}
    for line in lines:
        match = WORKER_PREFIX_RE.match(line)
        if match:
            by_worker.setdefault(match.group(1), []).append(line)
    paths: dict[str, str] = {}
    for worker_id, worker_lines in by_worker.items():
        path = RESULTS / f"worker_distribution_{worker_id}.log"
        path.write_text("\n".join(worker_lines) + "\n", encoding="utf-8")
        paths[worker_id] = str(path)
    SUPERVISOR_LOG.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return paths


def build_report(
    calls: list[dict],
    supervisor_lines,
    registered: set[str],
    caller_audio_source: str,
    telemetry_wait: str,
    room_cleanup: str,
    db_cleanup: tuple[bool, str],
    db_rows: dict[str, dict | None],
    db_turns: list[dict],
    run_errors: list[str],
) -> dict:
    mapping = call_worker_map(supervisor_lines)
    pids = worker_pids(supervisor_lines)
    worker_logs = write_worker_logs(supervisor_lines)

    for call in calls:
        call["worker_id"] = mapping.get(call["room"])
        call["worker_pid"] = pids.get(call["worker_id"]) if call["worker_id"] else None
        call["db"] = db_rows.get(call["room"])
        call["db_turns"] = [row for row in db_turns if row["call_id"] == call["room"]]

    telemetry: dict[str, dict] = {}
    for worker_id, path in worker_logs.items():
        parsed = resilience.parse_agent_log(path)
        if parsed.get("available"):
            parsed["summary"] = resilience.summarize_telemetry(parsed)
        telemetry[worker_id] = parsed
    telemetry["all"] = resilience.parse_agent_log(str(SUPERVISOR_LOG))
    if telemetry["all"].get("available"):
        telemetry["all"]["summary"] = resilience.summarize_telemetry(telemetry["all"])
    telemetry_observed = any(
        item.get("line_count", 0)
        for item in telemetry.values()
        if isinstance(item, dict)
    )

    concurrent = [call for call in calls if call["label"] in {"call-a", "call-b"}]
    pair_workers = [call.get("worker_id") for call in concurrent]
    pair_distinct = bool(
        len(concurrent) == 2
        and all(pair_workers)
        and pair_workers[0] != pair_workers[1]
    )
    third_used = any(call["label"] == "call-c" for call in calls)
    observed_workers = sorted(
        {
            call.get("worker_id")
            for call in calls
            if call.get("worker_id") is not None
        }
    )
    all_connected = all(call.get("connected") and call.get("greeting") for call in calls)
    reason = (
        "the two concurrent rooms were handled by different workers"
        if pair_distinct
        else "the two concurrent rooms were handled by the same worker"
    )
    if not pair_distinct and third_used:
        reason += (
            "; the third call probed the pool after the collision and is "
            "reported separately"
        )
    verdict = "PASS" if pair_distinct else "FAIL"
    return {
        "generated_at": now_iso(),
        "agent_name": AGENT_NAME,
        "backend_base_url": BACKEND_URL,
        "caller_audio_source": caller_audio_source,
        "workers": [
            {
                "worker_id": worker_id,
                "agent_worker_id": worker_id,
                "pid": pids.get(worker_id),
                "registered": worker_id in registered,
                "rooms": [
                    call["room"]
                    for call in calls
                    if call.get("worker_id") == worker_id
                ],
                "log_path": worker_logs.get(worker_id),
                "telemetry": telemetry.get(worker_id),
            }
            for worker_id in sorted(registered | set(worker_logs))
        ],
        "calls": calls,
        "distribution": {
            "concurrent_rooms": [call["room"] for call in concurrent],
            "concurrent_workers": pair_workers,
            "concurrent_pair_distinct": pair_distinct,
            "third_call_used": third_used,
            "observed_workers": observed_workers,
            "verdict": verdict,
            "reason": reason,
        },
        "calls_summary": {
            "made": len(calls),
            "connected_and_greeted": sum(
                1
                for call in calls
                if call.get("connected") and call.get("greeting")
            ),
            "grounded_hours_reply": sum(
                1 for call in calls if call.get("grounded_hours")
            ),
            "answered": sum(1 for call in calls if call.get("outcome") == "answered"),
            "all_connected_and_greeted": all_connected,
        },
        "telemetry": {
            "observed": telemetry_observed,
            "note": (
                "telemetry batch stats found in worker logs"
                if telemetry_observed
                else "no telemetry-batch lines observed"
            ),
            "wait_result": telemetry_wait,
            "per_worker": telemetry,
        },
        "cleanup": {
            "rooms": room_cleanup,
            "call_rows_removed": db_cleanup[0],
            "call_rows_error": db_cleanup[1],
        },
        "errors": run_errors,
        "verdict": verdict,
    }


def render_markdown(report: dict) -> str:
    lines = [
        "# Two-call worker-distribution evidence",
        "",
        f"- Generated: {report['generated_at']}",
        f"- Agent name: `{report['agent_name']}`",
        f"- Backend: `{report['backend_base_url']}` (rate limiting disabled by the live harness)",
        f"- Caller audio: {report['caller_audio_source']}",
        f"- Distribution verdict: **{report['distribution']['verdict']}** — "
        f"{report['distribution']['reason']}",
        "",
        "## Workers",
        "",
        "| Worker | Supervised PID | Registered | Rooms |",
        "|---|---:|---|---|",
    ]
    for worker in report["workers"]:
        lines.append(
            f"| `{worker['worker_id']}` | {worker['pid']} | "
            f"{'yes' if worker['registered'] else 'no'} | "
            f"{', '.join(worker['rooms']) or '—'} |"
        )
    lines += [
        "",
        "Worker ids are the supervisor's ids and the `AGENT_WORKER_ID` value set "
        "on each child; the PID is the supervised process. On Windows the venv "
        "`python.exe` launcher may own a child interpreter, so this is the PID "
        "the supervisor manages, not necessarily the interpreter's own PID.",
        "",
        "## Calls",
        "",
        "| Call | Room | Worker | Outcome | Greeting ms | Reply round-trip ms | Total ms | 6 PM | Saturday |",
        "|---|---|---|---|---:|---:|---:|---|---|",
    ]
    for call in report["calls"]:
        reply_ms = call["turns"][0]["reply_round_trip_ms"] if call.get("turns") else "—"
        lines.append(
            f"| {call['label']} | `{call['room']}` | "
            f"{call.get('worker_id') or '—'} | {call['outcome']} | "
            f"{call.get('greeting_ms', '—')} | {reply_ms} | "
            f"{call.get('total_ms', '—')} | "
            f"{'yes' if call.get('grounded_hours') else 'no'} | "
            f"{'yes' if call.get('mentions_saturday') else 'no'} |"
        )
    lines += [
        "",
        "Reply round-trip is client-measured from the start of the caller line "
        "through the harness's silence/grace windows; it includes caller audio "
        "playout. The worker-measured end-to-end turn latency is the "
        "`e2e_latency_ms` value in the database section below.",
        "",
        "## Replies",
        "",
    ]
    for call in report["calls"]:
        lines.append(
            f"- **{call['label']}** (`{call['room']}`, "
            f"{call.get('worker_id') or 'unmapped'}): "
            f"{call.get('reply') or '(no reply captured)'}"
        )
        if call.get("error"):
            lines.append(f"  - error: {call['error']}")
    lines += ["", "## Database evidence", ""]
    for call in report["calls"]:
        db = call.get("db")
        if not db:
            lines.append(f"- `{call['room']}`: no `calls` row found")
            continue
        turn_metrics = [
            turn["e2e_latency_ms"]
            for turn in call.get("db_turns", [])
            if turn.get("e2e_latency_ms") is not None
        ]
        lines.append(
            f"- `{call['room']}`: ended={db['ended_at']}, outcome={db['outcome']}, "
            f"cost=₹{db['cost_inr']:.4f}, stt_audio_ms={db['stt_audio_ms']}, "
            f"tts_chars={db['tts_chars']}, e2e_latency_ms={turn_metrics or '—'}"
        )
    lines += [
        "",
        "`abandoned` is the worker's terminal outcome for a completed Q&A call "
        "with no booking or transfer; it is not a failed call.",
        "",
        "## Distribution",
        "",
        f"- Concurrent pair: {', '.join(report['distribution']['concurrent_rooms'])} "
        f"→ workers {report['distribution']['concurrent_workers']}",
        f"- Pair distinct: {report['distribution']['concurrent_pair_distinct']}; "
        f"observed workers across all calls: "
        f"{report['distribution']['observed_workers'] or '—'}",
        "",
        "## Telemetry",
        "",
    ]
    if report["telemetry"]["observed"]:
        lines.append(report["telemetry"]["note"])
        for worker_id, parsed in report["telemetry"]["per_worker"].items():
            if not parsed.get("available"):
                continue
            summary = parsed.get("summary") or {}
            lines.append(
                f"- `{worker_id}`: {parsed.get('line_count', 0)} line(s), "
                f"headline={json.dumps(summary, sort_keys=True)}"
            )
        if report["telemetry"].get("interpretation"):
            lines.append("")
            lines.append(report["telemetry"]["interpretation"])
        lines.append(
            "The MCP shutdown dataclass repr wraps over multiple physical log "
            "lines, so the line count is roughly two per worker for one stats "
            "line."
        )
    else:
        lines.append(
            "No telemetry-batch lines were observed in the worker/MCP logs for "
            "these calls."
        )
    lines += [
        "",
        "## Cleanup",
        "",
        f"- Rooms: {report['cleanup']['rooms']}",
        f"- Call telemetry rows removed: {report['cleanup']['call_rows_removed']}"
        + (
            f" ({report['cleanup']['call_rows_error']})"
            if report["cleanup"]["call_rows_error"]
            else ""
        ),
    ]
    if report["errors"]:
        lines += ["", "## Errors", ""]
        lines += [f"- {error}" for error in report["errors"]]
    lines.append("")
    return "\n".join(lines)


async def main_async(args: argparse.Namespace) -> int:
    global BACKEND_URL, SECRET, AGENT_NAME
    SECRET = "distribution-" + secrets.token_urlsafe(30)
    AGENT_NAME = f"dentora-distribution-{uuid.uuid4().hex[:8]}"
    run_errors: list[str] = []
    backend = None
    supervisor = None
    supervisor_tail = None
    calls: list[dict] = []
    registered: set[str] = set()
    telemetry_wait = "not attempted"
    room_cleanup = "not attempted"
    db_cleanup: tuple[bool, str] = (False, "not attempted")
    caller_audio_source = "unknown"
    db_rows: dict[str, dict | None] = {}
    db_turns: list[dict] = []
    report: dict | None = None
    try:
        lines, caller_audio_source = await prepare_caller_lines()
        base.log(f"caller audio: {caller_audio_source}")
        backend = await asyncio.to_thread(base.start_backend, SECRET)
        BACKEND_URL = backend.base_url
        supervisor, supervisor_tail, registered = await asyncio.to_thread(
            start_supervisor, backend.base_url, AGENT_NAME
        )
        if args.preflight_only:
            base.log("preflight-only: two workers registered; stopping without calls")
            return 0

        run_id = uuid.uuid4().hex[:8]
        rooms = [f"dist-{run_id}-a", f"dist-{run_id}-b"]
        identities = [f"synthetic-caller-{uuid.uuid4().hex[:8]}" for _ in rooms]
        tokens = await asyncio.gather(
            *(mint(room, identity) for room, identity in zip(rooms, identities))
        )
        pair = await asyncio.gather(
            *(
                run_call(label, room, identity, token, lines)
                for label, room, identity, token in zip(
                    ("call-a", "call-b"), rooms, identities, tokens
                )
            )
        )
        calls.extend(pair)
        mapping = await wait_for_mapping(supervisor_tail, rooms)
        pair_workers = [mapping.get(room) for room in rooms]
        if not (
            all(pair_workers)
            and pair_workers[0] != pair_workers[1]
        ):
            base.log(
                "concurrent pair did not land on two distinct workers "
                f"({pair_workers}); making one more short call"
            )
            room = f"dist-{run_id}-c"
            identity = f"synthetic-caller-{uuid.uuid4().hex[:8]}"
            token = await mint(room, identity)
            calls.append(await run_call("call-c", room, identity, token, lines))
            await wait_for_mapping(supervisor_tail, [room])

        # Let the job shutdown callbacks and MCP lifespan flush telemetry.
        connected = [call for call in calls if call.get("connected")]
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            shutdowns = sum(
                1 for line in supervisor_tail.lines if "mcp shutdown" in line.lower()
            )
            if shutdowns >= len(connected):
                telemetry_wait = f"observed {shutdowns} MCP shutdown line(s)"
                break
            await asyncio.sleep(0.5)
        else:
            shutdowns = sum(
                1 for line in supervisor_tail.lines if "mcp shutdown" in line.lower()
            )
            telemetry_wait = (
                f"timed out waiting for MCP shutdown lines "
                f"({shutdowns}/{len(connected)})"
            )

        # Snapshot DB evidence while the rows still exist, then delete them.
        ended_rooms = [call["room"] for call in connected]
        if ended_rooms:
            await asyncio.to_thread(wait_for_ended, ended_rooms)
            db_rows = await asyncio.to_thread(
                lambda: {room: call_row(room) for room in ended_rooms}
            )
            db_turns = await asyncio.to_thread(turn_rows, ended_rooms)
        for call in calls:
            if call.get("error"):
                run_errors.append(f"{call['label']}: {call['error']}")
    except Exception as exc:  # noqa: BLE001
        run_errors.append(f"{type(exc).__name__}: {exc}")
        base.log(f"ERROR {run_errors[-1]}")
    finally:
        if not args.preflight_only:
            room_cleanup = await delete_rooms([call["room"] for call in calls])
        stop_supervisor(supervisor)
        if backend is not None:
            base.stop_tree(backend.proc)
        if calls and not args.preflight_only:
            db_cleanup = await asyncio.to_thread(
                cleanup_calls, [call["room"] for call in calls]
            )
        if not args.preflight_only and supervisor_tail is not None:
            report = build_report(
                calls,
                supervisor_tail.lines,
                registered,
                caller_audio_source,
                telemetry_wait,
                room_cleanup,
                db_cleanup,
                db_rows,
                db_turns,
                run_errors,
            )
        if not args.preflight_only:
            if report is None:
                report = {
                    "generated_at": now_iso(),
                    "agent_name": AGENT_NAME,
                    "backend_base_url": BACKEND_URL,
                    "caller_audio_source": caller_audio_source,
                    "workers": [],
                    "calls": [],
                    "distribution": {
                        "concurrent_rooms": [],
                        "concurrent_workers": [],
                        "concurrent_pair_distinct": False,
                        "third_call_used": False,
                        "observed_workers": [],
                        "verdict": "FAIL",
                        "reason": "the run failed before any call was placed",
                    },
                    "calls_summary": {
                        "made": 0,
                        "connected_and_greeted": 0,
                        "grounded_hours_reply": 0,
                        "answered": 0,
                        "all_connected_and_greeted": False,
                    },
                    "telemetry": {
                        "observed": False,
                        "note": "no telemetry-batch lines observed",
                        "wait_result": telemetry_wait,
                        "per_worker": {},
                    },
                    "cleanup": {
                        "rooms": room_cleanup,
                        "call_rows_removed": db_cleanup[0],
                        "call_rows_error": db_cleanup[1],
                    },
                    "errors": run_errors,
                    "verdict": "FAIL",
                }
            RESULT_JSON.write_text(
                json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            RESULT_MD.write_text(render_markdown(report) + "\n", encoding="utf-8")

    if args.preflight_only:
        return 0
    if report is None:
        return 1
    failed = any(
        not call.get("connected") or not call.get("greeting") for call in calls
    )
    grounded = all(call.get("grounded_hours") for call in calls) if calls else False
    distinct = report["distribution"]["concurrent_pair_distinct"]
    base.log(
        f"RESULT distribution={report['verdict']} calls={len(calls)} "
        f"grounded={grounded} distinct_pair={distinct} errors={run_errors}"
    )
    base.log(f"JSON: {RESULT_JSON}")
    base.log(f"Markdown: {RESULT_MD}")
    return 0 if distinct and not failed and grounded else 1


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--preflight-only",
        action="store_true",
        help="start the backend and two workers, verify registration, make no calls",
    )
    return parser.parse_args(argv)


def main() -> int:
    args = parse_args()
    try:
        return asyncio.run(main_async(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
