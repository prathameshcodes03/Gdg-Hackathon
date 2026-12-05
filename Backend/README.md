# AI Dental Clinic Receptionist — Backend

Reliable appointment-management backend for a **single dental clinic** with **multiple dentists, specializations, services, and schedules**. Built with FastAPI + **Neon PostgreSQL** + SQLAlchemy 2.0 + **psycopg v3** + **Alembic** + Pydantic v2 + PyJWT + Argon2. **No SQLite. No AI / voice / frontend / telephony in this phase.** **Receptionist only; no medical diagnosis, treatment recommendation, or prescription.**

Engineering philosophy: **Understand → Act → Verify → Recover → Improve.** **No success is returned unless the database operation completed and the resulting appointment was read back and verified.**

## 1. Product scope
- Answer clinic info; list services; list dentists/schedules; **deterministic availability**; **book / reschedule / cancel**; retrieve confirmation; **shared JWT authentication (PATIENT / DOCTOR / ADMIN) + legacy `X-Patient-Token` compatibility**; **ownership enforcement**; **audit trail**; **idempotency**; **no medical advice.**
- The AI voice agent calls these endpoints as a **controlled tool layer** through the `/api/agent` gateway (`app/api/agent.py`); it never manipulates the database directly.

## 2. Technology stack
Python 3.13+ (tested locally on Python 3.14.3 venv) · FastAPI · Uvicorn · **SQLAlchemy 2.0** · **Neon PostgreSQL** · **psycopg 3 (`postgresql+psycopg://`)** · **Alembic** · Pydantic v2 + pydantic-settings · PyJWT + Argon2 (`argon2-cffi`) · Pytest + FastAPI TestClient + httpx · Postman. **No SQLite.**

## 3. Project structure
```
Backend/
  app/
    main.py          # FastAPI app, CORS, exception handlers, router registration
    cli.py           # Manual admin bootstrap CLI (`python -m app.cli bootstrap-admin`)
    core/            config.py database.py exceptions.py security.py auth.py dependencies.py
    models/          clinic.py dentist.py service.py patient.py appointment.py audit_log.py idempotency.py user.py
    schemas/         clinic.py dentist.py service.py patient.py appointment.py auth.py admin.py
    api/             health.py clinic.py dentists.py services.py availability.py patients.py appointments.py auth.py admin.py
    services/        clinic_service.py dentist_service.py service_service.py patient_service.py
                     availability_service.py appointment_service.py auth_service.py
    utils/           datetime_utils.py
  migrations/
    env.py           script.py.mako
    versions/        0001_initial_pg.py 0002_auth.py 0003_user_fk_restrict.py
                     0004_agent_handoff_tickets.py 0005_patient_identity_dob.py
                     0006_confirmation_grants.py
  tests/             conftest.py _helpers.py test_*.py
  postman/           AI_Dental_Clinic_Receptionist.postman_collection.json
                     AI_Dental_Clinic_Receptionist.postman_environment.json
  alembic.ini
  seed.py
  .env.example
  .gitignore
  requirements.txt
  README.md
```

## 4. Database — Neon PostgreSQL (no SQLite)
- `DATABASE_URL` **required**; no fallback. `postgresql://` / `postgres://` schemes are normalized to `postgresql+psycopg://`. Keep credentials in `.env` (git-ignored). **No credentials logged.**
- **SSL:** Neon requires TLS (`?sslmode=require`).
- **Connection pooling:** SQLAlchemy `QueuePool` (`pool_pre_ping=True`, `pool_recycle`, `pool_timeout`, `pool_size`, `max_overflow`, `pool_use_lifo`, `prepare_threshold=None`). Use Neon's pooled host (`-pooler.neon.tech`) for runtime `DATABASE_URL` and optional `DIRECT_DATABASE_URL` for Alembic migrations.
- **Schema via Alembic in production:** Run `python -m alembic upgrade head`. `init_db()` (`create_all` + `btree_gist`) is used for tests/local setup and does not replace Alembic. `sqlite://` URLs are rejected.

