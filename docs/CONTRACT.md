# Backend contract — v0.2

The agent talks to the backend only through this HTTP contract, wrapped by the MCP
server. The real FastAPI serves it under **`/api/agent`**
(`Backend/app/api/agent.py`); the optional mock serves the same shapes at the root.
Both expose `/openapi.json`.

Base URL: `API_BASE_URL` + `API_PREFIX` (defaults: `http://127.0.0.1:8000` +
`/api/agent`; mock: `http://127.0.0.1:8001` + empty prefix).

## Headers

| Header | Used by | Meaning |
| --- | --- | --- |
| `X-Verification-Token` | protected reads, mutations | Short-lived token from `/identity/verify` |
| `X-Confirmation-Ref` | mutations | HMAC reference minted after the caller explicitly confirms |
| `X-Call-Id` | mutations | Binds the confirmation reference to this call |
| `X-Fault` | mock only | `timeout`, `error500`, `slow`, `slot_taken` |

## Identity token

`POST /identity/verify` returns a token signed by the backend. It encodes the
patient id and an expiry (15 minutes). It is required for every protected read and
mutation. Owned and signed by the backend; the agent only carries it.

The original safety contract is **full name + date of birth + phone on file**. The
real backend stores this in `patients` with an additive nullable `date_of_birth`
(migration `0005_patient_identity_dob`). Matching uses the indexed normalized phone
and name plus an **exact DOB**; it never scans the patient table. Ambiguous matches
are never resolved by picking one.

Records created before `0005` (or by an old client that omitted the DOB) have a NULL
DOB. They **fail closed**: `verified=false`, `handoff_required=true`, and no token.
The gateway never fabricates or guesses a DOB, and the caller is routed to a human.
An anonymous `POST /api/patients` may supply `date_of_birth` only when it creates a
**new** record. Re-posting an existing name + phone returns that record unchanged
(`created=false`, no token) and never assigns or overwrites its DOB, so knowing a
name + phone is not enough to claim an identity. Old clients that only send name +
phone keep working. A legacy NULL-DOB record is onboarded by authenticated clinic
staff via `PATCH /api/admin/patients/{patient_id}/date-of-birth` (ADMIN JWT,
fill-only; a differing existing DOB is `409`). The optional mock validates a seeded
DOB too.

## Confirmation reference

Minted by the agent process **after code (not the LLM) observes an explicit yes**.
Format: `base64url(payload).HMAC-SHA256`, payload
`{call_id, action, patient_id, target, exp, jti}`, TTL 120s. `target` is the
exact operation target:

| action | `target` |
| --- | --- |
| `book` | `{"service_id": "...", "slot_id": "..."}` |
| `reschedule` | `{"appointment_id": "...", "new_slot_id": "..."}` |
| `cancel` | `{"appointment_id": "..."}` |

`jti` is a unique, signed **grant id**. The backend stores it in `confirmation_grants`
inside the same transaction as the mutation, so one issued confirmation can
authorize **at most one committed write**, across retries, concurrent requests,
and process restarts. A new operation needs a new explicit caller confirmation and
therefore a new `jti`.

The MCP server verifies the signature, call id, action, exact target, and the
presence of `jti` before it forwards. The backend gateway verifies them again
**and** checks that `patient_id` is the patient bound to the identity token
(defence in depth). An action-only reference cannot be reused for another slot,
appointment, or patient.

Retry rules for a mutation:

| Request | Result |
| --- | --- |
| Same grant, same target, same `idempotency_key` | replay the original response; no new write |
| Same grant, same target, different `idempotency_key` | `409 CONFLICT`; no write |
| Same grant replayed after a newer reschedule/cancel | `409 CONFLICT` (or a pure replay for the exact retry); never reverses the newer write |
| New grant (new explicit confirmation), new key | allowed; performs a genuinely new operation |

A missing, expired, malformed, or mismatched reference is `403`. In production the
gateway refuses to start with the known default `CONFIRMATION_SECRET`; set a strong
value shared by the agent and backend.

## Routes

All paths below are relative to `API_PREFIX`.

