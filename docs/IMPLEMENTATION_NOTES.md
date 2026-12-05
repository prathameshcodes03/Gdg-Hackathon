# Implementation notes — AI voice pipeline + real backend

- **Branch:** `feat/ai-voice-agent-scaffold`
- **Date:** 4 Dec 2026; deployment and verification updated 5 Dec 2026
- **Owner:** AI pipeline / agentic workstream (Sahil)
- **Status:** agent pipeline integrated with the real FastAPI backend; live audio
  still needs provider keys

The feature branch now contains the agent worker, the code-owned safety gates, the
MCP tool boundary, the pgvector knowledge base, telemetry, the collaborator's real
FastAPI backend (`Backend/`), and an `/api/agent` gateway that adapts the contract
to the backend's actual schemas.

## What is in the branch

| Path | Purpose |
| --- | --- |
| `Backend/` | Real FastAPI backend: business schema, auth, deterministic availability, booking/reschedule/cancel, Alembic migrations, tests |
| `Backend/app/api/agent.py` | Agent gateway: identity token, confirmation verification, contract-shaped reads/mutations, handoffs |
| `Backend/app/models/handoff_ticket.py` | Additive `handoff_tickets` table |
| `Backend/migrations/versions/0004_agent_handoff_tickets.py` | Alembic migration for handoffs |
| `Backend/migrations/versions/0005_patient_identity_dob.py` | Additive nullable DOB + normalized identity lookup columns/index |
| `Backend/app/models/confirmation_grant.py` | Single-use signed confirmation grant (`jti`) persisted with each agent mutation |
| `Backend/migrations/versions/0006_confirmation_grants.py` | Additive `confirmation_grants` table |
| `apps/web/README.md` | Integration requirements for the UI teammates |
| `services/mock_api/app.py` | Optional offline contract fixture (same shapes) |
| `services/agent/agent/main.py` | LiveKit worker; Sarvam STT/LLM/TTS + semantic turn detection; transcript event wiring |
| `services/agent/agent/agent.py` | `DentalAgent`; fixed disclosure; code-owned confirmation gate |
| `services/agent/agent/workflow.py` | Stage machine, `CallState`, affirmative/negative/human detection |
| `services/agent/agent/prompts.py` | System prompt policy: grounding, identity, confirmation, recovery, privacy |
| `services/agent/agent/providers.py` | One place to swap Sarvam STT/TTS and Sarvam/Gemini/Groq LLM |
| `services/agent/agent/confirmation.py` | Signed, single-use confirmation references (HMAC) |
| `services/agent/agent/metrics.py` | Fail-open Neon telemetry, per-turn cost estimate |
| `services/agent/agent/tools/mcp_server.py` | MCP stdio server: 11 tools, pgvector search, audit events |
| `services/agent/kb/bright_smile.md` | Approved clinic knowledge base |
| `services/agent/scripts/ingest_kb.py` | Chunk, embed, upsert into `kb_chunks` |
| `services/agent/scripts/mint_token.py` | Room token with agent dispatch |
| `services/agent/scripts/preflight.py` | Key, backend gateway, Sarvam/Gemini/Groq, and Neon checks |
| `services/agent/tests/test_mock_api.py` | 14 contract/safety tests |
| `services/agent/tests/scenarios.yaml` | 12 simulated-caller scenarios for the text harness |
| `db/migrations/0002_agent.sql` | Agent schema: calls, turns, tool events, KB, prices |
| `db/migrations/0001_business.sql` | Deprecated no-op; backend Alembic owns the business schema |
| `docs/ARCHITECTURE.md` | Frozen decisions, runtime, safety invariants, latency/cost model |
| `docs/CONTRACT.md` | HTTP contract, tokens, error semantics, MCP tools, ownership |

## Integration choices

1. **The backend is the source of truth for business data.** The gateway calls the
   backend's own services rather than re-implementing booking. The PostgreSQL
   exclusion constraint, read-back verification, audit rows, and idempotency all
   still apply.
