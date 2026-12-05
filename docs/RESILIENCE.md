# Resilience and operations — Dentora voice agent

**Status:** accepted and implemented in this branch; the verification results
and deliberate gaps are in
[§15](#15-implementation-status-and-verification).
**Date:** 5 December 2026.
**Scope:** the browser caller, staff console, FastAPI backend, LiveKit agent
workers, MCP stdio servers, and Neon Postgres.

This is an ADR plus the operations runbook for the five resilience concerns in
the challenge: **rate limiting, caching, batching, queueing, and load
balancing**. It records what is implemented, what is partial, and what is still
deferred. The companion invariants (identity, confirmation, idempotency)
live in [ARCHITECTURE.md](ARCHITECTURE.md#safety-invariants) and
[CONTRACT.md](CONTRACT.md).

## 1. Context and forces

- The critical failure is a **false booking confirmation**, not a dropped
  analytics row. Telemetry and cache failures must never change what the caller
  hears or what the backend commits.
- The deployment is deliberately small: **one FastAPI process**, **two LiveKit
  agent workers by default** under one agent name, **one MCP stdio subprocess
  per call**, and **Neon Postgres only**. There is no Redis, broker, or outbox.
- The hackathon runs on free credits. Rate limits protect shared provider
  quotas; caches and batching reduce paid calls and database round trips.
- LiveKit Cloud dispatches a job to any registered worker advertising the
  requested agent name. It does not provide a global provider-call budget, so
  the worker and the MCP subprocess enforce their own bounds.

## 2. Decision

1. Keep all coordination in process or in Neon. One uvicorn process makes an
   in-process token bucket and TTL cache **exact**; no distributed cache is
   needed at this scale.
2. Enforce narrow, keyed rate limits with a `429` and an integer `Retry-After`:
   auth, agent gateway, staff APIs, and public discovery.
3. Retry only transient failures, with exponential backoff and jitter, and only
   where the operation is safe to repeat. When retries are exhausted the agent
   speaks an honest fallback; it never claims success.
4. Cache only read-mostly facts with explicit TTLs and mutation invalidation.
   Never cache identity, patient records, appointments, or live queues.
5. Batch only append-only telemetry. Bookings, identity checks, and handoffs
   stay synchronous and individually acknowledged.
6. Bound telemetry with a drop-oldest queue and counters, so a slow or
   unavailable database cannot grow memory or block a live call.
7. Run two workers behind one agent name; document that the pool ceiling is a
   deployment convention (2 workers × 10 calls, each with 4 outbound slots),
   not a cluster-wide provider semaphore.

## 3. Topology

```
 Browser caller / staff console
   │  WebRTC audio + data
   ▼
 LiveKit Cloud room ── explicit dispatch by agent name (LIVEKIT_AGENT_NAME)
   │
   ├──────────────────────────────┐
   ▼                              ▼
 Agent worker 1                   Agent worker 2          (run_workers.py, default 2)
 ┌──────────────────────────┐     ┌──────────────────────────┐
 │ up to 10 concurrent calls│     │ up to 10 concurrent calls│
 │ per call:                │     │ per call:                │
 │   MCP stdio subprocess   │     │   MCP stdio subprocess   │
 │   ≤ 4 outbound requests  │     │   ≤ 4 outbound requests  │
 │   tool_events buffer     │     │   tool_events buffer     │
 └────────────┬─────────────┘     └────────────┬─────────────┘
              │  HTTP /api/agent                │
              └───────────────┬─────────────────┘
                              ▼
                 FastAPI — one uvicorn process
                 ├─ shared in-process token bucket
                 ├─ in-process TTL response cache
                 └─ Cache-Control policy
                              │
                              ▼
                 Neon Postgres (only state store)
                 ├─ business schema (Alembic)
                 └─ agent schema: calls/turns/tool_events/kb_chunks/kb_query_cache
```

Three process types, one contract:

- **FastAPI** owns business state and the `/api/agent` gateway. Because exactly
  one uvicorn process serves it, the limiter and response cache see every
  request and their counts are exact.
- **Agent workers** own conversation, confirmation gates, and tool audit.
  LiveKit distributes calls across workers registered with the same
  `LIVEKIT_AGENT_NAME`.
- **MCP stdio** owns one subprocess per call. It holds that call's outbound
  concurrency semaphore, KB cache access, and telemetry buffer.

If the backend is ever scaled to more than one uvicorn process or host, the
limiter and cache stop being exact; that is called out in
[risks](#12-risks-and-approximations).

## 4. Rate limiting

All limits use one shared in-process token bucket
(`Backend/app/core/security.py`). A bucket holds `burst` tokens and refills at
`per_minute / 60` tokens per second. A rejected request receives `429` with the
existing error envelope and an integer `Retry-After` header.

| Surface | Bucket key | Sustained | Burst | Notes |
| --- | --- | ---: | ---: | --- |
| `POST /api/auth/login`, `POST /api/auth/register` | client IP | 5/min | 10 | Credential guessing and registration spam |
| `POST /api/auth/register/request-otp` (per email) | IP + email | 3/min | 3 | Additional OTP resend guard inside the auth policy |
| `/api/agent/*` | `X-Call-Id` (bounded to 200 chars) | 60/min | 60 | One bucket per live call when the MCP tool sends the header; otherwise an anonymous IP-scoped bucket |
| `/api/agent/*` safety ceiling | client IP | 120/min | 120 | Independent bucket; catches missing/forged call ids |
| Staff APIs (`/api/calls`, `/api/analytics`, `/api/handoffs`, `/api/admin`, `/api/livekit/token`) | JWT `sub` | 120/min | 120 | Invalid bearer tokens fall back to the IP bucket |
| Public reads (`/api/health`, `/api/clinic`, `/api/services`, `/api/dentists`, `/api/availability`) | client IP | 60/min | 60 | One bucket shared by the public read surface |
| `POST /api/patients`, `POST /api/appointments` | client IP | 60/min | 60 | Same public bucket as the discovery reads |

Implementation rules:

- `X-Forwarded-For` is **not** trusted. The key is the direct peer address,
  because this deployment has no configured trusted proxy. A future proxy must
  terminate at the backend or add an explicit trusted-hop configuration before
  the key changes.
- The raw `Authorization` header is never used as a key or logged. The staff
  limiter derives the subject from the JWT; an invalid token is limited by IP.
- The agent gateway consumes **both** the call bucket and the IP bucket. If
  either rejects, the request is rejected with the longer retry delay. This
  keeps a single misbehaving call from exhausting the shared IP ceiling and
  keeps forged call ids from bypassing the ceiling.
- A bucket key is created lazily. Idle buckets are pruned once they are full
  again and at least 60 seconds old, so keys cannot grow without bound.
- Policy changes start a fresh bucket for the affected key, so tightening a
  limit cannot be bypassed with previously accrued tokens.
- `RATE_LIMIT_ENABLED=false` disables every policy. It exists for local
  benchmarking; production keeps it on.
- `/api/health` shares the public 60/min/IP bucket; `/api/agent/health` shares
  the agent gateway policy. They are cheap readiness probes, but they are not
  exempt from abuse protection.
- Route wiring: `enforce_auth_rate_limit` on the four auth endpoints,
  `enforce_agent_rate_limits` as an `/api/agent` router dependency,
  `enforce_staff_rate_limit` on the staff/admin/call/handoff/livekit routers,
  and `enforce_public_rate_limit` on the public read routers plus patients and
  appointment creation.

The `429` body keeps the standard envelope:

```json
{
  "error": {
    "code": "RATE_LIMITED",
    "message": "Too many requests. Please slow down.",
    "details": { "retry_after_seconds": 12 }
  }
}
```

`Retry-After` is always at least 1 second and is also present in
`details.retry_after_seconds` for the browser.

**Status:** implemented. The token bucket, policy helpers, defaults, route
dependencies, and `Retry-After` handling live in
`Backend/app/core/security.py`, `Backend/app/core/config.py`, and
`Backend/app/core/exceptions.py`. The unit coverage is
`Backend/tests/test_rate_limiting.py` (token-bucket refill, burst, per-call and
per-IP keys, staff subject keying, disabled mode, and the `Retry-After`
header).

## 5. Provider and tool calls

### 5.1 Retries

| Call class | Attempts | Backoff | Idempotency rule |
| --- | ---: | --- | --- |
| LLM / STT / TTS provider streams | 3 (initial + 2 retries) | 0.5 s base, doubling, ±25 % jitter, capped at 8 s | LiveKit's stream loops replay only when safe; auth/other `4xx` are not retried |
| Handoff ticket creation | 3 (initial + 2 retries) | 0.25 s base, doubling, plus up to 25 % jitter | The backend's handoff endpoint is idempotent per live call; a retry cannot duplicate the ticket |
| Read tools (`get_business_info`, `get_services`, `get_availability`, `list_appointments`, `get_appointment`) | 1 today | — | Safe to add retries; not yet wired |
| Mutations (`book`, `reschedule`, `cancel`) | 1 in the MCP client | — | A retry is safe only with the **same** idempotency key and confirmation grant; the backend replays the stored result |
| Unknown-outcome timeout after a mutation | Caller/prompt-driven retry | Same key and grant only | Never a new key; never claim success until a 2xx response is read back |

Provider retries are implemented in `services/agent/agent/providers.py` as
`RetryingLLM`, `RetryingSTT`, and `RetryingTTS` wrappers around the selected
plugins. They do not re-implement streaming: they inject
`RetryingAPIConnectOptions` into the plugin's `chat` / `synthesize` / `stream` /
`recognize` call so LiveKit's own retry loop keeps ownership of replay and
metrics. Only transient failures are retried (`429`, `5xx`, connection errors,
timeouts); an explicit `max_retry=0` from a caller is preserved. When the final
unrecoverable provider error arrives, `services/agent/agent/main.py` speaks one
short, booking-free apology through TTS only and ends the call. If TTS is the
failed provider, it ends without speaking and logs the failure.

`_call_with_retry` in `services/agent/agent/tools/mcp_server.py` retries only
timeouts, connection errors, `429`, and `5xx`. Any other `4xx` is final. The
delay is `base * 2^(attempt-1)` with up to 25 % positive jitter. After the last
attempt the structured error is returned to the model, and the system prompt
requires an honest spoken fallback ("I couldn't confirm that…") plus an offer
of a retry or a human. A failed handoff offers the clinic phone number.

**Interpretation:** `HANDOFF_MAX_ATTEMPTS = 3` means three attempts total
(initial + two retries). The backend's agent and staff handoff endpoints are
idempotent per `call_id` (an open or claimed ticket is reused), so a retry
cannot duplicate a ticket.

### 5.2 Concurrency

| Bound | Value | Where |
| --- | ---: | --- |
| Outbound HTTP/embedding requests per call | 4 | `MCP_OUTBOUND_CONCURRENCY`, one semaphore per MCP subprocess |
| Concurrent calls per agent worker | 10 | `MAX_CONCURRENT_CALLS_PER_WORKER`, `WorkerCallLimiter` in `agent/main.py` |
| Call admission wait before over-admission | 60 s | `CALL_SLOT_WAIT_TIMEOUT_SECONDS`; a call is never dropped, only admitted late with a warning |
| Concurrent calls across the default pool | ~20 | 2 workers × 10 calls |
| Theoretical outbound requests across the pool | up to 80 | 20 calls × 4; this is the burst ceiling, not a typical load |
| LiveKit free-tier concurrent sessions | 5 | Cloud plan limit, not an application limit |

The per-call semaphore covers both backend requests and Gemini embedding
calls. The per-worker admission limit counts actual calls, including calls
waiting for a slot; active and peak counts are logged on acquire/release. A
dispatched call waits up to 60 seconds for capacity, then proceeds anyway with
a loud warning, so a burst is slowed but never silently dropped. The ~20
figure is the number of **calls** for the default two-worker launcher, not the
number of provider requests: with 4 outbound requests per call, the burst
ceiling is 80. This reconciles the agreed wording ("10 per agent worker,
approx 20 global") to the implementation; if the intent was 10 provider
requests per worker, the per-call semaphore or the call limit must be reduced.
A third worker raises the call figure to ~30.

## 6. Caching

### 6.1 Backend response cache

`Backend/app/core/cache.py` provides a thread-safe `TTLCache` with LRU
eviction, per-namespace versions, and explicit invalidation. It stores plain
serialized payloads only, never SQLAlchemy ORM instances.

| Data | Cache key | TTL | Invalidation | `Cache-Control` |
| --- | --- | ---: | --- | --- |
| Clinic / business info | canonical request params | 300 s | TTL only (static seed data) | `private, max-age=300` |
| Services (list and detail) | canonical request params | 300 s | TTL only | `private, max-age=300` |
| Dentists (list, detail, schedule) | canonical request params | 300 s | TTL only | `private, max-age=300` |
| Availability | service + date window + optional dentist | 10 s | Any successful book / reschedule / cancel bumps the availability namespace | `private, max-age=10` |
| Analytics summary | staff query | 30 s | TTL only (staff-only aggregate) | `private, max-age=30` |
| Identity, patients, appointments, handoffs, calls, LiveKit tokens, auth | — | — | Never cached | `no-store` |

Rules:

- The availability cache exists to absorb repeated "what slots are open?"
  calls during one conversation. A booking can still race: the 10-second
  window can show a slot that was just taken, and the booking commit returns
  `409` authoritatively. The cache never authorizes a mutation.
- Every appointment mutation calls `invalidate_availability()` **after** the
  transaction commits and the row is read back, so a failed write cannot
  discard valid cache entries. The three call sites are booking, reschedule,
  and cancellation in `Backend/app/services/appointment_service.py`.
- Caching is disabled with `CACHE_ENABLED=false`. `CACHE_MAX_ENTRIES` bounds
  memory; least-recently-used entries are evicted first.
- `cache_control_for_path()` owns the header policy. It marks identity,
  patient, appointment, handoff, call, admin, LiveKit-token, and auth paths
  `no-store`, while the agent catalogue and availability reads keep their short
  public-cache TTLs. Personal data never becomes browser- or proxy-cacheable.
- The frontend only uses `cache: "default"` for clinic, services, dentists, and
  analytics GETs (`Frontend/src/lib/http.js`). Everything else uses
  `cache: "no-store"`.

### 6.2 Knowledge-base query cache

`search_knowledge` caches embeddings and retrieved chunks in Postgres, so a
repeated question avoids both the Gemini embedding call and the pgvector scan.

| Property | Value |
| --- | --- |
| Store | `kb_query_cache` in the agent schema (`db/migrations/0002_agent.sql`) |
| Key | SHA-256 of normalized query + `top_k` + `KB_INDEX_VERSION` + embedding model + dimension |
| TTL | 900 s (`KB_CACHE_TTL_SECONDS`) |
| Invalidation | `ingest_kb.py` deletes the whole table after a successful publish |
| Failure mode | A missing table, expired row, or cache error falls through to the live embedding + pgvector path; the tool still answers |
| Observability | `kb_cache_stats()` counters: hit, miss, expired, write, error |

The normalized query lowercases and collapses whitespace. `top_k`, the model,
and the dimension are part of the key so a configuration change cannot serve a
result built with different vectors. A stale row is deleted opportunistically
on read. The cache stores only KB chunks, which are non-personal clinic
content.

**Status:** implemented. The backend cache is wired into clinic, services,
dentists, public availability, the agent gateway business/services/availability
reads, and the analytics summary. `Cache-Control` is applied by middleware in
`Backend/app/main.py`; `Backend/app/api/health.py` exposes
`resilience.cache` counters. The KB cache and ingest invalidation are
implemented and covered by `services/agent/tests/test_kb_query_cache.py`.

## 7. Batching and queueing

### 7.1 What is batched

| Data | Unit | Flush trigger | Bound | Failure mode |
| --- | --- | --- | --- | --- |
| `tool_events` audit rows | one row per tool call | 20 rows or 500 ms, whichever first; flush at call end and MCP shutdown | 200 rows, drop-oldest | Fail open; rows are lost and counters are logged |
| `turns` transcript/timing rows | all turns of one call | call finalize (`record_turns`, one `executemany`) | one call's history | Fail open; the call outcome and booking are already committed |
| Bookings, identity, handoffs | — | never batched | — | The caller receives the real result or an honest failure |
| KB ingest embeddings | one request per chunk today | — | — | Ingest aborts before publish; the old KB remains |

Only append-only telemetry is batched. A tool audit row is enqueued **after**
the tool call has already completed, so batching cannot delay or change the
caller's answer. Booking, identity, and handoff results are read back and
spoken before any telemetry write is attempted.

### 7.2 Telemetry queue semantics

`services/agent/agent/metrics.py` implements `_ToolEventBatcher`:

- `enqueue` appends a row. At `TOOL_EVENT_BATCH_SIZE` it flushes immediately;
  otherwise it starts a one-shot `TOOL_EVENT_FLUSH_INTERVAL_MS` timer.
- `flush` atomically drains the queue under a per-loop lock and writes one
  `executemany`. A failed write increments `failures` and `dropped`; the next
  event is still accepted.
- If the queue is at `TOOL_EVENT_BUFFER_MAX`, the **oldest** rows are dropped
  and counted. This keeps memory bounded when Neon is slow or unavailable.
- `finish_call` flushes before finalizing the call row. The MCP server's
  lifespan flushes again at subprocess shutdown, because the MCP subprocess
  owns the buffer.
- `tool_event_batch_stats()` exposes `queued`, `flushed`, `dropped`, `batches`,
  and `failures`. A call-end log reports them when anything was queued or lost.

Ordering: rows are written in enqueue order within a batch. There is no
cross-process ordering guarantee; `tool_events` is an audit trail, not a
consistency mechanism.

What a database outage costs: tool audit rows (bounded by 200 per call) and
turn timing rows for calls that end during the outage. It never costs a
booking, a confirmation, or a handoff already acknowledged by the backend.

### 7.3 Handoffs and the "no outbox" decision

Handoff creation is a synchronous tool call with three attempts and jittered
backoff (see [5.1](#51-retries)). On success the staff queue and the caller's
queue reference are both visible. On exhaustion the agent speaks the clinic
phone number and does not claim a ticket exists. There is no outbox and no
background retry after the call; a ticket that never committed is never
invented later.

This is deliberate. An outbox would add a broker or a polling writer, two
failure modes, and a reconciliation job for a hackathon deployment. A missed
handoff is recoverable by the caller through the spoken phone number; a
fabricated ticket is not.

## 8. Load balancing and worker scaling

`services/agent/scripts/run_workers.py` is a dependency-free supervisor:

```bat
:: default 2 workers; AGENT_WORKERS overrides
.venv\Scripts\python.exe services\agent\scripts\run_workers.py
:: or
.venv\Scripts\python.exe services\agent\scripts\run_workers.py --workers 4
```

- Every child runs `python -m agent.main dev` with the same environment and
  therefore the same `LIVEKIT_AGENT_NAME`. LiveKit Cloud dispatches a job to any
  registered worker with that name.
- The supervisor forwards `SIGINT`/`SIGTERM` (and Windows `CTRL_BREAK`), waits
  for a graceful exit, then terminates, then kills.
- A crashed worker is restarted with exponential backoff from 0.5 s to 30 s,
  reset after 60 s of uptime. `--max-restarts` bounds a crash loop.
- Worker id, PID, call counters, restarts, and a 15-second heartbeat are
  logged. Call counts are parsed from worker log lines, so they are
  best-effort; `active_calls=<n>` wins when a worker emits it.
- `AGENT_WORKER_ID`, `AGENT_WORKER_INDEX`, and `AGENT_WORKER_COUNT` are set for
  log attribution. They do not change worker behavior.

This is **load balancing by LiveKit dispatch**, not a custom balancer. There is
no sticky routing, health scoring, or weighted distribution. A worker that is
alive but slow still receives jobs. Two live calls may land on the same worker;
the demonstration requirement is that the pool can distribute them, not that
every pair is guaranteed to split.

### 8.1 Reference distribution run

Two concurrent live "hours" calls were dispatched through the two-worker pool on
2026-12-05 and landed on different workers:

| Room | Worker | Supervised PID | Reply | Worker e2e |
| --- | --- | ---: | --- | ---: |
| `dist-50d0a012-a` | `worker-1` | 37752 | grounded Saturday 6 PM | 1,594 ms |
| `dist-50d0a012-b` | `worker-0` | 8532 | grounded Saturday 6 PM | 2,492 ms |

Both rooms were cleaned up and their telemetry rows removed. The supervisor and
per-worker logs, plus the JSON report, are in
[`../evidence/resilience/`](../evidence/resilience/). This is one observed
split, not a guarantee that every pair of calls will split; LiveKit dispatch is
not sticky or weighted.

### 8.2 Benchmark methodology

`services/agent/tests/resilience/load_test.py` is the asyncio load generator.
It is read-only against clinic data; the only POST is a deliberately invalid
login used to exercise the auth limiter.

```bat
:: terminal 1 — backend (one uvicorn process)
cd Backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000

:: terminal 2 — worker pool (optional; needed for agent-log counters)
.venv\Scripts\python.exe services\agent\scripts\run_workers.py

:: terminal 3 — load
.venv\Scripts\python.exe services\agent\tests\resilience\load_test.py ^
  --concurrency 20 --duration 20 --agent-log <worker-log-path>
```

The script discovers the live paths from `/openapi.json`, reads a real service
id, and exercises:

1. **Concurrency / rate limits**: `GET /api/clinic`, `GET /api/services`,
   `GET /api/agent/availability` (or the public fallback), and invalid
   `POST /api/auth/login`. It records status counts, `429`s with and without
   `Retry-After`, transport errors, and P50/P95/P99 latency.
2. **Cache**: repeated catalogue, availability, and analytics reads. The
   script snapshots `/api/health` before and after the run and reports the
   delta of `resilience.cache.{hits,misses,hit_rate}` and
   `rate_limiter.rejected`; an analytics `resilience` block, if present, takes
   precedence, and resilience-related headers are the final fallback.
3. **Queue**: with `--agent-log`, the script scans worker logs for telemetry
   batch flush/drop/queue lines and reports `flushed`, `dropped`, and
   `max_queue`. Point it at a log captured while the load runs.
4. **Load balancing**: place two simultaneous live calls and read the
   `run_workers.py` heartbeat (`calls_started` per worker). The load test does
   not create LiveKit rooms, so this remains a separate manual check.
5. **Retry**: inject a `504`/timeout and a `429` at the mock or proxy boundary.
   Pass criteria: transient failures retry with backoff; a `4xx` does not
   retry; after exhaustion the agent speaks the fallback and claims no success.

**Automated pass criteria** (exit 0, also written to JSON/Markdown reports):

- `no_5xx`: zero `5xx` responses.
- `retry_after_on_429`: every `429` carries `Retry-After`.
- `no_transport_errors`: zero connection or timeout errors.

The script warns (but does not fail) if no `429` was observed, if no staff
token was supplied for analytics, or if an endpoint was missing. Reports land
under `services/agent/tests/resilience/results/`; the directory is git-ignored,
and the reference run is recorded in
`services/agent/tests/resilience/README.md`.

Reference run (one uvicorn process, 20 clients, 20 s, rate limiting enabled,
no staff token):

| Metric | Value |
| --- | ---: |
| Requests | 5,440 |
| Throughput | 238 req/s |
| Statuses | 200 × 157, 401 × 11, 429 × 5,272 |
| `5xx` | 0 |
| `429` with `Retry-After` | 5,272 / 5,272 |
| P50 / P95 | 26 ms / 184 ms |
| Cache hits / misses (health delta) | 138 / 19 |
| Limiter rejections (health delta) | 5,272 |

A second run with `RATE_LIMIT_ENABLED=false` (10 s) produced 334 requests, zero
`5xx`, zero `429`s, and 234 cache hits / 15 misses (93.6 % hit rate). These
numbers are environment-dependent; record the command and backend settings with
each run.

Additional pass criteria that need a human or a separate run: repeated reads
raise `cache.hits`; a booking drops the availability namespace; the telemetry
queue never exceeds `TOOL_EVENT_BUFFER_MAX`; two calls complete and the worker
heartbeat shows their distribution; and a forced provider failure produces the
spoken fallback with no success claim.

The benchmark is a **local capacity and behavior check**, not a production
load test. Record the command, worker count, request counts, hit/miss and
drop counters, and latency alongside the result.

## 9. Cost

The design intent is **directionally lower provider spend**, not a fixed
percentage:

- The KB query cache removes repeated Gemini embedding calls and pgvector
  scans for the same normalized question.
- The backend cache removes repeated Neon reads; it does not reduce Sarvam
  STT/TTS/LLM usage.
- The frontier cost driver remains speech minutes. Batching telemetry reduces
  database round trips, not provider audio spend.
- Measure before/after: `calls.cost_inr`, `llm_cached_input_tokens`,
  `kb_cache_stats()`, and `response_cache.stats()`. Report cache hits and
  measured cost per resolved call; do not claim a fixed saving.

There is no cost-based admission control. Rate limits protect quotas, not the
wallet; a determined caller can still spend the full per-call budget.

## 10. Operational knobs

Backend (`Backend/app/core/config.py`, loaded from `.env`):

| Variable | Default | Purpose |
| --- | ---: | --- |
| `RATE_LIMIT_ENABLED` | `true` | Master switch for all policies |
| `RATE_LIMIT_AUTH_PER_MINUTE` | `5` | Login/register sustained rate per IP |
| `RATE_LIMIT_AUTH_BURST` | `10` | Login/register burst per IP |
| `RATE_LIMIT_AGENT_PER_MINUTE` | `60` | Agent gateway sustained rate per call id |
| `RATE_LIMIT_AGENT_BURST` | `60` | Agent gateway burst per call id |
| `RATE_LIMIT_AGENT_IP_PER_MINUTE` | `120` | Agent gateway safety ceiling per IP |
| `RATE_LIMIT_AGENT_IP_BURST` | `120` | Agent gateway ceiling burst |
| `RATE_LIMIT_STAFF_PER_MINUTE` | `120` | Staff API rate per JWT subject |
| `RATE_LIMIT_STAFF_BURST` | `120` | Staff API burst |
| `RATE_LIMIT_PUBLIC_PER_MINUTE` | `60` | Public discovery rate per IP |
| `RATE_LIMIT_PUBLIC_BURST` | `60` | Public discovery burst |
| `RATE_LIMIT_PER_MINUTE` | `120` | Legacy generic per-IP limiter; no route uses it now (deprecated) |
| `CACHE_ENABLED` | `true` | Master switch for the response cache |
| `CACHE_TTL_BUSINESS_SECONDS` | `300` | Clinic/services/dentists TTL |
| `CACHE_TTL_AVAILABILITY_SECONDS` | `10` | Availability TTL |
| `CACHE_TTL_ANALYTICS_SECONDS` | `30` | Analytics summary TTL |
| `CACHE_MAX_ENTRIES` | `2048` | LRU bound |

Agent worker (`services/agent/agent/config.py`; variables not declared there
are read from the process environment by the module that uses them —
`main.py`, `providers.py`, `tools/mcp_server.py`, or `scripts/run_workers.py`):

| Variable | Default | Purpose |
| --- | ---: | --- |
| `AGENT_WORKERS` | `2` | Worker count for `run_workers.py` (also `--workers`) |
| `MAX_CONCURRENT_CALLS_PER_WORKER` | `10` | Per-worker admission limit; excess calls wait rather than drop |
| `CALL_SLOT_WAIT_TIMEOUT_SECONDS` | `60` | Maximum wait for a call slot before over-admission |
| `MCP_OUTBOUND_CONCURRENCY` | `4` | Concurrent backend/embedding requests per call |
| `HANDOFF_RETRY_BASE_SECONDS` | `0.25` | First handoff retry delay; doubles, plus jitter |
| `PROVIDER_MAX_RETRIES` | `2` | LLM/STT/TTS retries after the first attempt |
| `PROVIDER_RETRY_BASE_SECONDS` | `0.5` | First provider retry delay; doubles, ± jitter |
| `PROVIDER_RETRY_MAX_SECONDS` | `8` | Provider retry delay cap |
| `PROVIDER_RETRY_JITTER` | `0.25` | Symmetric provider retry jitter (0–1) |
| `PROVIDER_FALLBACK_PLAYOUT_TIMEOUT_SECONDS` | `15` | Maximum time to speak the exhaustion apology |
| `KB_CACHE_TTL_SECONDS` | `900` | Postgres KB query cache TTL |
| `KB_INDEX_VERSION` | `1` | Extra KB cache key component; bump on incompatible index changes |
| `TOOL_EVENT_BATCH_SIZE` | `20` | Rows per tool_events batch |
| `TOOL_EVENT_FLUSH_INTERVAL_MS` | `500` | Maximum time a row waits |
| `TOOL_EVENT_BUFFER_MAX` | `200` | Drop-oldest bound |
| `API_TIMEOUT_SECONDS` | `8` | Backend tool-call timeout |
| `LIVEKIT_AGENT_NAME` | `dental-agent` | Must be identical across workers |

Frontend (`Frontend/src/api.js`; no env var):

| Knob | Default | Purpose |
| --- | ---: | --- |
| Per-attempt timeout | 15 s | `AbortController` per attempt |
| GET/HEAD retries | 2 | Only `429`, `5xx`, timeout, network failure |
| Backoff | 500 ms × 2, cap 8 s, ±25 % jitter | `computeBackoffDelayMs` |
| Inline `Retry-After` wait | 10 s | Longer waits are returned to the caller instead of blocking |
| GET coalescing | on | Identical in-flight GETs share one request; each caller can abort independently |
| Polling backoff | interval × 2^failures, cap 120 s, ±20 % jitter | `usePolling`; survives a sustained backend outage without a request storm |
| Polling pause | on tab hide | Stops background tabs from polling; refreshes immediately on return |

Benchmark (`services/agent/tests/resilience/load_test.py`):

| Variable | Default | Purpose |
| --- | ---: | --- |
| `LOAD_TEST_BASE_URL` | `http://127.0.0.1:8000` | Backend under test |
| `LOAD_TEST_CONCURRENCY` | `20` | Simultaneous async clients |
| `LOAD_TEST_DURATION` | `20` | Measured seconds |
| `LOAD_TEST_TOKEN` | empty | Staff JWT for the analytics endpoint |
| `LOAD_TEST_AGENT_LOG` | empty | Worker log to scan for telemetry counters |
| `LOAD_TEST_OUTPUT` | `tests/resilience/results/` | JSON/Markdown report path |
| `LOAD_TEST_TIMEOUT` | `10` | Per-request timeout in seconds |

## 11. Failure modes

| Failure | Behaviour | Data consequence |
| --- | --- | --- |
| Neon slow/unavailable during telemetry | Batcher drops oldest, logs counters; call continues | Tool events/turns for that window are lost |
| Neon unavailable during a booking | Tool returns a structured error; agent says it could not confirm | No mutation; no false success |
| Backend `5xx`/timeout on a read | Caller-driven retry; if exhausted, honest fallback | None |
| Backend `5xx`/timeout on a mutation | Same-key/same-grant retry replays; changed key is `409` | At most one committed mutation |
| Rate limit exceeded | `429` + `Retry-After`; handoff creation may retry a transient `429`, frontend GETs back off, other tools return the fallback | None |
| Cache stale (availability) | Slot shown may be gone; commit returns `409` and agent re-offers | No overbooking; no false confirmation |
| KB cache stale/missing table | Falls through to live embedding + pgvector | None |
| KB re-ingest | Publish commits, then `DELETE FROM kb_query_cache`; failure is non-fatal | Up to 15 min of stale cached answers |
| Provider throttled | LLM/STT/TTS retry with backoff; provider override or preflight check | None |
| Provider retries exhausted | One booking-free apology (TTS only), then the call ends; no success claim | None; the caller is told nothing changed |
| More than 10 calls dispatched to one worker | Calls wait up to 60 s for a slot; a late call is admitted over the limit with a warning | No call is silently dropped |
| Worker crash mid-call | Supervisor restarts with backoff; LiveKit may redispatch a new job | That call's telemetry may be partial; no booking is invented |
| Supervisor stops | Graceful signal, then terminate/kill; workers flush telemetry at shutdown | Bounded loss |
| Duplicate GETs from UI | In-flight coalescing returns one response | None |

## 12. Risks and approximations

1. **Single-process assumption.** The limiter and response cache are exact only
   with one uvicorn process. Adding a second process or host silently doubles
   the effective limits and gives each process a different cache. Scaling out
   requires a shared store or sticky routing; neither is implemented.
2. **Direct-peer IP keying.** Behind a proxy or load balancer, every request
   appears to come from the proxy, collapsing public/auth buckets. The code
   deliberately ignores `X-Forwarded-For`; a deployment behind a proxy must
   configure trusted hops first.
3. **Approximate global provider concurrency.** "10 per worker × 2 workers"
   is a deployment convention, not a cluster-wide semaphore. The per-call
   semaphore (4) and the per-worker admission limit (10) are hard within one
   process; a third worker still raises the global figure.
4. **Availability staleness.** The 10 s TTL can serve a slot that has just
   been taken. This is acceptable because the database exclusion constraint and
   the `409` path are the source of truth; the cache is never consulted for a
   commit.
5. **Cache stampede.** `get_or_set` computes outside the lock, so concurrent
   misses for the same key can each run the factory. At this scale the database
   cost is small; no single-flight lock is implemented.
6. **Drop-oldest telemetry.** Under sustained database failure, the oldest
   audit rows are lost. Counters make the loss visible; there is no durable
   buffer or replay.
7. **Retry scope.** LLM/STT/TTS retry at the provider layer and handoff
   creation retries at the MCP layer, but ordinary read tools do not retry.
   Reads and mutations rely on the caller/prompt and the idempotency contract.
   Extending `_call_with_retry` to reads is safe; extending it to mutations
   requires preserving the exact idempotency key and confirmation reference.
8. **Frontend retry is GET-only.** Mutations are not retried by the browser;
   the agent worker owns retry semantics. This avoids duplicate bookings from a
   double click.
9. **Benchmark realism.** The load test uses synthetic requests and may mock
   providers. It does not prove LiveKit Cloud dispatch behavior at scale or
   Sarvam quota behavior under real audio.
10. **KB cache key versioning.** `KB_INDEX_VERSION` is an operator convention.
    Re-ingest deletes all rows, but a manual vector/schema change without a
    re-ingest or version bump can serve stale chunks until the 15-minute TTL.

## 13. What we deliberately did not do

- **No Redis or distributed rate limiter.** One process makes an in-process
  bucket exact; adding Redis would add a dependency and a failure mode.
- **No message broker or outbox.** Handoffs are synchronous with bounded
  retries and a spoken phone fallback. There is no background reconciliation.
- **No distributed cache.** The backend cache is process-local; the only
  shared cache is the Postgres KB query cache, which is read-mostly and
  invalidated on ingest.
- **No circuit breaker library.** Retries are bounded and transient-only;
  provider overrides and preflight checks cover the quota failure mode.
- **No global provider semaphore.** Per-call (4) and per-worker (10) bounds are
  enough for two workers; a cluster-wide budget would need shared state.
- **No application-level call queue.** LiveKit owns dispatch. A worker's
  admission limit is a bounded wait for a local slot, not a caller-facing
  queue, and an over-limit call still proceeds after 60 seconds.
- **No caching of identity, patients, appointments, handoffs, calls, or room
  tokens.** These are marked `no-store` and never enter the response cache.
- **No retry of browser mutations.** The worker, not the browser, owns the
  idempotent retry path.
- **No fixed cost-saving target.** We measure cache hits and before/after cost
  and report direction, not a guaranteed percentage.

## 14. Implementation map

| Concern | Implementation | Verification |
| --- | --- | --- |
| Rate limiting | `Backend/app/core/security.py`: `RateLimiter` token bucket, `shared_limiter`, `enforce_auth_rate_limit`, `enforce_agent_rate_limits`, `enforce_staff_rate_limit`, `enforce_public_rate_limit`; route dependencies across `Backend/app/api/`; defaults in `Backend/app/core/config.py`; `Retry-After` in `Backend/app/core/exceptions.py` | `Backend/tests/test_rate_limiting.py`: burst/refill, per-call and per-IP keys, staff subject keying, disabled mode, `Retry-After`; `load_test.py` asserts every 429 has the header |
| Batching | `services/agent/agent/metrics.py`: `_ToolEventBatcher`, `flush_tool_events`, `finish_call`; `record_turns` one `executemany` at finalize | `services/agent/tests/test_call_telemetry.py`: batch-size, interval, call-end, overflow, fail-open cases |
| Load balancing | `services/agent/scripts/run_workers.py`: default 2 workers, same agent name, restart backoff, heartbeat; `agent/main.py` `WorkerCallLimiter` admission (10, 60 s wait) | `evidence/resilience/worker_distribution.*`: `worker-0` and `worker-1` handled one live call each; `load_test.py` for backend concurrency |
| Queueing | `_ToolEventBatcher` bounded deque with drop-oldest and counters; handoff `_call_with_retry` (3 attempts, jitter) then spoken phone fallback; no outbox | `test_call_telemetry.py` for queue bounds; `services/agent/tests/test_handoff_retries.py` for retry/fallback |
| Caching (backend) | `Backend/app/core/cache.py`: `TTLCache`, `response_cache`, `invalidate_availability`, `cache_control_for_path`; wired in clinic/services/dentists/availability/agent/analytics; invalidation after committed mutations | `Backend/tests/test_cache.py` (TTL, LRU, namespace invalidation, thread safety, header policy); `/api/health` `resilience.cache` counters; `evidence/resilience/benchmark.*` (139 hits / 15 misses in the limited run) |
| Caching (KB) | `services/agent/agent/tools/mcp_server.py`: `kb_query_cache` lookup/upsert, normalized key, TTL; `services/agent/scripts/ingest_kb.py` invalidates after publish; table in `db/migrations/0002_agent.sql` | `services/agent/tests/test_kb_query_cache.py`: hit, miss, expiry, error fallback, ingest invalidation |
| Provider retries | `services/agent/agent/providers.py`: `RetryingLLM`/`RetryingSTT`/`RetryingTTS`, `RetryingAPIConnectOptions`; applied in `agent/main.py`; exhaustion apology in `ProviderExhaustionFallback` | `services/agent/tests/test_provider_retries.py` (retryable 429/5xx/timeout, non-retryable 401, `max_retry=0`) and `test_worker_load_management.py` (fallback paths) |
| Provider concurrency | `services/agent/agent/tools/mcp_server.py`: per-call `asyncio.Semaphore` (`MCP_OUTBOUND_CONCURRENCY=4`) around `_call` and `_embed`; per-worker admission in `agent/main.py` | `test_provider_retries.py` / `test_worker_load_management.py`; live cloud smoke |
| Frontend backoff | `Frontend/src/api.js`, `Frontend/src/lib/http.js`, `Frontend/src/hooks/usePolling.js`: timeout, GET retry, `Retry-After`, jittered backoff, in-flight coalescing, cache modes, visibility-aware polling | `Frontend/src/lib/http.test.js` (`node --test`) for parsing/backoff; polling behavior needs a manual check |

## 15. Implementation status and verification

All five concerns are implemented in this branch and covered by tests or
recorded runs:

- Shared token bucket with auth, agent, staff, and public policies; `429` with
  `Retry-After`, CORS exposure, and staff limits on authenticated
  patient/appointment reads.
- TTL response cache with namespace invalidation; five-minute catalogue,
  ten-second availability with post-commit invalidation, thirty-second analytics.
- Postgres KB query cache with a fifteen-minute TTL, ingest invalidation, and a
  per-call outbound semaphore (4).
- `tool_events` batching (20 rows / 500 ms), bounded drop-oldest queue, call-end
  and MCP-shutdown flush; turns batched at finalize.
- Handoff idempotency per `call_id` plus three attempts with backoff; spoken
  phone fallback after exhaustion.
- LLM/STT/TTS retry wrappers; one booking-free apology on exhaustion.
- Two-worker supervisor and a two-call distribution proof.
- Frontend GET dedupe, retry/backoff, `Retry-After`, and visibility-aware polling.

Recorded verification (2026-12-05):

| Check | Result |
| --- | --- |
| Full backend suite | `200 passed` |
| Agent suite | 267 passed, 2 skipped |
| Frontend helpers | 11/11 `node --test`; production build passes |
| Backend benchmark (20 clients, 20 s) | 6,124 requests; 0 5xx; 5,966/5,966 429s with `Retry-After`; 139/15 cache hits/misses in the limited run |
| Worker distribution | `worker-0` and `worker-1` handled one live call each; grounded 6 PM replies; 1,594 / 2,492 ms |
| Evidence | [`../evidence/resilience/`](../evidence/resilience/) |
| Live agent | LiveKit Cloud `dental-agent` (ap-south, free tier) answered a live smoke call with grounded Saturday 6 PM | [Deployment](DEPLOYMENT.md) |
| Live browser E2E | Vercel login → `/call` → faked microphone → cloud agent answer in the UI | [`../evidence/browser-live/`](../evidence/browser-live/) |
| Live deployment scenarios | Hours, out-of-KB refusal, Hinglish, booking, admin visibility, reschedule, and cancel against the deployed frontend, cloud worker, gateway, and Neon; all passed | [`../evidence/browser-live-scenarios/final/`](../evidence/browser-live-scenarios/final/) |

Deliberate gaps and approximations:

- Read tools (`business`, `services`, `availability`, appointments) do not
  retry; only handoff creation and provider streams do. Reads are safe to retry,
  but the wiring is deferred.
- KB ingest still issues one `embedContent` request per chunk; the database
  upsert is batched. Ingest is offline and not on the caller path.
- Provider streams are bounded by ten concurrent calls per worker and four
  outbound MCP requests per call, not by a cluster-wide ten-provider semaphore.
  The burst ceiling is eighty outbound requests across the default pool; this
  ADR discloses that instead of claiming a global cap.
- `/api/health` exposes resilience counters; `/api/analytics/summary` does not.
- `/api/health` shares the public 60/min/IP bucket; a very fast external uptime
  probe would be limited.
- Root `.env.example` lists the worker/provider knobs; `Backend/.env.example`
  lists the backend knobs.

## 16. Related documents

- [Architecture and safety invariants](ARCHITECTURE.md)
- [Agent contract](CONTRACT.md)
- [Challenge verification](CHALLENGE_VERIFICATION.md)
- [Backend operations](../Backend/README.md)
- [Agent worker operations](../services/agent/README.md)