### Normalized schema
- **clinics**: id, name, address, contact_number, email, timezone, opening_hours, closing_hours, working_days, active.
- **dentists**: id, full_name, specialization, description, contact_information, active, created_at.
- **dentist_schedules**: id, dentist_id FK, working_day (1–7), start_time, end_time, break_start, break_end, active; `UNIQUE(dentist_id, working_day)`.
- **services**: id, name, description, duration_minutes, price numeric, required_specialization, active.
- **patients**: id, full_name, contact_number, email, access_token_hash (sha256; raw token issued once on legacy `POST /api/patients`), created_at, updated_at, and (migration `0005`, all nullable) `date_of_birth`, `phone_normalized`, `name_normalized` with the composite `ix_patients_identity_lookup` index.
- **users**: id, email (`ux_users_email_lower` case-insensitive unique index), password_hash (Argon2), role (`ADMIN`, `DOCTOR`, `PATIENT`), is_active, patient_id FK (`ON DELETE RESTRICT`, unique), dentist_id FK (`ON DELETE RESTRICT`, unique), `ck_users_role_profile_match`, created_at, updated_at, last_login_at.
- **appointments**: id, patient_id FK, dentist_id FK, service_id FK, appointment_date, start_time, end_time, `start_dt_utc`, `end_dt_utc` (`timestamptz`), status CHECK, `booking_reference` UNIQUE, cancellation_timestamp, created_at, updated_at.
- **idempotency_records**: request_key UNIQUE, endpoint, request_hash, appointment_id, response_body, created_at.
- **audit_logs**: appointment_id, patient_id, action, actor, details (JSON; no PII/secrets), created_at.

### PostgreSQL-level appointment overlap prevention
```sql
CREATE EXTENSION IF NOT EXISTS btree_gist;
ALTER TABLE appointments ADD CONSTRAINT excl_appointment_dentist_no_overlap
  EXCLUDE USING gist (
    dentist_id WITH =,
    tstzrange(start_dt_utc, end_dt_utc, '[)') WITH &&
  ) WHERE (status = 'CONFIRMED');
```
No overlapping `CONFIRMED` appointments for the same dentist (half-open `[)` range allows adjacent back-to-back slots; cancelled/completed/no-show do not block). Combined with in-process `RLock`, transaction re-check, idempotency keys, and read-back verification.

**Demo data:** `seed.py` is idempotent and seeds one demo clinic, 3 dentists with schedules, and 5 demo services. Demo prices/durations are not official clinical facts.

## 5. Alembic migrations
`alembic.ini` + `migrations/`. Reads `DIRECT_DATABASE_URL` if set, otherwise `DATABASE_URL`.
```bash
cd Backend
python -m alembic upgrade head        # apply migrations (0001_initial_pg -> ... -> 0006_confirmation_grants)
python -m alembic current             # inspect current revision
python -m alembic downgrade base      # revert all migrations
```

## 6. API endpoints (19 total, prefix `/api`)
Public discovery & booking:
- `GET /api/health`
- `GET /api/clinic`
- `GET /api/dentists`
- `GET /api/dentists/{dentist_id}`
- `GET /api/dentists/{dentist_id}/schedule`
- `GET /api/services`
- `GET /api/services/{service_id}`
- `GET /api/availability?service_id=&date=&dentist_id=`
- `POST /api/patients` (legacy patient creation; optional `date_of_birth`; issues one-time `X-Patient-Token`)
- `GET /api/patients/{patient_id}` (Bearer JWT or `X-Patient-Token`)
- `POST /api/appointments` (Bearer JWT or `X-Patient-Token`)
- `GET /api/appointments/{appointment_id}` (Bearer JWT or `X-Patient-Token`)
- `PATCH /api/appointments/{appointment_id}/reschedule` (Bearer JWT or `X-Patient-Token`)
- `DELETE /api/appointments/{appointment_id}` (Bearer JWT or `X-Patient-Token`)

Authentication & Admin:
- `POST /api/auth/register` (public patient registration; role forced to `PATIENT`)
- `POST /api/auth/login` (shared login for `PATIENT` / `DOCTOR` / `ADMIN`)
- `GET /api/auth/me` (Bearer JWT required)
- `POST /api/admin/doctors` (Bearer JWT with `ADMIN` role required)
- `PATCH /api/admin/patients/{patient_id}/date-of-birth` (Bearer JWT with `ADMIN`
  role required; fill-only enrollment for a legacy NULL-DOB record)

