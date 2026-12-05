# Architecture — Bright Smile Voice Agent

Frozen 3 Dec 2026 for the GDG VCET Mini Hackathon. Deadline 4 Dec, 10:30 IST.

## Constraints that shaped it

- ~21 hours, 3–4 people, UI and backend owned by teammates.
- ₹0 spend: only verified free credits (Sarvam ₹100, Gemini free tier, LiveKit Cloud free).
- Judges score conversation quality, task completion, cost, latency, reliability,
  integration flexibility, security, and workshop attendance.
- The critical failure is a **false booking confirmation**. Everything else is
  secondary to that invariant.

## Decisions

| Decision | Choice | Why |
| --- | --- | --- |
| Demo surface | Browser WebRTC | No SIP provisioning; transcript and handoff visible on screen |
| Transport | LiveKit Cloud | Rooms, dispatch, recording hooks, free tier |
| Orchestration | LiveKit Agents 1.9.1 | Barge-in, turn detection and MCP are native; avoids custom audio plumbing |
| Voice | Sarvam Saaras v4 + Bulbul v4 Flash | Official LiveKit plugin; code-mixed Hindi-English; verified ₹100 free credit |
| LLM | Sarvam `sarvam-105b-conversations`; Gemini 3.8 Flash / Groq `gpt-oss-120b` overrides | Same vendor as STT/TTS; OpenAI-compatible streaming + tool calls; one env var to swap |
| Turn-taking | `inference.TurnDetector()` | Multimodal end-of-turn model; fewer cut-offs than VAD-only |
| Agent control | Hybrid state machine + LLM | Code owns verification/confirmation gates; LLM owns language |
| Knowledge | pgvector on Neon, strict threshold | Grounded answers; explicit refusal below threshold |
| Tools | MCP stdio subprocess | Meets the MCP requirement; no extra hosting; decoupled from backend internals |
| Deploy | Agent on LiveKit Cloud; React on Vercel | Agent workers need a long-running host; Vercel is not an option |

## Runtime

```
Browser (React + @livekit/components-react)
   │  WebRTC audio
   ▼
LiveKit Cloud room ──dispatch──▶ Agent worker (Python 1.9.1)
                                   ├─ Sarvam STT ─▶ Sarvam LLM ─▶ Sarvam TTS
                                   ├─ DentalAgent state + confirmation gate
                                   └─ MCPToolset (stdio)
                                        ├─ business tools ──HTTP──▶ FastAPI /api/agent ──▶ Neon (business)
                                        └─ search_knowledge ──pgvector──▶ Neon (agent)
```

Three processes, one contract:

1. **React client** — owns room audio UI, transcript, supervisor view, metrics dashboard.
2. **FastAPI backend** — owns patients, appointments, services, hours, handoff tickets.
3. **Agent worker** — owns the conversation, calls, turns, tool audit, KB, cost model.

The agent never imports backend code. The only boundary is the HTTP contract in
`docs/CONTRACT.md`, wrapped by the MCP server.

## Call lifecycle

1. Caller joins a LiveKit room; the token requests dispatch of `dental-agent`.
2. Agent speaks a fixed disclosure (`session.say`), then opens with the LLM.
3. `user_input_transcribed` (final) feeds `CallState.note_transcript`.
4. FAQ → `search_knowledge`; booking → `verify_identity` → `get_availability` →
   `prepare_action` → caller says yes → `get_confirmation_ref` → MCP mutation.
5. Mutation success updates `calls.resolved`; failures never produce a success claim.
6. On hangup, `finish_call` stamps the outcome and sums per-turn cost.

## Safety invariants

1. **No unverified record access.** Every protected read and mutation needs a backend
   identity token. The token is minted only after **name + DOB + phone** match,
   using the indexed normalized phone/name keys and an exact DOB. A record whose DOB
   is not on file (created before the additive `0005` migration) or an ambiguous
   match fails closed and is handed to a human; no DOB is ever fabricated.
   The anonymous public registration endpoint may set a DOB only on a **new**
   record; it never assigns or overwrites a DOB on an existing name + phone.
   Legacy NULL-DOB records are enrolled by authenticated staff (ADMIN, fill-only).
2. **No LLM-owned confirmation.** `prepare_action` arms the exact operation and
   target (patient id + service/slot or appointment/new slot); the transcript
   handler (code) flips `confirmed` only on an affirmative utterance; only then can
   `get_confirmation_ref` mint a signed HMAC bound to that patient/action/target
   and a unique `jti` grant id. A new action needs a new confirmation (new grant);
   only an exact same-key retry may reuse the reference.
3. **No unconfirmed mutation.** The MCP server verifies the reference, exact
   target, and grant id before calling the backend; the backend gateway verifies
   it again and binds `patient_id` to the identity token; the mock also verifies
   it. A fabricated "yes" or a reference reused for another target/patient fails
   closed.
4. **No success without persistence.** The prompt forbids claiming success unless the
   tool returns `ok = true`. Timeouts return an error, not a success shape.
5. **No ungrounded answers.** FAQ answers come only from retrieved chunks above the
   threshold; otherwise the agent refuses and offers a human.