2. **The gateway adapts, the agent contract stays.** Contract payload shapes, the
   `X-Verification-Token`/`X-Confirmation-Ref`/`X-Call-Id` headers, and the MCP tool
   names are unchanged. Paths are mounted under `/api/agent`.
3. **Identity is name + DOB + phone.** Migration `0005` adds a nullable
   `patients.date_of_birth` plus indexed `phone_normalized` / `name_normalized`
   columns, backfilled from existing rows. The gateway matches the normalized
   phone + normalized name + exact DOB without scanning the table. Records created
   before `0005` (or by an old client without a DOB) keep NULL and fail closed with
   `handoff_required=true`; no DOB is invented. Old `POST /api/patients` calls still
   work. Anonymous creation may set a DOB only for a genuinely new record; it never
   assigns or overwrites the DOB of an existing name + phone, because that would
   let anyone claim an existing identity and pass voice verification. Legacy
   NULL-DOB records are enrolled by authenticated staff through the fill-only
   `PATCH /api/admin/patients/{id}/date-of-birth` (ADMIN JWT, `409` on a differing
   existing DOB).
4. **Confirmation is verified twice and bound to the exact target and a grant id.**
   The MCP server verifies the HMAC, action, exact target, and signed `jti` before
   forwarding; the gateway verifies them again, binds `patient_id` to the identity
   token, and uses the shared `CONFIRMATION_SECRET`. A reference for one
   slot/appointment/patient cannot authorize another. The `jti` is persisted in
   `confirmation_grants` inside the mutation transaction, so one caller confirmation
   authorizes at most one committed write: an exact same-key retry replays, a changed
   key or stale replay is `409`, and a new operation requires a new confirmation.
   Production refuses to boot with the known `dev-change-me` default, so the agent
   and backend must share a strong secret outside development.
5. **Service/slot adaptation.** Backend service ids are integers exposed as strings.
   The gateway unions per-day, per-dentist availability into the contract's date
   window, deduplicates equal times, and lets the backend auto-assign an eligible
   dentist on booking.
6. **Reschedule/cancel retry semantics.** All three agent mutations now persist the
   client key and the signed grant id in the same transaction as the write. An exact
   same-grant same-key retry returns the original response; changing the key, or
   replaying a stale reschedule after a newer one, is rejected with `409` and never
   mutates again. A fresh confirmation for an already-cancelled appointment returns
   the same final state without a second audit row.
7. **Handoffs and identity are additive.** `handoff_tickets` is a new backend table
   + Alembic migration (`0004`); `patients.date_of_birth` and the normalized lookup
   keys are additive nullable columns (`0005`). No existing business column changed.
8. **Deprecated business draft.** `db/migrations/0001_business.sql` is now a no-op.
   Applying the old draft would create incompatible column types next to the real
   Alembic schema.
9. **Shared configuration.** The backend loads `Backend/.env` then the repo-root
   `.env` (root wins), so the agent and backend share `DATABASE_URL` and
   `CONFIRMATION_SECRET`. Environment variables always override dotenv files.
10. **DB URL normalization.** Root `.env` keeps `postgresql://`; the backend maps it
    to `postgresql+psycopg://`, and the agent maps any `+psycopg` URL back for
    asyncpg.

## Verification performed

Environment: Python 3.13 (Windows venv), `livekit-agents 1.9.1`, `mcp 2.x`,
FastAPI/SQLAlchemy/Pydantic from `Backend/requirements.txt`.

| Check | Result |
| --- | --- |
| `python -m py_compile` over changed Python files | pass |
| Full agent suite (`python -m pytest tests -q`, real PostgreSQL + MCP stdio, `INGEST_TEST_DATABASE_URL` set) | 44 passed, 0 skipped |
| Mock contract tests (`python -m pytest tests/test_mock_api.py -q`) | 14 passed |
| Real-backend integration (`python -m pytest tests/test_real_backend_integration.py -q`, disposable PostgreSQL + real FastAPI) | 16 passed |
| MCP stdio confirmation flow (real subprocess + real backend) | 1 passed |
| Full backend pytest suite (isolated PostgreSQL + pgvector) | 125 passed |
| Single-use grant regressions (`tests/test_agent_confirmation_grants.py`) | 3 passed: changed-key booking replay after cancellation, stale reschedule after a newer one, concurrent same-grant retry |
| Migration `0005` upgrade on a DB with a pre-existing patient | DOB stays NULL, phone/name normalized keys backfilled, `ix_patients_identity_lookup` created |
| Migration `0005` downgrade to `0004` | columns and index removed cleanly |
| Migration `0006` upgrade/downgrade (`test_alembic_migration`) | `confirmation_grants` created with a unique `confirmation_id`; clean downgrade to base |