Interactive docs: `/docs` and `/openapi.json`.

### Agent gateway (AI voice agent)

Mounted at `/api/agent` and documented in `../docs/CONTRACT.md`. It verifies the
agent's signed identity token and HMAC confirmation reference before calling the
same services as the public API:

- `GET /api/agent/health`
- `GET /api/agent/business`
- `GET /api/agent/services`
- `GET /api/agent/availability`
- `POST /api/agent/identity/verify`
- `GET /api/agent/appointments`
- `GET /api/agent/appointments/{id}`
- `POST /api/agent/appointments`
- `POST /api/agent/appointments/{id}/reschedule`
- `POST /api/agent/appointments/{id}/cancel`
- `POST /api/agent/handoffs`

Identity verifies **full name + date of birth + phone** against the indexed
normalized keys and exact DOB (`patients.date_of_birth`, migration `0005`). Records
with a NULL DOB fail closed with `handoff_required=true`. An anonymous
`POST /api/patients` may set a DOB only when it creates a new record: re-posting an
existing name + phone returns that record unchanged and never assigns or
overwrites its DOB. Legacy NULL-DOB records are enrolled by authenticated staff
through `PATCH /api/admin/patients/{patient_id}/date-of-birth` (fill-only; a
differing existing DOB is `409`). Confirmation references bind the verified patient
id and the exact action target. Handoff tickets use the additive
`handoff_tickets` table from migration `0004`.

### Live voice transport & staff console

The browser never holds `LIVEKIT_API_SECRET`; it asks the backend for a
short-lived room token. Caller tokens dispatch the worker registered as
`LIVEKIT_AGENT_NAME` (`dental-agent`).

- `GET /api/livekit/status` — public readiness (`configured`, `agent_name`)
- `POST /api/livekit/token` — Bearer JWT; creates a per-user room
  (`call-u<user_id>-...`) and returns `{url, token, room_name, identity}`.
  A requested room must be inside the caller's own namespace, otherwise `403`.
- `GET /api/handoffs` — `DOCTOR`/`ADMIN`; active queue (`include_closed=true` for all)
- `POST /api/handoffs` — Bearer JWT; caller "Human help"; idempotent per live call
  and restricted to the caller's own room namespace
- `PATCH /api/handoffs/{id}` — `DOCTOR`/`ADMIN`; set `open` / `claimed` / `closed`
- `POST /api/handoffs/{id}/join` — `DOCTOR`/`ADMIN`; verifies the LiveKit room still
  exists **and has participants** before minting a supervisor token and claiming
  the ticket. A dead room returns `409` and leaves the ticket untouched.
- `GET /api/calls` — `DOCTOR`/`ADMIN`; agent-owned `calls` rows (read-only)
- `GET /api/calls/{call_id}` — call row + turns + handoff tickets
- `GET /api/analytics/summary` — measured calls, outcomes, cost, and P95 latency
  from `turns.e2e_latency_ms` (never derived from TTFT + TTFB)

Voice endpoints fail closed with `503` when `LIVEKIT_URL`,
`LIVEKIT_API_KEY` or `LIVEKIT_API_SECRET` is missing. The supervisor identity is
`staff:<user_id>`, which the worker recognizes to pause the AI while a human is
present.

## 7. Authentication & Authorization

### Password hashing & JWT
- **Argon2** (`argon2-cffi`). Passwords must be >= 8 characters with at least one letter and one digit. Never stored in plaintext, logged, or returned.
- **JWT** (`PyJWT`, `HS256`): claims `sub` (user id), `role`, `iat`, `exp`, `jti`. `JWT_SECRET_KEY` must be a strong secret (>= 32 chars, non-placeholder) when `ENVIRONMENT=production`. No refresh tokens or logout endpoint (short-lived access tokens expire naturally).

