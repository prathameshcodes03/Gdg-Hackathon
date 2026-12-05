# Public Deployment Runbook — Dentora Dental Clinic Voice Agent

**Status: pre-launch draft; a live demo deployment exists.** This is an operator
runbook, not a certification. It separates controls that are **implemented in
this repository** from work that is **still required** before a public launch. A public deployment handles real patient data; do not expose this
system to the internet until every **P0 blocker** in
[§11](#11-go-live-checklist) is closed.

**Current deployment (2026-12-05):** React and FastAPI run on Vercel; the
LiveKit Cloud agent `dental-agent` runs in `ap-south` on the free tier. Render
rejects new services with `402 payment_removed`, so the checked-in Blueprint is
ready but unused. See [`docs/DEPLOYMENT.md`](DEPLOYMENT.md).

Legal and data-protection obligations are in [`docs/COMPLIANCE.md`](COMPLIANCE.md).
Neither document is legal advice.

---

## 0. What "public" means here

A public deployment means:

- real callers dial or join from the internet, not synthetic demo users;
- real patient records (name, phone, date of birth, email, appointment history)
  are stored in Neon;
- call transcripts and tool audit rows are persisted;
- third-party processors (LiveKit, Sarvam, Google, Neon, Brevo, ImageKit) receive
  data.

The repository is a hackathon build. Several controls are good enough for a
closed demo but **not** for a clinic's production traffic. The gap list in
[`docs/COMPLIANCE.md`](COMPLIANCE.md#12-open-items-and-priorities) is the source
of truth for what remains.

**Status legend used below**

| Status | Meaning |
| --- | --- |
| **Implemented** | Present and exercised in this worktree. |
| **Required** | Not built in this repository. An operator or a follow-up change must add it. |

---

## 1. Target production topology

```
                         ┌──────────────────────────────┐
  Caller browser ──TLS──▶│  LiveKit Cloud room          │
  (React / Vercel)       │  WebRTC audio + dispatch     │
                         └──────────────┬───────────────┘
                                        │ agent job
                                        ▼
                         ┌──────────────────────────────┐
                         │  Agent worker (container)    │
                         │  livekit-agents 1.9.1        │
                         │  Sarvam STT / LLM / TTS      │
                         │  DentalAgent state machine   │
                         │  └─ MCP stdio subprocess     │
                         └──────────────┬───────────────┘
                                        │ HTTPS + X-Agent-Api-Key
                                        ▼
                         ┌──────────────────────────────┐
                         │  FastAPI backend             │
                         │  /api/* public, /api/agent   │
                         │  internal tool gateway       │
                         └──────────────┬───────────────┘
                                        │ TLS (sslmode=require)
                                        ▼
                         ┌──────────────────────────────┐
                         │  Neon Postgres + pgvector    │
                         │  business + agent schemas    │
                         └──────────────────────────────┘
```

External processors: **LiveKit Cloud** (media), **Sarvam** (STT/LLM/TTS),
**Google** (Gemini embeddings; optional Gemini LLM), **Neon** (database),
**Brevo** (registration email OTP), **ImageKit** (profile images), optional
**Groq** (LLM override). See the vendor register in
[`docs/COMPLIANCE.md`](COMPLIANCE.md#7-vendor--subprocessor-register).

### Components and trust boundaries

| Component | Where it runs | What it may see | Notes |
| --- | --- | --- | --- |
| Browser client (`Frontend/`) | Static host / Vercel | Caller audio, own transcript, own appointments | Never holds `LIVEKIT_API_SECRET`; asks the backend for a 15-minute room token (`Backend/app/api/livekit.py`). |
| LiveKit Cloud | Vendor | Room audio metadata and media | Processor for call media. Configure retention in the LiveKit project. |
| Agent worker (`services/agent/`) | Long-running container | Full caller audio and transcript, patient identity token, confirmation reference | Must not be reachable from the internet except via LiveKit's job dispatch. |
| MCP subprocess | Same container as the worker | Tool arguments and results, `CONFIRMATION_SECRET`, `AGENT_GATEWAY_API_KEY` | Spawned per call with `mcp.MCPToolset` (`services/agent/agent/agent.py`). |
| FastAPI backend (`Backend/`) | Non-sleeping container / VM | All business records, agent tool calls | The only component that writes business tables. |
| Neon Postgres | Vendor | Business tables + agent telemetry + KB vectors | TLS required. Pooled URL for the app, direct URL for migrations. |

The agent never imports backend code; the only boundary is the HTTP contract in
`docs/CONTRACT.md`, wrapped by the MCP server.

---

## 2. Request and data flow

1. The caller authenticates to the web app (JWT) and requests a room token from
   `POST /api/livekit/token`.
2. The backend mints a short-lived LiveKit token that requests explicit dispatch
   of the worker registered as `LIVEKIT_AGENT_NAME` (`dental-agent`).
3. LiveKit dispatches an agent job. `services/agent/agent/main.py` connects,
   starts a telemetry row in `calls`, and creates the `DentalAgent`.
4. `DentalAgent.on_enter` speaks the fixed AI-and-recording disclosure from
   `services/agent/agent/prompts.py` (`DISCLOSURE`). The LLM cannot skip it.
5. Speech goes to Sarvam STT; the conversation LLM is Sarvam by default
   (`LLM_PROVIDER=sarvam`), with Google or Groq as explicit overrides.
6. Business tools run in the MCP subprocess and call the backend at
   `API_BASE_URL` + `API_PREFIX` (`/api/agent` by default).
7. Identity verification (`POST /api/agent/identity/verify`) matches normalized
   name + phone + exact DOB and returns a 15-minute HMAC token
   (`Backend/app/api/agent.py`).
8. A destructive action is armed by `prepare_action` (code-owned), confirmed by
   the caller, and only then does `get_confirmation_ref` mint a signed,
   single-use reference bound to patient + action + exact target
   (`services/agent/agent/confirmation.py`).
9. The MCP server verifies the reference, then the backend gateway verifies it
   again and binds it to the identity token before calling the appointment
   service (`Backend/app/api/agent.py`).
10. On hangup, the worker persists turns, timings, and provider-reported usage to
    `calls` / `turns` (`services/agent/agent/metrics.py`). Telemetry is
    best-effort and fails open.

Health endpoints:

| Endpoint | Purpose | Auth |
| --- | --- | --- |
| `GET /api/health` | Backend + database readiness (`Backend/app/api/health.py`) | Public |
| `GET /api/agent/health` | Gateway liveness only | Intended to be internal |
| `GET /api/livekit/status` | Whether voice is configured | Public, no secrets |
| Agent worker `GET /` on port `8081` (production mode) | LiveKit agent server health | Local to the container |

---

## 3. Configuration and secrets

### 3.1 How dotenv is loaded

- **Backend** (`Backend/app/core/config.py`): `env_file=(".env", "../.env")`.
  Run it from `Backend/`, so `.env` is `Backend/.env` and `../.env` is the repo
  root. **Later files win**, so the root `.env` overrides `Backend/.env` for
  duplicate keys. OS environment variables override both.
- **Agent** (`services/agent/agent/config.py`): reads
  `services/agent/.env` then the repo-root `.env`, resolved from the file
  location (working directory does not matter). The root file wins. The agent
  also falls back to `Backend/.env` for `DATABASE_URL` /
  `DIRECT_DATABASE_URL` only when it has no database URL of its own.
- **MCP subprocess** (`services/agent/agent/agent.py`): receives an explicit
  environment built from the worker settings plus process env, including
  `CONFIRMATION_SECRET` and `AGENT_GATEWAY_API_KEY`.

Operationally: keep **one** root `.env` (or inject OS environment variables from
the platform's secret store) so the backend, worker, and MCP subprocess agree on
shared secrets.

### 3.2 Required variables for a public deployment

Names are the real ones read by the code. See the root `.env.example` and
`Backend/.env.example` for the full annotated list.

| Area | Variables | Notes |
| --- | --- | --- |
| Runtime | `ENVIRONMENT=production` | Enables fail-closed validators. |
| LiveKit | `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, `LIVEKIT_AGENT_NAME` | Empty values disable voice; token endpoints return 503. |
| Voice | `SARVAM_API_KEY`, `SARVAM_STT_*`, `SARVAM_TTS_*` | Required for live audio. |
| LLM | `LLM_PROVIDER`, `SARVAM_LLM_*`; optional `GOOGLE_API_KEY`, `GROQ_*` | Default is Sarvam. |
| Embeddings | `GOOGLE_API_KEY`, `EMBEDDING_MODEL`, `EMBEDDING_DIM`, `KB_MATCH_THRESHOLD` | Still required for `search_knowledge` even when the LLM is Sarvam/Groq. |
| Database | `DATABASE_URL`, `DIRECT_DATABASE_URL` | Pooled URL for runtime, direct URL for Alembic/agent schema. |
| Gateway | `API_BASE_URL`, `API_PREFIX`, `API_TIMEOUT_SECONDS` | Worker → backend. In production `API_BASE_URL` must be the private/internal backend URL, not a public hostname. |
| Secrets | `JWT_SECRET_KEY`, `CONFIRMATION_SECRET`, `AGENT_GATEWAY_API_KEY` | See rotation below. |
| Identity | `AGENT_IDENTITY_TTL_SECONDS` | Default 900 (15 minutes). |
| Backend auth/CORS | `CORS_ORIGINS`, `RATE_LIMIT_ENABLED`, `RATE_LIMIT_PER_MINUTE` | CORS must list exact origins; `*` is rejected. |
| Database pool | `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT`, `DB_POOL_RECYCLE` | Defaults are Neon-friendly. |
| Email / images | `BREVO_API_KEY`, `BREVO_SENDER_EMAIL`, `IMAGEKIT_*` | Optional features; leave empty to disable. |
| Retention | `CALL_RETENTION_DAYS` | Read by the purge script, **not** enforced automatically. |
| Ops | `LOG_LEVEL`, `RECORDINGS_DIR` | `RECORDINGS_DIR` is only used by local probes; no call recording is implemented. |
| Dev only | `FAULT_MODE` | Must be `off` (or omitted) in production. |

### 3.3 Production fail-closed behaviour

**Implemented** (`Backend/app/core/config.py`):

- `ENVIRONMENT=production|prod` rejects a weak/placeholder `JWT_SECRET_KEY`
  (must be at least 32 characters and not a known placeholder).
- The same guard rejects a weak/placeholder `CONFIRMATION_SECRET`. This matters:
  the confirmation HMAC is the only gate between a spoken "yes" and a mutation.
- `CORS_ORIGINS` containing `*` raises at startup
  (`Settings.cors_origin_list`).
- `DATABASE_URL` must be PostgreSQL; SQLite is rejected
  (`Backend/app/core/database.py`).
- Empty LiveKit credentials make the token endpoints fail closed with 503
  (`Backend/app/services/livekit_service.py`).

**Wired in this branch:**

- The agent worker's production-secret validator
  (`services/agent/agent/config.py`) fails closed on a placeholder/short
  `CONFIRMATION_SECRET` or an empty `LIVEKIT_API_SECRET` when
  `ENVIRONMENT=production`.
- The backend `agent_gateway_api_key` setting and the `/api/agent` router
  dependency (`Backend/app/core/agent_gateway_auth.py`,
  `Backend/app/api/agent.py`).
- The MCP subprocess sends `X-Agent-Api-Key` on every backend call
  (`services/agent/agent/tools/mcp_server.py`).

A production deployment must inject the same `AGENT_GATEWAY_API_KEY` into the
backend and agent worker environments, and keep `/api/agent` off the public
internet (see §4.3). The checked-in `render.yaml` adds it to both services as a
`sync: false` secret; fill in the same value in the Render dashboard and restart
both services together.

### 3.4 Secrets management

**Required:**

- Store secrets in the platform's secret manager (for example AWS Secrets
  Manager, GCP Secret Manager, Doppler, 1Password, or the host's encrypted
  environment). Do not bake them into a container image and do not commit
  `.env` (it is in `.gitignore`).
- Inject the same `CONFIRMATION_SECRET` into the backend, the agent worker, and
  (transitively, through the worker's `_mcp_env`) the MCP subprocess.
- Inject the same `AGENT_GATEWAY_API_KEY` into the backend and the agent worker.
- Give the backend and the worker distinct database roles if Neon supports it;
  the worker needs DML on `calls`/`turns`/`tool_events`/`kb_chunks`, the backend
  needs the business schema.
- Never print secrets. The existing code does not log the key (see
  `Backend/tests_security/test_agent_gateway_auth.py::test_error_messages_do_not_leak_the_key`).

### 3.5 Rotation

| Secret | Rotation effect | Procedure |
| --- | --- | --- |
| `JWT_SECRET_KEY` | Invalidates all user sessions. It also derives the agent identity-token key (`_identity_secret` in `Backend/app/api/agent.py`), so in-flight 15-minute identity tokens stop verifying. | Rotate during a maintenance window; expect active calls to need re-verification. Restart the backend. |
| `CONFIRMATION_SECRET` | Every in-flight confirmation reference fails; the MCP server and backend must match. | Rotate backend and worker together; drain active calls first. |
| `AGENT_GATEWAY_API_KEY` | Requests without the new key get 401. | Deploy the new value to backend and worker in the same window; restart both. A future improvement is to accept old and new keys during rotation. |
| `LIVEKIT_API_SECRET` | New room tokens fail until the backend is restarted with the new value. | Rotate in LiveKit Cloud, update the secret store, restart the backend. Existing rooms are unaffected. |
| `SARVAM_API_KEY`, `GOOGLE_API_KEY`, `GROQ_API_KEY`, `BREVO_API_KEY`, `IMAGEKIT_*` | Provider calls fail with auth errors. | Rotate in the provider console, update the secret store, restart the affected process. |
| `DATABASE_URL` password | Backend and worker lose the database. | Rotate in Neon, update the secret store, restart the backend and worker. |

Record the rotation date and owner in the clinic's operations log.

---

## 4. Network and transport security

### 4.1 TLS everywhere

- **Browser → LiveKit**: `LIVEKIT_URL` must be `wss://` in production.
- **Browser → backend**: serve the API over HTTPS only; redirect HTTP.
- **Worker/MCP → backend**: use HTTPS if the backend is on another host. Keep
  `API_BASE_URL` on a private network or loopback when co-located.
- **Backend/worker → Neon**: keep `?sslmode=require` in `DATABASE_URL` and
  `DIRECT_DATABASE_URL`.
- **Provider calls**: Sarvam, Google, Groq, Brevo, and ImageKit endpoints are
  HTTPS; do not disable certificate verification.

### 4.2 CORS

Set `CORS_ORIGINS` to the exact browser origins (for example
`https://app.dentora.example`). A wildcard is rejected at startup. Credentials
are enabled, so a wildcard would expose auth headers to arbitrary origins.

### 4.3 The `/api/agent` gateway is not a public API

`/api/agent` accepts signed identity/confirmation payloads, but those are
per-request artefacts, not a transport credential. Anyone who can reach
`POST /api/agent/identity/verify` can attempt identity guesses. Protect it with
**both**:

1. **Network isolation** (preferred): put the backend on a private network and
   allow only the agent worker to reach `/api/agent`; expose only the public
   `/api/*` routes through the reverse proxy.
2. **Shared key**: the `require_agent_gateway_key` dependency compares
   `X-Agent-Api-Key` with `AGENT_GATEWAY_API_KEY` using `hmac.compare_digest`.
   When the key is configured, a missing or wrong header is 401. When the key is
   empty in production, the dependency fails closed with 503
   (`Backend/app/core/agent_gateway_auth.py`). **Status: implemented and applied
   to the `/api/agent` router; set the key on both backend and worker and keep
   the route off the public internet.**

Also restrict `/api/agent/*` by source IP at the proxy or firewall, and do not
publish the OpenAPI docs for it.

### 4.4 Rate limiting

`Backend/app/core/security.py` implements a per-IP, in-memory sliding-window
limiter (`RATE_LIMIT_ENABLED`, `RATE_LIMIT_PER_MINUTE`). It is used by the auth,
patient, appointment, handoff, admin, and LiveKit-token routes
(`Backend/app/api/*.py`). **Limitations:** it is per process, not distributed,
and does not survive restarts. The `/api/agent` gateway has no route-level rate
limiting today, so the proxy must enforce it. For a public deployment, add a
shared limiter (API gateway, reverse proxy, or Redis-backed limiter) and a
stricter limit on `/api/agent/identity/verify`.

### 4.5 Public vs internal surface

| Route group | Exposure |
| --- | --- |
| `/api/health`, `/api/clinic`, `/api/services`, `/api/dentists`, `/api/availability` | Public (read-only) is acceptable. |
| `/api/auth/*`, `/api/livekit/*`, `/api/handoffs/*`, `/api/profile` | Public with JWT authentication and rate limits. |
| `/api/patients`, `/api/appointments` | Patient-scoped. Creation (`POST /api/patients`) is anonymous by design and rate-limited; reads/updates require either a JWT or the per-patient `X-Patient-Token`, which is stored only as a SHA-256 hash (`Backend/app/core/security.py`). |
| `/api/admin/*` | ADMIN only. |
| `/api/calls/*`, `/api/analytics/*` | Staff only (`DOCTOR`/`ADMIN` via `require_role`). Never public. |
| `/api/agent/*` | Internal only (private network + gateway key). Do not publish its OpenAPI schema. |

---

## 5. Database (Neon Postgres)

### 5.1 URLs and TLS

- `DATABASE_URL`: the **pooled** Neon URL used by the backend and the agent
  metrics writer. Include `sslmode=require`.
- `DIRECT_DATABASE_URL`: the **direct** (non-pooled) URL used by Alembic and
  `services/agent/scripts/apply_agent_schema.py`. If empty, the code falls back
  to `DATABASE_URL`, which can fail on pooled connections during DDL.
- The backend normalizes `postgres://` / `postgresql://` to
  `postgresql+psycopg://` and sets `prepare_threshold=None` for pooled
  compatibility (`Backend/app/core/database.py`).

### 5.2 Schema application order

```bash
# 1. Business schema (Alembic, from Backend/)
cd Backend
python -m alembic upgrade head

# 2. Agent-owned schema (pgvector, calls/turns/tool_events/kb_chunks/prices)
cd ..
python services/agent/scripts/apply_agent_schema.py

# 3. Knowledge base (dry-run first; needs DATABASE_URL + GOOGLE_API_KEY)
cd services/agent
python scripts/ingest_kb.py --dry-run
python scripts/ingest_kb.py
```

**Do not run `Backend/seed.py` in production.** It creates demo clinic,
dentist, and service rows. Seed only a staging database.

The Alembic chain is additive through `0008_profile_imagekit`;
`0006_confirmation_grants` explicitly refuses to drop grants on downgrade.
Treat migrations as forward-only in production and test each one against a Neon
branch first.

### 5.3 Pooling and timeouts

Defaults in `Backend/app/core/config.py` are sized for Neon:

- `DB_POOL_SIZE=5`, `DB_MAX_OVERFLOW=10`, `DB_POOL_TIMEOUT=30`,
  `DB_POOL_RECYCLE=300`.
- `pool_pre_ping=True` and `pool_use_lifo=True` are set in
  `Backend/app/core/database.py`.

For more than a few backend replicas, lower `DB_POOL_SIZE` per replica or use
Neon's pooled endpoint so the total connection count stays inside the plan.

### 5.4 Backups, restore, and least privilege

**Required:**

- Enable Neon point-in-time restore / backup retention appropriate to the
  clinic's policy and the DPDP retention schedule.
- Perform and record a **restore drill** before go-live (restore a Neon branch
  and verify patients, appointments, and `kb_chunks`).
- Use separate database roles for the backend, the worker, and migrations.
  The worker only needs DML on agent tables; the backend needs the business
  schema.
- Confirm that deleting a call in `calls` cascades to `turns` and `tool_events`
  (`ON DELETE CASCADE` in `db/migrations/0002_agent.sql`).
- Backups inherit the retention problem: a deleted patient or call may still
  exist in a backup until the backup window expires. Document that in the
  retention policy.

---

## 6. Agent worker deployment

### 6.1 Container

The repository ships a Render Blueprint (`render.yaml`) and a worker Dockerfile
at `services/agent/Dockerfile`. The current deployment runs the worker on
LiveKit Cloud (`dental-agent`, `ap-south`, free tier); the Blueprint remains
ready for Render once billing is restored. The blueprint runs the worker with
`python -m agent.main start` and injects every secret as a `sync: false` value
that must be filled in the hosting dashboard. The
worker needs a long-running container that:

- installs `Backend/requirements.txt` and `pip install -e "services/agent"`;
- provides the root `.env` values through environment variables (not a baked
  file);
- runs the worker in **production mode**:
  ```bash
  cd /app/services/agent
  python -m agent.main start
  ```
  `start` is LiveKit's production mode: info-level logs, graceful drain on
  `SIGTERM`/`SIGINT`, pre-warmed idle processes, and a health endpoint at
  `GET /` on port `8081` (LiveKit's agent server default in production mode).
- uses a non-root user and a read-only root filesystem where possible;
- writes no call recordings (no recording is implemented; see
  [`docs/COMPLIANCE.md`](COMPLIANCE.md#6-recording-and-consent)).

Local development remains:

```bash
cd services/agent
python -m agent.main dev
```

### 6.2 Registration and dispatch

- The worker registers under `@server.rtc_session(agent_name=settings.livekit_agent_name)`
  (`services/agent/agent/main.py`). `LIVEKIT_AGENT_NAME` defaults to
  `dental-agent` and must match the name the frontend token requests.
- `LIVEKIT_DEPLOYMENT` optionally targets a LiveKit Cloud deployment; leave it
  empty for a single-deployment project.
- Use explicit dispatch only. Do not enable automatic dispatch to the same
  worker unless you have reviewed the consequences.

### 6.3 Scaling and health

- LiveKit dispatches one job per room. Scale by running more worker replicas
  (or LiveKit Cloud deployment capacity), not by increasing a single process's
  concurrency beyond its CPU budget.
- The LiveKit free tier is limited (historically 1 deployment, low concurrency);
  check the current plan before promising capacity.
- Health: use the agent server's `GET /` on `:8081` (200 healthy, 503 not
  connected). Add a container liveness/readiness probe against it.
- Backend health: `GET /api/health` returns `degraded` when the database is
  unreachable. Alert on it.
- Graceful shutdown: send `SIGTERM`, allow the default drain window (one hour)
  or set a shorter `drain_timeout` if the platform requires it. Live calls
  survive a rolling deploy; do not `SIGKILL`.

### 6.4 Preflight before each deploy

```bash
python services/agent/scripts/preflight.py          # offline, deterministic
python services/agent/scripts/preflight.py --live   # bounded read-only provider probes
```

`--live` validates Sarvam, Google embeddings, the configured TTS plugin, and
LiveKit without creating rooms or dispatches. It is the check that catches an
expired key or a TTS model that is not enabled on the account.

### 6.5 Telemetry backpressure

`services/agent/agent/metrics.py` fails open: a metrics write failure logs and
the call continues. That is correct for call availability, but it means a
database outage silently stops telemetry. Alert on a drop in `calls` rows and on
"metrics disabled" warnings.

---

## 7. Retention and deletion

### 7.1 What exists

`services/agent/scripts/purge_retention.py` deletes agent-owned telemetry older
than a window:

- `calls` rows whose `ended_at` is older than `CALL_RETENTION_DAYS` (default 7);
  Postgres cascades `turns` and `tool_events`;
- optionally `handoff_tickets` (`--include-handoffs`) and
  `confirmation_grants` (`--include-grants`).

Safety properties: **dry-run by default**, refuses `--days < 1`, reports missing
tables and skips them, deletes in bounded batches, and never prints the DSN or
row contents. **Status: script implemented; nothing schedules it. Required: run
it on a timer.**

### 7.2 Run it (dry-run first)

```bash
cd services/agent

# 1. Dry-run with the configured window.
python scripts/purge_retention.py

# 2. Inspect the counts, then apply.
python scripts/purge_retention.py --apply

# 3. Only if the clinic's policy allows it, sweep handoffs and grants too.
python scripts/purge_retention.py --apply --include-handoffs --include-grants
```

Use `--database-url` or `DATABASE_URL` to point at the right database. The
script normalizes the backend's `postgresql+psycopg://` scheme.

### 7.3 Schedule it

**Required.** Example with cron (run as an unprivileged service user, keep a
log, prevent overlap):

```cron
# /etc/cron.d/dentora-purge
# Daily at 02:30 IST. Dry-run weekly; apply daily.
30 2 * * * dentora  cd /srv/dentora/services/agent && \
  flock -n /run/dentora-purge.lock \
  /srv/dentora/.venv/bin/python scripts/purge_retention.py --apply \
  >> /var/log/dentora/purge.log 2>&1
```

Or a systemd timer:

```ini
# /etc/systemd/system/dentora-purge.service
[Service]
Type=oneshot
User=dentora
WorkingDirectory=/srv/dentora/services/agent
EnvironmentFile=/srv/dentora/.env
ExecStart=/srv/dentora/.venv/bin/python scripts/purge_retention.py --apply
```

```ini
# /etc/systemd/system/dentora-purge.timer
[Timer]
OnCalendar=*-*-* 02:30:00
Persistent=true

[Install]
WantedBy=timers.target
```

Verify the first run by checking that old call counts drop in the staff console
(`GET /api/calls`, staff only).

### 7.4 Retention gaps

- `confirmation_grants.response_body` and `idempotency_records.response_body`
  store serialized response payloads and may contain PHI. The purge script can
  delete old grants only with `--include-grants`; backend idempotency records
  have **no purge path** (**Required**).
- `handoff_tickets.summary` contains free-text notes. Set an explicit retention
  window with the clinic before enabling `--include-handoffs`.
- Business records (`patients`, `appointments`, `users`) have no automated
  deletion. A patient erasure request needs a documented manual procedure
  (**Required**).
- Neon backups can retain deleted data for the backup window. Reflect that in
  the published retention schedule.

---

## 8. Observability and redaction

### 8.1 Current logging

- The worker does **not** log raw transcripts. `services/agent/agent/main.py`
  logs only the code-owned gate outcome (`gate=%s`).
- The backend uses a safe error envelope and does not leak stack traces or
  database details (`Backend/app/core/exceptions.py`).
- `Backend/app/api/agent.py` never distinguishes "not found" from "not yours"
  for cross-patient reads (404).

### 8.2 Tool audit rows

`services/agent/agent/metrics.py` writes tool arguments and results to
`tool_events` as JSON. `services/agent/agent/redaction.py` redacts secrets,
names, DOB, email, address, insurance identifiers, and masks phone numbers and
card/PAN/Aadhaar-like free text; `record_tool_event` and `record_turns` apply it
before persistence. **Status: implemented and wired.** Still:

- treat `tool_events` as a PHI store: restrict direct database access, exclude
  it from broad support exports, and include it in the retention sweep;
- do not enable third-party APM or log shipping that captures request/response
  bodies without a data-processing agreement and redaction.

### 8.3 What to alert on

| Signal | Why |
| --- | --- |
| `GET /api/health` not `ok` | Database or backend failure. |
| Agent worker `:8081/` not 200 | Worker disconnected or inference process failed. |
| 5xx rate on `/api/agent/*` | Tool boundary failure; calls will hand off. |
| 401/403 spike on `/api/agent/*` after a deploy | Secret rotation mismatch or gateway-key misconfiguration. |
| No new `calls` rows for an hour during clinic hours | Telemetry or worker outage. |
| Purge job exit code non-zero | Retention is not being enforced. |
| `confirmation_grant` conflicts / 409 spike | Retry or replay pressure; investigate before assuming a bug. |

### 8.4 Redaction is not anonymisation

Redaction reduces exposure in telemetry; it does not make the database
non-PHI. Access control, retention, and vendor agreements still apply.

---

## 9. Backup, disaster recovery, and rollback

### 9.1 Backups

- Neon: enable PITR/backups, record the retention window, and run a restore
  drill before go-live.
- Keep infrastructure-as-code and the container image tags in version control.
- Back up the KB source (`services/agent/kb/`) and the ingest manifest; the
  vectors can be regenerated with `scripts/ingest_kb.py`.

### 9.2 Rollback

| Component | Rollback |
| --- | --- |
| Backend | Redeploy the previous image tag. Keep `JWT_SECRET_KEY` and `CONFIRMATION_SECRET` unchanged, or active sessions and in-flight confirmations break. |
| Agent worker | Redeploy the previous image tag; LiveKit drains jobs gracefully. |
| LiveKit deployment | Roll back to the previous deployment in LiveKit Cloud, or point `LIVEKIT_DEPLOYMENT` at the prior deployment. |
| Database | Migrations are forward-only. Prefer a compensating migration. Restore from PITR only with a written incident decision, because it also rolls back legitimate writes. |
| Knowledge base | Re-run `scripts/ingest_kb.py` from the previous KB content. |

### 9.3 Kill switches

- **Disable voice**: clear `LIVEKIT_API_KEY`/`LIVEKIT_API_SECRET` on the backend.
  Token endpoints then return 503 (`livekit_configured` is false) while the rest
  of the API stays up.
- **Stop the worker**: scale the agent deployment to zero. New calls get no
  dispatch; existing calls end.
- **Stop agent mutations only**: keep the worker running but point
  `API_BASE_URL` at a maintenance backend that rejects mutations, or rotate
  `CONFIRMATION_SECRET` on the backend so no new confirmation verifies. The
  second option fails closed but is blunt; prefer the first.
- **Disable a provider**: switch `LLM_PROVIDER` to another configured provider;
  rerun `preflight.py --live`.

---

## 10. Incident response

**Required** for a public deployment. At minimum:

1. **Detect** — use the alerts in §8.3 and the clinic's report channel.
2. **Contain** — disable voice (§9.3), rotate exposed secrets, and restrict
   database access. Preserve logs and database snapshots before cleanup.
3. **Assess** — identify which data categories and how many data principals
   were affected (use `calls`, `turns`, `tool_events`, and access logs).
4. **Notify** — follow the clinic's legal obligations under the DPDP Act and
   its rules, and any contractual notice periods. Have counsel confirm the
   recipients and timelines; do not improvise them. See
   [`docs/COMPLIANCE.md`](COMPLIANCE.md#11-security-incident-and-breach).
5. **Recover** — restore service, verify with `preflight.py --live` and a
   supervised test call, and monitor.
6. **Review** — write a post-incident report with root cause, blast radius,
   corrective actions, and owners. Update this runbook and the controls matrix.

Keep an incident log template, an on-call rota, and a clinic contact who can
authorise taking the voice line down.

---

## 11. Go-live checklist

### P0 — blockers

| # | Item | Status |
| --- | --- | --- |
| 1 | `ENVIRONMENT=production` with strong `JWT_SECRET_KEY` and `CONFIRMATION_SECRET` (≥ 32 random chars) | Required (validators implemented; values must be set) |
| 2 | `AGENT_GATEWAY_API_KEY` set on backend and worker; `/api/agent` not publicly reachable | Required (implemented; set the key on both sides and keep the route private) |
| 3 | MCP sends `X-Agent-Api-Key` and backend enforces it | Implemented (verify with a live request) |
| 4 | Tool-event redaction hook active, or `tool_events` treated as a restricted PHI store | Implemented (verify with a canary request) |
| 5 | Retention purge scheduled and verified (dry-run, then apply) | Script implemented; scheduling Required |
| 6 | Vendor DPAs/BAAs and residency review completed (LiveKit, Sarvam, Google, Neon, Brevo, ImageKit) | Required |
| 7 | Consent/notice wording approved; recording decision made and implemented or removed | Required (see COMPLIANCE §6) |
| 8 | Grievance contact and DSAR procedure published | Required |
| 9 | Breach playbook and clinic contact | Required |
| 10 | Backups + restore drill | Required |
| 11 | TLS verified end to end; CORS exact origins; `FAULT_MODE=off` | Mostly implemented; verify config |
| 12 | Container image, health probes, graceful shutdown, log aggregation with no raw transcript | Required |
| 13 | Minors / verifiable parental consent policy | Required |
| 14 | English-only disclosure accepted, or add Kannada/Hindi/Tulu wording | Required decision |

### P1 — before real traffic

| # | Item | Status |
| --- | --- | --- |
| 15 | Distributed rate limiting in front of `/api/agent/identity/verify` and auth | Required |
| 16 | Least-privilege Neon roles for backend vs worker | Required |
| 17 | Alerting on the signals in §8.3 | Required |
| 18 | Staff access review; transcript endpoints restricted to `DOCTOR`/`ADMIN` | Implemented; review accounts |
| 19 | Access audit for denied mutations and staff transcript reads | Gap (not implemented) |
| 20 | Emergency path verified end to end (detector + spoken hook + staff alert) | Implemented (detector + spoken hook); verify the staff alert end to end |
| 21 | Load test at expected concurrency; verify LiveKit plan limits | Required |
| 22 | Exercise rollback and kill switches in staging | Required |

### P2 — hardening

| # | Item | Status |
| --- | --- | --- |
| 23 | Dual-key rotation window for `AGENT_GATEWAY_API_KEY` | Required |
| 24 | `idempotency_records` retention/cleanup | Required |
| 25 | Automated DSAR/erasure workflow | Required |
| 26 | Record-level access audit trail for all staff reads | Gap |
| 27 | Data residency assessment and documented decision | Required |

---

## 12. Known limitations (be explicit with stakeholders)

- **No call recording is implemented.** The disclosure says "This call may be
  recorded", which is inaccurate today. Either implement recording with consent
  or change the disclosure.
- **No consent capture or opt-out.** The notice is spoken; there is no stored
  consent artefact and no "stop processing" path.
- **Retention was documented but not enforced.** The purge script exists; the
  schedule does not.
- **Redaction is wired at the metrics writer**, but `tool_events` remains a
  restricted PHI store; verify no other path persists tool payloads.
- **No vendor DPAs/BAAs or residency assessment** are in this repository.
- **No DSAR, grievance, or breach playbook** is implemented as process.
- **Minors**: there is no age gate or verifiable parental consent.
- **Disclosure is English-only** even though callers may speak Hindi, Kannada,
  or Tulu.
- **Rate limiting is per-process and in-memory.**
- **No Dockerfile is committed.** `render.yaml` and `Frontend/vercel.json` exist,
  but their secrets and environment values must be filled in the hosting
  dashboards.

---

## 13. Related documents

- [`docs/COMPLIANCE.md`](COMPLIANCE.md) — DPDP mapping, data inventory, vendor
  register, open items.
- [`docs/ARCHITECTURE.md`](ARCHITECTURE.md) — runtime and safety invariants.
- [`docs/CONTRACT.md`](CONTRACT.md) — the agent ↔ backend tool contract.
- `docs/RESILIENCE.md` — retries, timeouts, and degradation. This file is owned
  by the sibling resilience change and may not exist in this worktree yet.
- [`README.md`](../README.md) — local quickstart and commands.
