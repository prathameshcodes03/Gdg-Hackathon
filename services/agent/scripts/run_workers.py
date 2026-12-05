#!/usr/bin/env python3
"""Run several LiveKit agent workers behind one agent name.

LiveKit dispatches a job to any registered worker advertising the requested
agent name, so starting N processes that all run ``python -m agent.main dev``
with the same ``LIVEKIT_AGENT_NAME`` spreads calls across them. This supervisor
only launches and watches those processes; it never imports the agent package,
so it adds no dependencies and cannot change worker behaviour.

Usage (from the repo root or services/agent):

    python scripts/run_workers.py                 # AGENT_WORKERS or 2
    python scripts/run_workers.py --workers 4

Behaviour:

* workers inherit the environment (including the repo-root ``.env`` files that
  ``agent.main`` loads), so every child registers the same agent name;
* SIGINT/SIGTERM are forwarded to all children, then the supervisor waits for
  a graceful exit before terminating, then killing;
* a worker that exits while the supervisor is running is restarted with
  exponential backoff (0.5 s doubling to 30 s; reset after 60 s of uptime);
* worker PID, worker id, call counters and a periodic heartbeat are logged.
  "Active calls" uses the worker's own ``active=<n>`` / ``active_calls=<n>``
  count once one is logged (the call-slot limiter does); until then it counts
  the agent's ``call started`` lines and decrements on
  ``call ended``/``call finished``.

Exit codes: 0 after a requested shutdown, 2 for invalid arguments, 3 if
``--max-restarts`` is exceeded (0 means unlimited).
"""

from __future__ import annotations

import argparse
import os
import re
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parents[1]  # services/agent
WORKER_COMMAND = (sys.executable, "-m", "agent.main", "dev")

DEFAULT_WORKERS = 2
BACKOFF_BASE_SECONDS = 0.5
BACKOFF_CAP_SECONDS = 30.0
STABLE_UPTIME_SECONDS = 60.0
HEARTBEAT_SECONDS = 15.0
POLL_SECONDS = 0.25
TERMINATE_WAIT_SECONDS = 3.0

_CALL_STARTED_RE = re.compile(r"\bcall started\b", re.IGNORECASE)
_CALL_ENDED_RE = re.compile(
    r"\bcall (?:ended|finished|closed)\b|\bcall shutdown\b", re.IGNORECASE
)
# Matches the worker's own "call slot acquired | ... active=2 peak=3 limit=10"
# lines, a telemetry "active_calls=2", and "active calls: 2".
_ACTIVE_CALLS_RE = re.compile(
    r"\bactive(?:[_ ]calls?)?\b\s*[=:]\s*(\d+)", re.IGNORECASE
)

# A signal handler can interrupt a thread while it holds the print lock, so the
# handler's own log() call must be able to re-enter it.
_print_lock = threading.RLock()
_state_lock = threading.Lock()


def log(message: str) -> None:
    with _print_lock:
        print(f"[run_workers] {message}", flush=True)


def _env_positive_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        log(f"ignoring {name}={raw!r}: expected an integer")
        return default
    if value < 1:
        log(f"ignoring {name}={raw!r}: expected a positive integer")
        return default
    return value


@dataclass
class Worker:
    index: int
    worker_id: str
    proc: subprocess.Popen | None = None
    reader: threading.Thread | None = None
    pid: int | None = None
    started_at: float = 0.0
    restarts: int = 0
    backoff: float = 0.0
    next_start_at: float = 0.0
    last_exit_code: int | None = None
    calls_started: int = 0
    active_calls: int = 0
    authoritative_active: bool = False


def _observe_output(worker: Worker, line: str) -> None:
    """Update best-effort call counters from a worker log line."""
    with _state_lock:
        match = _ACTIVE_CALLS_RE.search(line)
        if match:
            worker.active_calls = max(0, int(match.group(1)))
            worker.authoritative_active = True
        elif worker.authoritative_active:
            # The worker reports its own active count; do not double-count the
            # lifecycle lines that accompany it.
            if _CALL_STARTED_RE.search(line):
                worker.calls_started += 1
        elif _CALL_STARTED_RE.search(line):
            worker.calls_started += 1
            worker.active_calls += 1
        elif _CALL_ENDED_RE.search(line):
            worker.active_calls = max(0, worker.active_calls - 1)


def _pump_output(worker: Worker, stream) -> None:
    """Mirror a child's combined stdout/stderr and watch it for counters."""
    try:
        for line in stream:
            with _print_lock:
                sys.stdout.write(f"[{worker.worker_id}] {line}")
                sys.stdout.flush()
            _observe_output(worker, line)
    except (ValueError, OSError):
        # The pipe was closed while the supervisor was shutting down.
        pass
    finally:
        try:
            stream.close()
        except OSError:
            pass