### Role-based access control
| Resource | PATIENT | DOCTOR | ADMIN |
|---|---|---|---|
| Clinic / dentists / services / availability | Yes | Yes | Yes |
| View own patient profile (`GET /api/patients/{id}`) | Own only | No (403) | Yes |
| Book appointment (`POST /api/appointments`) | Own `patient_id` only | No (403) | Any `patient_id` |
| View / reschedule / cancel appointment | Own only | No (403) | Yes |
| Register dentist (`POST /api/admin/doctors`) | No (403) | No (403) | Yes |
| Enroll legacy patient DOB (`PATCH /api/admin/patients/{id}/date-of-birth`) | No (403) | No (403) | Yes |

- Note on `POST /api/appointments`: callers provide `patient_id` in the JSON body; when authenticated as `PATIENT` via JWT, the server verifies `patient_id == current_user.patient_id` (returning `403` otherwise). Legacy `X-Patient-Token` remains supported when no `Authorization: Bearer` header is sent.
- `login` returns generic `401 "Invalid email or password."` for unknown emails, wrong passwords, and disabled accounts, using dummy Argon2 verification on unknown emails to reduce timing differences.

### Admin bootstrap (first admin)
```bash
cd Backend
cp .env.example .env   # set ADMIN_EMAIL and ADMIN_PASSWORD (and DATABASE_URL)
python -m app.cli bootstrap-admin
```
Reads `ADMIN_EMAIL` / `ADMIN_PASSWORD` from `.env` / environment via Pydantic `Settings` (or prompts interactively). Never run on application startup.

## 8. Environment variables
Copy `.env.example` → `.env` (git-ignored):
- `APP_NAME`, `ENVIRONMENT` (`development` / `production`)
- `DATABASE_URL` (Neon pooled URL with `?sslmode=require`)
- `DIRECT_DATABASE_URL` (optional direct Neon URL for Alembic)
- `CLINIC_TIMEZONE` (default `Asia/Kolkata`)
- `CORS_ORIGINS` (comma-separated browser origins; wildcard `*` rejected when credentials enabled)
- `RATE_LIMIT_ENABLED` (master switch; default `true`)
- `RATE_LIMIT_AUTH_PER_MINUTE` / `RATE_LIMIT_AUTH_BURST` (default `5` / `10`)
- `RATE_LIMIT_AGENT_PER_MINUTE` / `RATE_LIMIT_AGENT_BURST` (default `60` / `60`, keyed by `X-Call-Id`)
- `RATE_LIMIT_AGENT_IP_PER_MINUTE` / `RATE_LIMIT_AGENT_IP_BURST` (default `120` / `120`)
- `RATE_LIMIT_STAFF_PER_MINUTE` / `RATE_LIMIT_STAFF_BURST` (default `120` / `120`, keyed by JWT `sub`)
- `RATE_LIMIT_PUBLIC_PER_MINUTE` / `RATE_LIMIT_PUBLIC_BURST` (default `60` / `60`)
- `RATE_LIMIT_PER_MINUTE` (legacy generic limiter; unused by routes)
- `CACHE_ENABLED` (default `true`), `CACHE_TTL_BUSINESS_SECONDS` (`300`),
  `CACHE_TTL_AVAILABILITY_SECONDS` (`10`), `CACHE_TTL_ANALYTICS_SECONDS` (`30`),
  `CACHE_MAX_ENTRIES` (`2048`)
- `JWT_SECRET_KEY`, `JWT_ALGORITHM`, `JWT_ACCESS_TOKEN_EXPIRE_MINUTES`
- `ADMIN_EMAIL`, `ADMIN_PASSWORD` (for `bootstrap-admin` CLI)
- `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT`, `DB_POOL_RECYCLE`
- `CONFIRMATION_SECRET` (must match the agent worker's value; a strong secret is
  required when `ENVIRONMENT=production` — the known `dev-change-me` default is
  rejected), `AGENT_IDENTITY_TTL_SECONDS`
- `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` (required for browser
  voice and staff supervisor tokens), `LIVEKIT_AGENT_NAME` (default
  `dental-agent`), `LIVEKIT_DEPLOYMENT` (optional LiveKit Cloud deployment),
  `LIVEKIT_TOKEN_TTL_SECONDS` (default `900`)