The integration tests cover: name + DOB + phone verify; wrong/missing DOB rejection;
legacy NULL-DOB fail-closed with anonymous DOB enrollment ignored; staff DOB
enrollment recovering a legacy record; existing-DOB immutability through the public
endpoint; genuinely new enrollment; ambiguous-record fail-closed; indexed
lookup; exact-target and cross-patient confirmation rejection; same-grant same-key
idempotent replay without duplicate writes; changed-key and stale-grant rejection
after cancellation or a newer reschedule; concurrent same-grant retries committing
once; gateway HMAC missing/wrong-action/wrong-target/wrong-patient/expired
rejection; production rejection of the known confirmation secret; real
persistence/read-back through the gateway.

No LiveKit/Sarvam/Gemini/Neon credentials were available, so live audio, live LLM
calls, and a hosted Neon run were not exercised here. The separate MCP stdio test
owned by another workstream must pass `dob`, `patient_id`, and the exact target to
`prepare_action` under the updated contract.

## Configuration for live AI inference

With the default `LLM_PROVIDER=sarvam`, `SARVAM_API_KEY` powers live STT, TTS and
LLM inference. `GOOGLE_API_KEY` is still required for the Google embeddings behind
the existing Neon RAG index (`gemini-embedding-001`), and for the explicit
`LLM_PROVIDER=google` override. `LLM_PROVIDER=groq` uses `GROQ_API_KEY` instead.
Everything else is either already wired with development defaults (`API_BASE_URL`,
`API_PREFIX`, `CONFIRMATION_SECRET`, `JWT_SECRET_KEY`, model names) or belongs to
transport/voice (`LIVEKIT_*`) and the shared Neon database (`DATABASE_URL`). No
secret is committed; `.env` remains gitignored.

## Runbook

```bash
cp .env.example .env                 # set DATABASE_URL, LiveKit, Sarvam, Google
pip install -r Backend/requirements.txt
pip install -e "services/agent[dev]"

# Backend: business schema + gateway
cd Backend && python -m alembic upgrade head && python seed.py && cd ..
make backend                          # :8000

# Agent-owned tables + KB
psql "$DATABASE_URL" -f db/migrations/0002_agent.sql
cd services/agent && python scripts/ingest_kb.py

python scripts/preflight.py
python -m agent.main dev
python scripts/mint_token.py --room demo --identity caller
```

Offline contract checks need no backend:

```bash
cd services/agent && python -m pytest tests -q
```

## Secrets and data handling

- No secrets are committed. `.env` and `.venv` are gitignored; only
  `.env.example` files are tracked.
- Tool audit events mask the date of birth and all but the last four phone digits.
  Raw transcript text is never written to application logs. The identity response
  never echoes the DOB.
- Identity failure messages never reveal which field failed; other patients'
  appointments return `404`, not `403`.
- Calls, turns, and tool events are in Neon; audio is captured client-side for the
  demo. Retention is 7 days.
- The agent discloses AI use and recording on every call.

## Next steps (in order)

1. Set `GOOGLE_API_KEY` (and transport keys) and run `preflight.py`.
2. Run the gateway against a seeded Neon database and exercise
   identity → availability → book → reschedule → cancel.
3. Verify the 3-hour audio checkpoint with the Sarvam plugin.
4. Build the text-mode LLM scenario runner over `scenarios.yaml`.
5. Wire per-turn latency/token usage into `turns`.
6. Record the demo and write the cost report.
