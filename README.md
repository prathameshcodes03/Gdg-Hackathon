# Dentora Dental Clinic — Reliable AI Voice Agent

GDG on Campus VCET Mini Hackathon entry. A browser-based voice agent for Dentora
Dental Clinic that books, reschedules, and cancels appointments through
backend-verified workflows, answers policy/FAQ questions from an approved
knowledge base and live clinic facts from structured backend tools, and
escalates to a human with context.

**Submission deadline** is 5 December 2026 at 11:59 PM IST. [Challenge brief](https://gdg-vcet.vercel.app/challenge)

**Branch** `feat/ai-voice-agent-scaffold`. [Challenge verification](docs/CHALLENGE_VERIFICATION.md) · [Evidence](evidence/README.md) · [Deployment](docs/DEPLOYMENT.md)

**Live:** [Frontend](https://dentora-dental-clinic-lac.vercel.app) · [Backend health](https://dentora-backend.vercel.app/api/health) · [Deployment runbook](docs/DEPLOYMENT.md)

## Stack

| Layer | Choice |
| --- | --- |
| Transport | LiveKit Cloud rooms, browser WebRTC |
| Agent runtime | `livekit-agents==1.9.1` (Python) |
| Voice | Sarvam Saaras v4 streaming STT and Bulbul v4 Flash TTS |
| Conversation model | Sarvam `sarvam-105b-conversations` |
| Turn-taking | `inference.TurnDetector()` + adaptive barge-in |
| Knowledge | Gemini embeddings with pgvector on Neon, strict refusal below threshold |
| Tools | MCP stdio server over the FastAPI `/api/agent` gateway |
| Backend | FastAPI + SQLAlchemy + Alembic (`Backend/`) |
| Database | Neon Postgres |
| Deploy | Agent on LiveKit Cloud (`dental-agent`, ap-south, free tier); React and FastAPI on Vercel |

## Layout

```
Backend/               Real FastAPI backend (business schema, auth, agent gateway)
Frontend/              Dentora React web app with voice calls and a staff console
services/mock_api/     Contract-complete mock, optional for offline contract tests
services/agent/        AI pipeline: LiveKit agent, MCP server, RAG, metrics
packages/shared/       Generated OpenAPI types
db/migrations/         0002 agent-owned schema (0001 is a deprecated no-op)
docs/                  Architecture, contract, decisions
```

## Quickstart

Python 3.12 is recommended. The commands below are Windows `cmd` and call the venv
interpreter directly, so activation is optional. In Windows PowerShell run the
same commands without the `::` comment lines. On macOS/Linux use `.venv/bin/python`
and `cp` instead of `.venv\Scripts\python.exe` and `copy`.

```bat
:: 0. One venv for backend + agent
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r Backend\requirements.txt
.venv\Scripts\python.exe -m pip install -e "services/agent[dev]"

:: 1. Configuration. Both services load this repo-root .env regardless of CWD.
copy .env.example .env
:: fill DATABASE_URL, LIVEKIT_*, SARVAM_API_KEY, GOOGLE_API_KEY
:: LLM_PROVIDER defaults to sarvam; Google embeddings still need GOOGLE_API_KEY
```

For anything beyond local development (`ENVIRONMENT=production`), replace the
placeholder secrets before starting either process: set a strong `JWT_SECRET_KEY`
(>= 32 chars) and a strong `CONFIRMATION_SECRET` shared by the agent worker, its
MCP stdio subprocess, and the backend. The backend refuses to boot in production
with the committed `dev-change-me` / `change-me-*` placeholders.

Apply schema in this order (business migrations first, then the agent-owned
pgvector tables, then demo data):

```bat
:: 2. Business schema (Alembic needs DATABASE_URL)
cd Backend
..\.venv\Scripts\python.exe -m alembic upgrade head
cd ..

:: 3. Agent schema: pgvector extension + calls/turns/tool_events/kb_chunks/prices
.venv\Scripts\python.exe services\agent\scripts\apply_agent_schema.py

:: 4. Idempotent demo clinic, dentists, services
cd Backend
..\.venv\Scripts\python.exe seed.py
cd ..

:: 5. Optional knowledge-base ingest (needs DATABASE_URL + GOOGLE_API_KEY)
.venv\Scripts\python.exe services\agent\scripts\ingest_kb.py --dry-run
.venv\Scripts\python.exe services\agent\scripts\ingest_kb.py
```

`apply_agent_schema.py` is a Windows-friendly, idempotent alternative to
`psql "$DATABASE_URL" -f db/migrations/0002_agent.sql`.

Run the backend and the agent in separate terminals, each starting from the repo
root:

```bat
:: terminal A — real FastAPI backend on :8000
cd Backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

The browser registration form accepts an optional date of birth for voice
verification. Use a synthetic name, phone number, and DOB for the demo.
The agent verifies all three before accessing a patient's appointments.
For a CLI-only call, you can also enroll a fresh demo caller through the API:

```bat
curl -X POST http://127.0.0.1:8000/api/patients ^
  -H "Content-Type: application/json" ^
  -d "{\"full_name\":\"Asha Rao\",\"contact_number\":\"+919876543210\",\"date_of_birth\":\"1987-04-12\"}"
```

An anonymous `POST /api/patients` may enroll a DOB only when it creates a **new**
record. Re-posting an existing name + phone returns that record unchanged and
never assigns or overwrites its DOB. A legacy record that predates migration
`0005` stays NULL-DOB and fails voice verification closed until clinic staff
enroll it through `PATCH /api/admin/patients/{id}/date-of-birth` (ADMIN JWT
required; see `Backend/README.md`).

A fresh demo needs **no** admin account: the `POST` above creates a new record
with its DOB already set. An ADMIN user is only needed to enroll an **existing**
legacy record, and is optional otherwise. Create one with
`cd Backend && python -m app.cli bootstrap-admin` (see
[Admin bootstrap](Backend/README.md#admin-bootstrap-first-admin)).

```bat
:: terminal B — preflight (add --live once keys exist), then the worker
.venv\Scripts\python.exe services\agent\scripts\preflight.py
.venv\Scripts\python.exe services\agent\scripts\preflight.py --live
cd services\agent
..\..\.venv\Scripts\python.exe -m agent.main dev
```

```bat
:: terminal C — Dentora web app
cd Frontend
npm ci
npm run dev
```

Open `http://localhost:5173`, register or sign in, and start a voice call from
`/call`. Allow microphone access when prompted. The browser obtains a short-lived
LiveKit token from FastAPI. Staff can sign in and open `/staff` for calls,
analytics, and handoffs. If the frontend is deployed separately, set
`VITE_API_URL` to the backend origin for the build and add the frontend origin
to `CORS_ORIGINS` on the backend.

For a headless diagnostic join, run
`.venv\Scripts\python.exe services\agent\scripts\mint_token.py --identity caller`.

`preflight.py` is offline by default: it validates provider selection and
credentials, a loopback backend/database, pgvector and the embedding dimension,
and never calls a hosted provider. `--live` adds bounded read-only probes for
Sarvam/Gemini/Groq, Google embeddings, the actual configured Sarvam TTS plugin, and LiveKit
(no rooms or dispatches are created). The TTS probe is what proves
`bulbul:v4-flash` is enabled on the account; if it is not, use the verified v3
pair `SARVAM_TTS_MODEL=bulbul:v3` and `SARVAM_TTS_SPEAKER=simran` (v3 and v4-flash
share no speaker names), then re-run with
`--live --tts-model bulbul:v3 --tts-speaker simran`.

The agent connects to a LiveKit room and calls the backend only through its MCP
server, which targets the real `/api/agent` gateway. `API_BASE_URL` and
`API_PREFIX` switch to the optional mock without code changes:
`API_BASE_URL=http://127.0.0.1:8001`, `API_PREFIX=`. On Git Bash/macOS/Linux,
`make backend|agent|test|preflight|token` wraps the same commands.

## Safety invariants

- Identity is verified by the backend (name + DOB + phone) before any protected
  read or mutation; the verification token is short-lived and required by every
  mutation. A record without a DOB fails closed and is handed to a human.
- Destructive actions require an explicit caller confirmation detected by code,
  not by the LLM, and a signed reference bound to the exact patient/action/target
  plus a unique grant id. One confirmation authorizes at most one committed
  mutation; retries replay only with the same grant and idempotency key.
- The agent only claims success after the backend returns 2xx and the row is
  persisted. On a timeout it says it could not confirm and never claims success;
  an exact same-grant same-key retry is safe, but it does not perform an automatic
  status lookup.
- Policy/FAQ answers come only from retrieved KB chunks above the threshold;
  live clinic facts (hours, services, prices, slots) come from the structured
  backend tools. Below-threshold questions are refused and escalated.

## Resilience and operations

The deployment is deliberately small: **one FastAPI/uvicorn process**, **two
LiveKit agent workers under one agent name**, **one MCP stdio subprocess per
call**, and **Neon Postgres only**. One backend process makes the in-process
rate limiter and response cache exact, so there is no Redis or broker.

- **Rate limits**: auth 5/min/IP (burst 10); `/api/agent` 60/min per `X-Call-Id`
  plus 120/min/IP; staff APIs 120/min per JWT subject; public reads 60/min/IP.
  Rejections are `429` with `Retry-After`.
- **Caches**: clinic/services/dentists 5 min; availability 10 s and invalidated
  after a committed booking/reschedule/cancel; analytics 30 s; KB query cache in
  Postgres 15 min, cleared on ingest. Identity, patients, appointments,
  handoffs, and room tokens are never cached.
- **Batching / queueing**: `tool_events` flush at 20 rows or 500 ms, bounded at
  200 with drop-oldest; turns flush once at call end. Bookings, identity, and
  handoffs stay synchronous. A handoff gets three attempts (two retries), then
  the agent speaks the clinic phone number. There is no outbox.
- **Provider retries**: LLM/STT/TTS retry twice with exponential backoff and
  jitter; after exhaustion the agent says nothing was booked or changed and
  ends the call.
- **Worker load**: `MAX_CONCURRENT_CALLS_PER_WORKER` (default 10) admits calls
  per worker, and each call holds at most 4 outbound requests
  (`MCP_OUTBOUND_CONCURRENCY`). The default pool is about 20 concurrent calls
  (up to 80 outbound requests in a burst).

Run the default two-worker pool and the resilience benchmark:

```bat
.venv\Scripts\python.exe services\agent\scripts\run_workers.py
.venv\Scripts\python.exe services\agent\tests\resilience\load_test.py --concurrency 20 --duration 20
```

The load test asserts no `5xx`, `Retry-After` on every `429`, and no transport
errors, and writes JSON/Markdown reports under
`services/agent/tests/resilience/results/`. See
[docs/RESILIENCE.md](docs/RESILIENCE.md) for the ADR, policy tables, failure
modes, all knobs, and the reconciliation list.

See `docs/ARCHITECTURE.md` and `docs/CONTRACT.md`.