The backend loads `.env` then the repo-root `../.env` (the last file wins), so a
single root `.env` can serve both the backend and the agent worker. Environment
variables always take priority over dotenv files.

## 9. Installation & running
```bash
cd Backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                 # configure DATABASE_URL, JWT_SECRET_KEY, CONFIRMATION_SECRET
python -m alembic upgrade head       # apply migrations
python seed.py                       # optional demo data
python -m app.cli bootstrap-admin    # create first ADMIN user
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

## 10. Automated testing — PostgreSQL, not SQLite
Tests require a **separate disposable PostgreSQL database** (`TEST_DATABASE_URL`). Never point `TEST_DATABASE_URL` at production Neon data:
- `tests/conftest.py` creates and drops an isolated schema `test_<uuid>` per test.
- `tests/test_alembic_migration.py` creates and drops a temporary database `dental_migration_test` on the test server.

```bash
cd Backend
TEST_DATABASE_URL="postgresql+psycopg://user:pass@host/dental_test?sslmode=require" python -m pytest -q
```
Check the actual test run output in your environment before deploying or merging.

## 11. Postman
Import `Backend/postman/AI_Dental_Clinic_Receptionist.postman_collection.json` and `Backend/postman/AI_Dental_Clinic_Receptionist.postman_environment.json`:
1. Set `base_url` (default `http://127.0.0.1:8000`).
2. Set `patient_email`/`patient_password`, `doctor_email`/`doctor_password`, `admin_email`/`admin_password`, and `appointment_date` (future working day) in the Postman environment.
3. Login requests automatically populate `patient_token`, `doctor_token`, and `admin_token` environment variables; legacy endpoints use `patient_access_token`.

## 12. Known limitations (MVP)
- No refresh tokens, token revocation/logout blocklist, or password-reset flow.
- In-memory token-bucket rate limiting and the response cache are single-process
  only. They are exact on a long-running single-uvicorn host. The current Vercel
  Functions deployment is per-request, so limits and caches are per instance; use
  a shared limiter/cache before scaling a long-running backend horizontally (see
  [resilience](../docs/RESILIENCE.md) and [deployment](../docs/DEPLOYMENT.md)).
- `init_db()` still executes on FastAPI startup alongside Alembic migrations.
- No endpoints yet for `COMPLETED` / `NO_SHOW` transitions, doctor schedule editing, or listing a patient's appointments.
- Audit logs do not enforce cryptographic immutability.
- Live Neon execution and Postman runner execution must be verified against your target Neon branch/environment.
- Agent gateway: identity verifies name + DOB + phone. A NULL DOB (pre-`0005`
  records) fails closed and requires staff enrollment/handoff; there is no
  name+phone-only fallback, and the anonymous `POST /api/patients` endpoint never
  assigns a DOB to an existing record. All three mutations persist the client key and the signed confirmation
  grant (`jti`) in the same transaction as the write. An exact same-grant same-key
  retry replays; a changed key or stale replay is `409`; a fresh confirmation can
  perform a new operation. Cancelling an already-cancelled appointment with a fresh
  confirmation returns its final state without another audit row.

## 13. Resilience and operations

The backend is deployed as **one uvicorn process**. That is a deliberate
constraint: the shared token bucket in `app/core/security.py` and the TTL
response cache in `app/core/cache.py` are process-local, so their accounting is
exact without Redis or a broker. The full decision record is
[`../docs/RESILIENCE.md`](../docs/RESILIENCE.md).

### Rate limits

| Surface | Key | Sustained | Burst |
| --- | --- | ---: | ---: |
| Auth login/register (+ OTP resend) | IP (OTP also IP+email, 3/min) | 5/min | 10 |
| `/api/agent/*` | `X-Call-Id` | 60/min | 60 |
| `/api/agent/*` ceiling | IP | 120/min | 120 |
| Staff/admin/calls/handoffs/livekit token | JWT `sub` | 120/min | 120 |
| Public discovery reads and `POST /api/patients` / `POST /api/appointments` | IP | 60/min | 60 |