### `GET /health`
`{"status":"ok"}`. The public `GET /api/health` additionally checks the database.

### `GET /business`
Clinic profile: name, address, phone, email, timezone, hours (7 rows), services,
policies. Used by `get_business_info` for structured answers. `policies` is empty
in the real backend; policy questions go through the KB.

### `GET /services`
`{"services":[{id,name,duration_min,price_inr}]}`. `id` is a string; the agent must
pass it back unchanged. Durations/prices come from the backend's configured demo
data.

### `GET /availability`
Query: `service_id`, `date_from=YYYY-MM-DD`, `date_to=YYYY-MM-DD` (optional; default
today → +7d, max 14d).
Response: `{"service_id":"...","slots":[{"slot_id":"<ISO datetime>","starts_at":"...","duration_min":30}]}`
`slot_id` is the exact local ISO timestamp; the agent must only offer returned
slots. The gateway unions the backend's per-day, per-dentist slots and deduplicates
identical times. Booking auto-assigns an eligible dentist.

### `POST /identity/verify`
Body: `{"name":"Asha Rao","phone":"9876543210","dob":"1987-04-12"}`. All three are
required; a missing or malformed DOB is `422`.
Response: `{"verified":true,"customer_id":"...","customer_name":"Asha Rao","token":"..."}`
or `{"verified":false,"message":"..."}`. An ordinary mismatch is `200` with
`verified=false` so the agent can retry once. A NULL DOB on file or an ambiguous
match returns `verified=false` with `"handoff_required": true` (and a coarse
`reason`); the agent must hand off, not retry or guess. The failure message never
says which field failed, and the response never echoes the DOB.

### `GET /appointments`
Header: `X-Verification-Token`. Returns the verified caller's **booked** appointments.
`{"appointments":[{appointment_id,service_id,service_name,starts_at,status}]}`
(`appointment_id` and `service_id` are strings; backend `CONFIRMED` maps to `booked`).

### `GET /appointments/{id}`
Header: `X-Verification-Token`. `200` with the appointment, `404` if it is not the
caller's (do not distinguish "missing" from "not yours").

### `POST /appointments` → `201`
Headers: verification token, confirmation ref (`action=book`, target must equal
this `service_id` + `slot_id`), call id.
Body: `{"service_id","slot_id","idempotency_key"}`
`201` with the appointment; an exact retry (same grant + key) returns the same
appointment with `"replayed": true`. Reusing the grant with a different key → `409`.
Slot unavailable → `409`. Invalid token → `401`; missing/invalid confirmation → `403`.
The backend's transaction, audit, read-back verification, PostgreSQL no-overlap
constraint, and single-use confirmation grant all still apply.

### `POST /appointments/{id}/reschedule` → `200`
Headers: verification token, confirmation ref (`action=reschedule`, target must
equal this appointment id + `new_slot_id`), call id.
Body: `{"new_slot_id","idempotency_key"}`. `409` on slot conflict.
The response's `starts_at` must equal `new_slot_id`. An exact retry (same grant +
target + key) replays the original result. Reusing the grant with a different key,
or replaying a stale grant after a newer reschedule, is `409`; the newer slot is
never undone.

### `POST /appointments/{id}/cancel` → `200`
Headers: verification token, confirmation ref (`action=cancel`, target must equal
this appointment id), call id.
Body: `{"idempotency_key"}`. Returns `status: "cancelled"`. An exact retry replays
the original result. A fresh confirmation for an already-cancelled appointment
returns the same final state without a second audit row. Reusing a grant with a
different key is `409`.

### `POST /handoffs` → `201`
Body: `{"call_id","reason","summary"}`. Reasons: `caller_request`,
`verification_failed`, `tool_failure`, `complex_request`.
Returns `{ticket_id,status:"open",created_at}`. Rows live in
`Backend/app/models/handoff_ticket.py` (`handoff_tickets`). The supervisor dashboard
reads tickets and joins the same LiveKit room with a supervisor token.

## Error semantics

The real backend returns `{"error":{"code","message","details"}}` (the MCP server
extracts `message`). The mock returns `{"detail":"..."}`; the MCP server handles both.