def _child_env(worker: Worker, worker_count: int) -> dict[str, str]:
    env = os.environ.copy()
    # The agent reads none of these today; they make multi-worker logs and
    # future telemetry attributable without changing worker configuration.
    env["AGENT_WORKER_ID"] = worker.worker_id
    env["AGENT_WORKER_INDEX"] = str(worker.index)
    env["AGENT_WORKER_COUNT"] = str(worker_count)
    env["PYTHONUNBUFFERED"] = "1"
    # Match the supervisor's UTF-8 pipe decoding even when stdout/stderr are
    # redirected on Windows (where the locale default would be cp1252).
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _popen_kwargs() -> dict:
    kwargs: dict = {
        "cwd": str(AGENT_DIR),
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "bufsize": 1,
        "env": None,  # set per worker
    }
    if os.name == "nt":
        # Isolate the process group so the supervisor can forward a polite
        # CTRL_BREAK_EVENT instead of the terminal's Ctrl+C hitting everyone.
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        # Equivalent on POSIX: new session/process group, forwarded explicitly.
        kwargs["start_new_session"] = True
    return kwargs


def start_worker(worker: Worker, worker_count: int) -> bool:
    kwargs = _popen_kwargs()
    kwargs["env"] = _child_env(worker, worker_count)
    try:
        proc = subprocess.Popen(list(WORKER_COMMAND), **kwargs)
    except OSError as exc:
        log(f"worker={worker.worker_id} failed to start: {exc}")
        return False
    worker.proc = proc
    worker.pid = proc.pid
    worker.started_at = time.monotonic()
    worker.reader = threading.Thread(
        target=_pump_output,
        args=(worker, proc.stdout),
        name=f"output-{worker.worker_id}",
        daemon=True,
    )
    worker.reader.start()
    restart_note = f" (restart #{worker.restarts})" if worker.restarts else ""
    log(
        f"started worker={worker.worker_id} pid={proc.pid}{restart_note} "
        f"cwd={AGENT_DIR} cmd={' '.join(WORKER_COMMAND)}"
    )
    return True


def _signal_worker(worker: Worker, sig: int) -> None:
    proc = worker.proc
    if proc is None or proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            # CTRL_BREAK_EVENT is the only graceful console signal we can send
            # to a CREATE_NEW_PROCESS_GROUP child from another process.
            proc.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            os.killpg(os.getpgid(proc.pid), sig)
    except (ProcessLookupError, PermissionError, OSError, ValueError):
        try:
            proc.terminate()
        except OSError:
            pass


def _wait_workers(workers: list[Worker], deadline: float) -> None:
    for worker in workers:
        proc = worker.proc
        if proc is None or proc.poll() is not None:
            continue
        remaining = max(0.0, deadline - time.monotonic())
        try:
            proc.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            pass


def _terminate_remaining(workers: list[Worker]) -> None:
    for worker in workers:
        proc = worker.proc
        if proc is None or proc.poll() is not None:
            continue
        log(f"worker={worker.worker_id} pid={worker.pid} did not exit; terminating")
        try:
            proc.terminate()
        except OSError:
            pass
    deadline = time.monotonic() + TERMINATE_WAIT_SECONDS
    _wait_workers(workers, deadline)

    for worker in workers:
        proc = worker.proc
        if proc is None or proc.poll() is not None:
            continue
        log(f"worker={worker.worker_id} pid={worker.pid} still alive; killing")
        try:
            proc.kill()
        except OSError:
            pass
    _wait_workers(workers, time.monotonic() + TERMINATE_WAIT_SECONDS)


def shutdown(
    workers: list[Worker], *, grace_seconds: float, force: bool = False
) -> None:
    running = [w for w in workers if w.proc is not None and w.proc.poll() is None]
    if not running:
        return
    signal_name = "SIGINT" if os.name != "nt" else "CTRL_BREAK"
    log(f"stopping {len(running)} worker(s); forwarding {signal_name}")
    for worker in running:
        _signal_worker(worker, signal.SIGINT)

    if not force:
        _wait_workers(running, time.monotonic() + grace_seconds)
    _terminate_remaining(running)

    for worker in workers:
        proc = worker.proc
        if proc is not None:
            code = proc.poll()
            if code is not None:
                log(f"worker={worker.worker_id} pid={worker.pid} stopped code={code}")
        if worker.reader is not None:
            worker.reader.join(timeout=2.0)


def _schedule_restart(worker: Worker, now: float, *, stable_uptime: float | None) -> float:
    """Advance the worker's exponential backoff and schedule its next start."""
    if (
        stable_uptime is not None
        and worker.restarts
        and stable_uptime >= STABLE_UPTIME_SECONDS
    ):
        worker.backoff = 0.0  # it ran long enough; treat the next crash as fresh
    if worker.backoff <= 0:
        worker.backoff = BACKOFF_BASE_SECONDS
    else:
        worker.backoff = min(worker.backoff * 2, BACKOFF_CAP_SECONDS)
    worker.restarts += 1
    worker.next_start_at = now + worker.backoff
    return worker.backoff


def _max_restarts_exceeded(worker: Worker, max_restarts: int) -> bool:
    return bool(max_restarts) and worker.restarts > max_restarts


