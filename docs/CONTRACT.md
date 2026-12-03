# Backend contract — v0.1

The agent talks to the backend only through this HTTP contract, wrapped by the MCP
server. The real FastAPI must match these routes; the mock is the executable spec
(`services/mock_api/app.py`) and serves `/openapi.json`.

Base URL: `API_BASE_URL` (mock: `http://127.0.0.1:8001`).

## Headers

| Header | Used by | Meaning |
| --- | --- | --- |
| `X-Verification-Token` | protected reads, mutations | Short-lived token from `/identity/verify` |
| `X-Confirmation-Ref` | mutations | HMAC reference minted after the caller explicitly confirms |
| `X-Call-Id` | mutations | Binds the confirmation reference to this call |
| `X-Fault` | dev only | `timeout`, `error500`, `slow`, `slot_taken` |

## Identity token

`POST /identity/verify` returns a token signed by the backend. It encodes the
customer id and an expiry (15 minutes). It is required for every protected read and
mutation. Owned and signed by the backend; the agent only carries it.

## Confirmation reference

Minted by the agent process **after code (not the LLM) observes an explicit yes**.
Format: `base64url(payload).HMAC-SHA256`, payload `{call_id, action, exp}`, TTL 120s.
The MCP server verifies it before forwarding. If the backend also has
`CONFIRMATION_SECRET`, it should verify it again (defence in depth). A missing,
expired, replayed, or action-mismatched reference is `403`.

## Routes

### `GET /health`
`{"status":"ok"}`

### `GET /business`
Clinic profile: name, address, phone, timezone, hours (7 rows), services, policies.
Used by `get_business_info` for structured answers.

### `GET /services`
`{"services":[{id,name,duration_min,price_inr}]}`

### `GET /availability`
Query: `service_id`, `date_from=YYYY-MM-DD`, `date_to=YYYY-MM-DD` (optional; default
today → +7d, max 14d).
Response: `{"service_id":"...","slots":[{"slot_id":"<ISO datetime>","starts_at":"...","duration_min":30}]}`
`slot_id` is the exact ISO timestamp; the agent must only offer returned slots.

### `POST /identity/verify`
Body: `{"name":"Asha Rao","dob":"1987-04-12","phone":"9876543210"}`
Response: `{"verified":true,"customer_id":"...","customer_name":"Asha Rao","token":"..."}`
or `{"verified":false,"message":"..."}`. Mismatch is `200` with `verified=false` so the
agent can retry once; malformed input is `422`.

### `GET /appointments`
Header: `X-Verification-Token`. Returns the verified caller's **booked** appointments.
`{"appointments":[{appointment_id,service_id,service_name,starts_at,status}]}`

### `GET /appointments/{id}`
Header: `X-Verification-Token`. `200` with the appointment, `404` if it is not the
caller's (do not distinguish "missing" from "not yours").

### `POST /appointments` → `201`
Headers: verification token, confirmation ref (`action=book`), call id.
Body: `{"service_id","slot_id","idempotency_key"}`
`201` with the appointment; replay of the same key returns the same appointment with
`"replayed": true`. Slot unavailable → `409 {"detail":"That slot was just taken..."}`.
Invalid token → `401`; missing/invalid confirmation → `403`.

### `POST /appointments/{id}/reschedule` → `200`
Headers: verification token, confirmation ref (`action=reschedule`), call id.
Body: `{"new_slot_id","idempotency_key"}`. `409` on slot conflict.
The response's `starts_at` must equal `new_slot_id`.

### `POST /appointments/{id}/cancel` → `200`
Headers: verification token, confirmation ref (`action=cancel`), call id.
Body: `{"idempotency_key"}`. Idempotent; returns `status: "cancelled"`.

### `POST /handoffs` → `201`
Body: `{"call_id","reason","summary"}`. Reasons: `caller_request`,
`verification_failed`, `tool_failure`, `complex_request`.
Returns `{ticket_id,status:"open",created_at}`. The supervisor dashboard reads tickets
and joins the same LiveKit room with a supervisor token.

## Error semantics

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
| `verify_identity` | `POST /identity/verify` | Returns token |
| `list_appointments` | `GET /appointments` | Requires token |
| `get_appointment` | `GET /appointments/{id}` | Requires token |
| `book_appointment` | `POST /appointments` | Token + confirmation ref |
| `reschedule_appointment` | `POST /appointments/{id}/reschedule` | Token + ref |
| `cancel_appointment` | `POST /appointments/{id}/cancel` | Token + ref |
| `create_handoff_ticket` | `POST /handoffs` | Marks the call transferred |
| `search_knowledge` | Neon pgvector | Agent-owned KB, not the backend |

## Neon ownership

Backend (migration `0001_business.sql`): `patients`, `services`, `business_hours`,
`appointments`, `handoff_tickets`.

Agent (migration `0002_agent.sql`): `calls`, `turns`, `tool_events`, `kb_chunks`,
`prices`. The dashboard reads these through backend read endpoints; the agent writes
them directly.

## Frontend integration

- Mint room tokens server-side. The token must request dispatch:
  `RoomConfiguration(agents=[RoomAgentDispatch(agent_name="dental-agent")])`.
  Dev helper: `services/agent/scripts/mint_token.py`.
- Supervisor: mint a second token for the same room with `--identity supervisor`.
  The dashboard shows the open handoff ticket and joins the room.
- Agent events for the UI: `user_input_transcribed`, transcript items, and the
  `handoff_tickets` + `calls` rows. No custom socket is required.