Rejections return `429`, the standard error envelope, and `Retry-After` (also
`details.retry_after_seconds`). `RATE_LIMIT_ENABLED=false` disables every
policy for local benchmarking. `X-Forwarded-For` is intentionally not trusted;
put a trusted proxy in front only after adding explicit proxy configuration.

### Cache policy

`app/core/cache.py` stores serialized response payloads (never ORM objects) in
an LRU/TTL cache. `Cache-Control` is applied by middleware in `app/main.py`.

| Path | TTL | Invalidation |
| --- | ---: | --- |
| `/api/clinic`, `/api/services*`, `/api/dentists*`, `/api/agent/business`, `/api/agent/services` | 300 s | TTL only |
| `/api/availability`, `/api/agent/availability` | 10 s | `invalidate_availability()` after every committed booking, reschedule, or cancellation |
| `/api/analytics/summary` | 30 s | TTL only |
| Auth, patients, appointments, handoffs, calls, LiveKit tokens | — | `no-store` |

`GET /api/health` includes operational counters under `resilience`:
`cache.{hits,misses,entries,evictions,expired,hit_rate,generation}` and
`rate_limiter.{allowed,rejected,tracked_keys}`. It exposes no request or
patient data.

### Verification

```bash
cd Backend
python -m pytest tests/test_rate_limiting.py tests/test_cache.py --noconftest -q
```

The concurrent benchmark is
`services/agent/tests/resilience/load_test.py`; it asserts no `5xx`, a
`Retry-After` on every `429`, and no transport errors, and writes JSON/Markdown
reports under `services/agent/tests/resilience/results/`.

## Registration email delivery (Brevo)

Registration OTP messages are sent by the FastAPI backend through Brevo's transactional email API (`POST https://api.brevo.com/v3/smtp/email`). The API key and sender configuration belong only in `Backend/.env`; never put them in Vite variables or frontend code.

1. Create or sign in to a Brevo account and enable transactional email for the account.
2. In **Settings → Senders, Domains & IPs**, add the exact sender address you plan to use (for example, `no-reply@your-domain.example`) and complete the verification email Brevo sends. Authenticate the sending domain in Brevo for production deliverability. The address configured below must be a verified sender.
3. In **Settings → SMTP & API → API keys**, create a v3 API key and copy it when shown. Keep it private. Brevo documents API key creation [here](https://help.brevo.com/hc/en-us/articles/40159485019794-Create-and-manage-your-API-keys) and sender verification [here](https://developers.brevo.com/docs/getting-started-with-senders-and-domains).
4. Set these backend-only variables in `Backend/.env`:

   ```dotenv
   BREVO_API_KEY=your-v3-api-key
   BREVO_SENDER_EMAIL=no-reply@your-domain.example
   BREVO_SENDER_NAME=Dentora
   ```

5. Restart the backend and test registration with an inbox you control. Delivery is not considered configured until the credentials and verified sender are present and a real message has been received.

The integration uses Brevo's [transactional email API](https://developers.brevo.com/docs/send-a-transactional-email), has a 10-second request timeout, and returns a safe delivery error without logging API keys, OTPs, or provider response bodies. Automated tests mock the HTTP call.


## Profile avatars (ImageKit)

The backend signs direct browser uploads; the ImageKit private key never leaves FastAPI. Configure these values only in `Backend/.env` (the frontend receives only the public key, URL endpoint, and short-lived upload authentication values):

```dotenv
IMAGEKIT_PUBLIC_KEY=public_xxx
IMAGEKIT_PRIVATE_KEY=private_xxx
IMAGEKIT_URL_ENDPOINT=https://ik.imagekit.io/your_imagekit_id
```

In the ImageKit dashboard, open **Developer Options → API Keys** to copy the Public Key and Private Key, and open **URL-endpoints** to copy the URL endpoint. Restart the backend after setting them. The backend issues one-time upload challenges, checks ImageKit file metadata (file type, size, exact per-upload name and avatar folder), saves only the URL and file ID, and then attempts to remove any replaced asset. ImageKit upload authentication is signed server-side; see the [ImageKit JavaScript integration guide](https://imagekit.io/docs/integration/javascript) and [API overview](https://imagekit.io/docs/api-overview).