def _heartbeat(workers: list[Worker], elapsed: float) -> None:
    with _state_lock:
        parts = []
        for worker in workers:
            if worker.proc is not None and worker.proc.poll() is None:
                state = "running"
            elif worker.proc is None:
                state = "restarting"
            else:
                state = "exited"
            parts.append(
                f"worker={worker.worker_id} pid={worker.pid} {state} "
                f"active_calls={worker.active_calls} "
                f"calls_started={worker.calls_started} restarts={worker.restarts}"
            )
        total_active = sum(w.active_calls for w in workers)
        total_started = sum(w.calls_started for w in workers)
    log(
        f"heartbeat uptime={elapsed:.0f}s active_calls={total_active} "
        f"calls_started={total_started} | " + " | ".join(parts)
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run N LiveKit agent workers under one agent name and supervise them."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=_env_positive_int("AGENT_WORKERS", DEFAULT_WORKERS),
        help="number of worker processes (env: AGENT_WORKERS)",
    )
    parser.add_argument(
        "--grace-seconds",
        type=float,
        default=15.0,
        help="how long to wait for a graceful exit after SIGINT/SIGTERM",
    )
    parser.add_argument(
        "--max-restarts",
        type=int,
        default=0,
        help="stop after this many restarts per worker; 0 means unlimited",
    )
    args = parser.parse_args(argv)
    if args.workers < 1:
        parser.error("--workers must be at least 1")
    if args.grace_seconds < 0:
        parser.error("--grace-seconds must not be negative")
    if args.max_restarts < 0:
        parser.error("--max-restarts must not be negative")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    workers = [
        Worker(index=index, worker_id=f"worker-{index}")
        for index in range(args.workers)
    ]

    stop = threading.Event()
    force = threading.Event()

    def handle_signal(signum, _frame) -> None:
        if stop.is_set():
            force.set()
            log(f"received signal {signum} again; forcing shutdown")
        else:
            log(f"received signal {signum}; shutting down gracefully")
            stop.set()

    for name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, handle_signal)
            except (ValueError, OSError):
                pass
    sigbreak = getattr(signal, "SIGBREAK", None)  # Windows console Ctrl+Break
    if sigbreak is not None:
        try:
            signal.signal(sigbreak, handle_signal)
        except (ValueError, OSError):
            pass

    log(
        f"supervisor starting workers={args.workers} "
        f"agent_dir={AGENT_DIR} python={sys.executable}"
    )
    log(
        "workers share the inherited environment; keep LIVEKIT_AGENT_NAME "
        "identical across them so LiveKit dispatches over one pool"
    )
    started_at = time.monotonic()
    next_heartbeat = started_at + HEARTBEAT_SECONDS
    exit_code = 0
    try:
        while not stop.is_set():
            now = time.monotonic()
            for worker in workers:
                if stop.is_set():
                    break
                if worker.proc is None:
                    if now < worker.next_start_at:
                        continue
                    if start_worker(worker, args.workers):
                        continue
                    delay = _schedule_restart(worker, now, stable_uptime=None)
                    log(
                        f"worker={worker.worker_id} will retry in {delay:.1f}s "
                        f"(restart #{worker.restarts})"
                    )
                    if _max_restarts_exceeded(worker, args.max_restarts):
                        log(
                            f"worker={worker.worker_id} exceeded "
                            f"--max-restarts={args.max_restarts}; stopping supervisor"
                        )
                        stop.set()
                        exit_code = 3
                        break
                    continue

                code = worker.proc.poll()
                if code is None:
                    continue

                uptime = now - worker.started_at
                worker.last_exit_code = code
                worker.proc = None
                with _state_lock:
                    # Calls that were in flight on a dead worker are gone.
                    worker.active_calls = 0
                log(
                    f"worker={worker.worker_id} pid={worker.pid} exited "
                    f"code={code} after {uptime:.1f}s"
                )
                if worker.reader is not None:
                    worker.reader.join(timeout=0.5)
                delay = _schedule_restart(
                    worker, now, stable_uptime=uptime
                )
                log(
                    f"worker={worker.worker_id} restarting in "
                    f"{delay:.1f}s (restart #{worker.restarts})"
                )
                if _max_restarts_exceeded(worker, args.max_restarts):
                    log(
                        f"worker={worker.worker_id} exceeded "
                        f"--max-restarts={args.max_restarts}; stopping supervisor"
                    )
                    stop.set()
                    exit_code = 3
                    break

            if not stop.is_set() and time.monotonic() >= next_heartbeat:
                _heartbeat(workers, time.monotonic() - started_at)
                next_heartbeat = time.monotonic() + HEARTBEAT_SECONDS

            if not stop.is_set():
                stop.wait(POLL_SECONDS)
    except KeyboardInterrupt:
        log("keyboard interrupt; shutting down")
    finally:
        shutdown(workers, grace_seconds=args.grace_seconds, force=force.is_set())
    log("supervisor stopped")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