6. **No cross-patient disclosure.** `get_appointment` and `list_appointments` are scoped
   to the token; another patient's id returns 404, not 403, to avoid existence leaks.
7. **Idempotency.** Every mutation carries a client key *and*, for agent mutations,
   a single-use signed grant id. The grant is persisted in the same transaction as
   the write (`confirmation_grants`, migration `0006`), so an issued confirmation
   authorizes at most one committed mutation across retries, concurrent requests,
   and process restarts. An exact same-key retry replays the original result; a
   changed key or a stale reschedule is `409` and never duplicates or reverses a
   write. Production refuses the known default `CONFIRMATION_SECRET`.

## Latency budget (P95 end-of-turn → first audio ≤ 2.0s)

| Stage | Target | Mitigation |
| --- | --- | --- |
| End-of-turn detection | 300–500 ms | Multimodal turn detector |
| STT final | ~200–400 ms | Sarvam `stream_type=fast`, 500 ms windows |
| LLM TTFT | ~250–500 ms | Sarvam `sarvam-105b-conversations`; short context; tools described tightly |
| Tool call (when needed) | 50–800 ms | Local mock or same-region API; filler phrase above 600 ms |
| TTS TTFB | ~150–350 ms | Bulbul v4 Flash streaming |
| Network | ~100–200 ms | LiveKit Cloud nearest region |

## Cost model

`cost_inr` per turn = STT minutes × ₹0.49 + TTS chars × ₹0.002 + tokens × LLM rate.
The metrics constants currently use the Gemini token rates; update them when the
Sarvam LLM price is fixed.
`cost_per_resolved_call` = Σ call cost ÷ calls where `resolved = true`
(backend-confirmed workflow, no transfer). A secondary inclusive number is reported
separately so the definition is transparent.

Free-credit guardrails: text-mode tests for logic, ~8 audio calls total, terse agent
turns, and a pre-demo check of the Sarvam balance.

## Failure matrix

| Failure | Behaviour |
| --- | --- |
| Identity mismatch | One retry, then human handoff; no record access |
| Slot taken (409) | Fresh availability, offer alternatives, no retry of the same slot |
| Backend 5xx | "I couldn't confirm that", retry or human; no success claim |
| Timeout | Same as 5xx; an exact same-grant same-key retry replays safely |
| LLM provider throttled | `LLM_PROVIDER=google` or `groq` override; preflight check |
| Sarvam credit/rate limit | Preflight balance check; reduce audio calls; text demo as last resort |
| LiveKit integration blocked | 3-hour checkpoint; simplify to the Sarvam plugin path |

## Status

Implemented:

- Real FastAPI backend (business schema, JWT/legacy auth, deterministic availability,
  booking/reschedule/cancel with read-back verification) and an `/api/agent` gateway
  that adapts the voice-agent contract onto the backend's schemas and services.
- Agent gateway verifies the signed identity token (name + DOB + phone) and the
  exact-target confirmation reference, then calls the backend services, so audit,
  idempotency, and the no-overlap constraint still hold. The signed grant id is
  persisted in `confirmation_grants` in the mutation transaction, making each
  caller confirmation single-use. Handoff tickets are an additive backend table
  (`0004`); patient DOB and normalized identity keys are additive nullable columns
  (`0005`); confirmation grants are an additive table (`0006`).
- Neon migrations for both schemas, including pgvector and HNSW.
- Agent worker: Sarvam STT/TTS + Sarvam LLM wiring (Gemini/Groq overrides),
  semantic turn detection, fixed disclosure, code-owned confirmation gate, MCP
  stdio toolset.
- MCP server: business tools over REST, pgvector knowledge search, tool audit events,
  resolved/transferred marking.
- KB (approved clinic content), ingestion script, LiveKit token helper.
- Contract-complete mock, kept for offline contract tests (identity/confirmation
  enforcement, idempotency, slot races, fault injection).

Verified on the dev machine (Python 3.13, `livekit-agents 1.9.1`): Sarvam STT/TTS,
Sarvam/Google/Groq LLM constructors, `AgentSession` with `inference.TurnDetector()`, all 11
MCP tools register, a signed-confirmation booking succeeds end-to-end over MCP
against the mock, a forged or wrong-target reference is rejected, changed-key and
stale-grant replays are rejected, and the focused suites pass (full agent suite:
44 passed, 0 skipped against real PostgreSQL with pgvector; 125 backend tests).
Anonymous `POST /api/patients` never enrolls or overwrites a DOB on an existing
record; legacy NULL-DOB patients fail voice verification closed until staff enroll
them through the ADMIN-only endpoint.

Next, in build order:

1. Verify the LiveKit hello-world audio with Sarvam keys (3-hour checkpoint).
2. Run the gateway against a seeded Neon database (`make backend`, `make preflight`).
3. Wire per-turn timings/tokens from LiveKit usage events into `turns`.
4. Text-mode scenario runner over the real LLM; 3 audio smoke calls.
5. Demo recording, cost report, README/architecture writeup.