| Status | Meaning | Agent behaviour |
| --- | --- | --- |
| 401 | Missing/expired identity | Re-verify; never claim success |
| 403 | Missing/invalid confirmation | Re-arm and ask again; never claim success |
| 404 | Not found / not yours | Do not reveal; offer human |
| 409 | Slot conflict | Offer alternatives from fresh availability |
| 5xx / timeout | Unknown outcome | "I couldn't confirm that"; idempotent retry or human |

## MCP tools

| Tool | Backend call | Notes |
| --- | --- | --- |
| `get_business_info` | `GET /business` | Structured FAQ |
| `get_services` | `GET /services` | Prices/durations |
| `get_availability` | `GET /availability` | Only source of slots |
| `verify_identity` | `POST /identity/verify` | name + DOB + phone required; returns token/customer_id, or `handoff_required` |
| `list_appointments` | `GET /appointments` | Requires token |
| `get_appointment` | `GET /appointments/{id}` | Requires token |
| `book_appointment` | `POST /appointments` | Token + ref bound to service_id + slot_id |
| `reschedule_appointment` | `POST /appointments/{id}/reschedule` | Token + ref bound to appointment_id + new_slot_id |
| `cancel_appointment` | `POST /appointments/{id}/cancel` | Token + ref bound to appointment_id |
| `create_handoff_ticket` | `POST /handoffs` | Marks the call transferred |
| `search_knowledge` | Neon pgvector | Agent-owned KB, not the backend |

## Neon ownership

Backend (Alembic `Backend/migrations`, `0001_initial_pg` → `0006_confirmation_grants`):
`clinics`, `dentists`, `dentist_schedules`, `services`, `patients`, `users`,
`appointments`, `idempotency_records`, `audit_logs`, `handoff_tickets`,
`confirmation_grants`. Migration `0005` additively adds `patients.date_of_birth`,
`phone_normalized`, `name_normalized`, and the identity lookup index. Migration
`0006` additively adds the single-use `confirmation_grants` table. Neither alters
an existing business column.

Agent (migration `0002_agent.sql`): `calls`, `turns`, `tool_events`, `kb_chunks`,
`prices`. The dashboard reads these through backend read endpoints; the agent writes
them directly.

`db/migrations/0001_business.sql` is a deprecated no-op; apply the backend's Alembic
chain instead. Do not apply the old draft, whose column types differ.

## Frontend integration

The backend now owns token minting and staff reads; the browser never holds
`LIVEKIT_API_SECRET`.

- Caller: `POST /api/livekit/token` (Bearer JWT) → `{url, token, room_name,
  identity}`. The backend creates a unique per-user room (`call-u<user_id>-...`)
  and the token requests dispatch:
  `RoomConfiguration(agents=[RoomAgentDispatch(agent_name="dental-agent")])`.
  `GET /api/livekit/status` is a public, non-secret readiness check. Both return
  `503` when LiveKit is not configured.
- Handoffs: `POST /api/handoffs` creates the caller "Human help" ticket and is
  scoped to the caller's own room namespace. `GET /api/handoffs` (DOCTOR/ADMIN)
  lists the queue. `POST /api/handoffs/{id}/join` verifies the LiveKit room is
  still live **and has participants**, then mints a supervisor token with identity
  `staff:<user_id>` and claims the ticket. A dead/expired room returns `409`
  without claiming or creating a room, so the UI keeps the ticket context and
  shows a fallback.
- Staff telemetry: `GET /api/calls`, `GET /api/calls/{call_id}` and
  `GET /api/analytics/summary` read the agent-owned `calls` / `turns` /
  `handoff_tickets` rows. Analytics use the worker-measured
  `turns.e2e_latency_ms`; they are never derived from TTFT + TTFB. Cost averages
  use ended (measured) calls only.
- Agent events for the UI: LiveKit Agents publishes transcriptions on the
  `lk.transcription` text stream; the browser client receives them as
  `RoomEvent.TranscriptionReceived`. The sender is the transcribed participant,
  so the client maps agent-kind participants to the assistant and everyone else
  to the caller. No custom socket is required.
