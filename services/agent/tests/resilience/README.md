# Resilience benchmark

`load_test.py` is a read-only concurrent benchmark for the Dentora FastAPI
backend. It generates traffic against the public discovery endpoints, the agent
availability gateway, and the auth limiter, then writes a JSON report and a
Markdown summary.

The worker side of load balancing lives in
[`../../scripts/run_workers.py`](../../scripts/run_workers.py): it starts N
LiveKit workers under one agent name so LiveKit dispatches calls across the
pool. This README covers both halves.

## What the benchmark exercises

| Request | Why |
|---|---|
| `GET /api/clinic` | Cached public read; exercises the response cache |
| `GET /api/services` | Cached public read |
| `GET /api/agent/availability` | Agent gateway read; query parameters are read from `/openapi.json` at runtime (a real service id comes from the services endpoint, plus today's date window) |
| `POST /api/auth/login` | Deliberately bad credentials; trips the auth limiter so 429 + `Retry-After` can be checked |
| `GET /api/analytics/summary` | Only with `--token`; its `resilience` block is read if the backend exposes one |

The only POST is the invalid login. No clinic record is created or changed.

The harness also snapshots the backend's `/api/health` `resilience` block before
and after the measured run. That block reports `cache.hits`, `cache.misses`, and
`rate_limiter.rejected`, which is where the current backend exposes its
counters.

## Prerequisites

From the repo root, with the project virtualenv already created (see the
[root README](../../../../README.md)):

```bat
:: Windows (cmd)
.venv\Scripts\python.exe -m pip install -r Backend\requirements.txt
.venv\Scripts\python.exe -m pip install -e "services/agent[dev]"
```

```bash
# macOS / Linux / Git Bash
.venv/bin/python -m pip install -r Backend/requirements.txt
.venv/bin/python -m pip install -e "services/agent[dev]"
```

The backend needs `Backend/.env` (or exported `DATABASE_URL`), run migrations,
and seeded demo data:

```bash
make backend-migrate
make backend-seed
```

## 1. Start the backend

```bash
# repo root; uses the `python` on PATH (activate the venv first)
make backend
```

Equivalent explicit commands:

```bat
:: Windows
cd Backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

```bash
# macOS / Linux / Git Bash
cd Backend
../.venv/bin/python -m uvicorn app.main:app --port 8000
```

Check it is ready:

```bash
curl -s http://127.0.0.1:8000/api/health
```

## 2. Start two workers

```bash
# repo root; default 2 workers, overridable with AGENT_WORKERS
make workers
```

or directly:

```bash
cd services/agent
python scripts/run_workers.py
python scripts/run_workers.py --workers 4
```

```bat
:: Windows
.venv\Scripts\python.exe services\agent\scripts\run_workers.py --workers 2
```

All children run `python -m agent.main dev` with the inherited environment, so
they register the same `LIVEKIT_AGENT_NAME` (`dental-agent` by default) and
LiveKit dispatches every new job to any free worker in that pool. The
supervisor:

- forwards `SIGINT`/`SIGTERM` (Windows: `CTRL_BREAK`) and waits
  `--grace-seconds` (default 15) before terminating, then killing;
- restarts an unexpectedly exited worker with exponential backoff from 0.5 s
  doubling to 30 s, reset after 60 s of uptime;
- logs worker id, PID, restarts, `calls_started`, and best-effort
  `active_calls` (once a worker logs its own `active=<n>` or
  `active_calls=<n>` count that value wins; otherwise `call started` lines are
  counted) plus a 15-second heartbeat;
- sets `AGENT_WORKER_ID`, `AGENT_WORKER_INDEX`, and `AGENT_WORKER_COUNT` on each
  child for log attribution only.

`AGENT_WORKERS=4 make workers` and `--max-restarts N` (0 = unlimited) are the
usual knobs. A second Ctrl+C forces immediate termination.

## 3. Run the benchmark

With the backend on port 8000 and the workers running:

```bash
# repo root
make load-test
```

or directly, with explicit options:

```bash
cd services/agent
python tests/resilience/load_test.py \
  --concurrency 20 \
  --duration 20 \
  --output tests/resilience/results/load_test_report.json
```

Against a different backend or with a staff token:

```bash
python tests/resilience/load_test.py \
  --base-url http://127.0.0.1:8000 \
  --concurrency 20 --duration 20 \
  --token "$STAFF_TOKEN" \
  --agent-log /path/to/agent-worker.log
```

The staff token is a `DOCTOR` or `ADMIN` bearer JWT (for example from
`POST /api/auth/login`, or `python -m app.cli bootstrap-admin` in `Backend/`).
Without it, `/api/analytics/summary` is skipped and reported as skipped.

### Options and environment

| Option | Environment | Default |
|---|---|---|
| `--base-url` | `LOAD_TEST_BASE_URL` | `http://127.0.0.1:8000` |
| `--concurrency` | `LOAD_TEST_CONCURRENCY` | `20` |
| `--duration` | `LOAD_TEST_DURATION` | `20` seconds |
| `--token` | `LOAD_TEST_TOKEN` | none |
| `--agent-log` | `LOAD_TEST_AGENT_LOG` | none |
| `--output` | `LOAD_TEST_OUTPUT` | `tests/resilience/results/load_test_report.json` |
| `--timeout` | `LOAD_TEST_TIMEOUT` | `10` seconds |

`--output` may be a `.json` file or a directory. The Markdown summary is
written next to the JSON file with the same stem.

`--duration` is the window in which new requests are dispatched; the run can
extend by up to one request timeout while in-flight calls drain. The report's
`measured_seconds` is the actual wall time, and throughput uses it.

## 4. Read the report

Default paths, relative to the repo root:

- `services/agent/tests/resilience/results/load_test_report.json`
- `services/agent/tests/resilience/results/load_test_report.md`

The script also prints the absolute paths and a one-screen summary. The JSON
contains:

- `summary`: request count, throughput, status-code counts, 5xx/429 totals,
  `Retry-After` coverage, transport errors, and P50/P95/P99 latency;
- `endpoints`: per-endpoint statuses, latency, params, and error samples;
- `resilience`: the source of the counters, normalized `cache_hits`,
  `cache_misses`, `limiter_rejections`, plus the raw analytics/health blocks and
  resilience-related headers;
- `agent_telemetry`: parsed telemetry-batch flush/drop/queue statistics;
- `assertions`, `warnings`, `assumptions`, and `passed`.

### Pass/fail

The process exits:

- `0` — no 5xx, every 429 carried a `Retry-After`, and no transport errors;
- `1` — at least one of those assertions failed;
- `2` — the benchmark could not start (no `/openapi.json`, no endpoints, bad
  arguments).

A run with zero 429s is not a failure, but it emits a warning: the auth limiter
may be disabled, the generated load may be below the burst, or the duration may
be too short.

## Resilience block assumptions

The backend is being changed in parallel, so the parser is deliberately
tolerant:

1. `/api/analytics/summary` is searched for a top-level `resilience` object, a
   `*resilience*` key, or a `resilience` object under `metrics`,
   `observability`, or `stats`. If found, it is the named source.
2. Otherwise the `/api/health` `resilience` block (cache and rate-limiter
   counters) is read before and after the run, and the delta is reported. This
   is where the current backend exposes `cache.hits`, `cache.misses`, and
   `rate_limiter.rejected`.
3. Otherwise resilience-related headers are aggregated (`X-Cache`,
   `X-RateLimit-*`, `Retry-After`, `Cache-Control`, and any header containing
   `cache`, `rate`, `limit`, `retry`, `resilience`, `throttl`, or `backoff`).
4. Nested counter names are flattened and mapped onto `cache_hits`,
   `cache_misses`, and `limiter_rejections` by keyword, so a rename inside the
   block does not break the report.

`/api/health` shares the public per-IP bucket. After a run that exhausts it, the
post-run probe honors `Retry-After` for up to four attempts; the probe requests
are not counted in the benchmark statistics.

## Agent telemetry log

`--agent-log PATH` scans a worker log for lines containing `telemetry` or a
`batch` line mentioning `flush`, `drop`, or `queue`. Both text `key=value`
pairs and JSON objects are accepted, so the exact format can change without
breaking the report. The current worker's call-end line, for example, is
matched:

```text
INFO:agent.metrics:tool_events before call end: ToolEventBatchStats(queued=0, flushed=12, dropped=1, batches=3, failures=0)
```

Every numeric field is reported with its count, sum, max, and last value; a
heuristic headline sums `flush`/`sent` fields, sums `drop`/`failed` fields, and
takes the maximum of `queue`/`pending`/`backlog`.

Point it at a log captured while the benchmark was running. Redirect worker
output to a file if needed:

```bash
python scripts/run_workers.py 2>&1 | tee /tmp/dentora-workers.log
python tests/resilience/load_test.py --agent-log /tmp/dentora-workers.log
```

## Rate limits on vs. off

With the default backend settings the public bucket is 60/min per IP and the
auth bucket is 5/min with a burst of 10, so a 20-client run intentionally
produces far more 429s than 200s. That is the point: it verifies rejection
behaviour and `Retry-After` presence.

For a latency/cache measurement without rejection noise, start a second
backend process with the limiter disabled (do not change the shared `.env`):

```bash
cd Backend
RATE_LIMIT_ENABLED=false ../.venv/bin/python -m uvicorn app.main:app --port 8010
```

```bat
cd Backend
set RATE_LIMIT_ENABLED=false && ..\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8010
```

then run `--base-url http://127.0.0.1:8010`. Keep the normal instance on 8000
for the 429 run.

## Reference run (local, 2026-12-05)

One uvicorn process on `http://127.0.0.1:8000`, 20 clients, 20 seconds,
rate limiting enabled, no staff token:

| Metric | Value |
|---|---:|
| Requests | 6,124 |
| Throughput | 268 req/s |
| Statuses | 200 ×154, 401 ×4, 429 ×5,966 |
| 5xx | 0 |
| 429 with `Retry-After` | 5,966 / 5,966 |
| P50 / P95 latency | 24 ms / 163 ms |
| Cache hits / misses (health delta) | 139 / 15 |
| Limiter rejections (health delta) | 5,966 |

A second run with `RATE_LIMIT_ENABLED=false` (10 seconds) produced 334
requests, 0 5xx, 0 429s, 234 cache hits / 15 misses (93.6% hit rate), and no
transport errors. Latency there is dominated by the remote Neon round trips
(availability and the deliberately slow Argon2 dummy verification on bad
logins), not by the harness.

These numbers are environment-dependent; record the command and backend
settings with each run.

## Two-live-call worker distribution (live voice)

`two_call_distribution.py` starts the real backend on a free port and two
workers through `scripts/run_workers.py`, then places two concurrent short
calls asking for the Saturday closing time with the cached synthetic caller
line. It maps each room to the worker that logged `call started` under its
supervisor prefix, asserts the concurrent pair landed on different workers, and
makes at most one extra call if it did not. It never books and creates no
patient fixture.

```bash
# registration only; no voice calls
python services/agent/tests/resilience/two_call_distribution.py --preflight-only

# two concurrent live calls (uses Sarvam STT/LLM/TTS through the agent)
python services/agent/tests/resilience/two_call_distribution.py
```

Artifacts, all under `tests/resilience/results/`:

- `worker_distribution.json` and `worker_distribution.md`
- `worker_distribution_supervisor.log` and `worker_distribution_worker-*.log`
- `audio/agent-*.wav` (captured agent audio; caller WAVs are read from the
  live-verification cache, so no caller TTS synthesis is charged)

Reference run (2026-12-05): **PASS**. `dist-...-a` was handled by `worker-1`
(supervised PID 37752) and `dist-...-b` by `worker-0` (PID 8532); both replied
with a grounded 6 PM Saturday closing time. Worker-measured end-to-end turn
latency was 1.594 s and 2.492 s. MCP shutdown telemetry was observed for both
workers with `queued=0, flushed=0, dropped=0, batches=0`, so nothing was
pending or lost at shutdown. Rooms were deleted (verified absent through
LiveKit RoomService) and the two call telemetry rows were removed. The worker's
terminal DB outcome for a completed Q&A call with no booking is `abandoned`,
which is not a failed call.
