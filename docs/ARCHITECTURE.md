# Architecture — Dentora Dental Clinic Voice Agent

Frozen 3 Dec 2026 for the GDG VCET Mini Hackathon. Submission deadline 5 Dec, 11:59 PM IST.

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
| Deploy | Agent on LiveKit Cloud (`ap-south`); React and FastAPI on Vercel | Agent workers need a long-running host; Vercel Functions host the API |

## Runtime

```
Browser (React + livekit-client)
   │  WebRTC audio
   ▼
LiveKit Cloud room ──dispatch──▶ Agent worker (Python 1.9.1; cloud `dental-agent`, local launcher default 2)
                                   ├─ Sarvam STT ─▶ Sarvam LLM ─▶ Sarvam TTS
                                   ├─ DentalAgent state + confirmation gate
                                   └─ MCPToolset (stdio, one per call)
                                        ├─ business tools ──HTTP──▶ FastAPI /api/agent ──▶ Neon (business)
                                        └─ search_knowledge ──pgvector──▶ Neon (agent)
```

One FastAPI process serves both browser and agent traffic. That makes its
in-process token bucket and TTL cache exact, so no Redis is needed; the two
agent workers share one LiveKit agent name and are described in
[RESILIENCE.md](RESILIENCE.md#3-topology).

Three process types, one contract:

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
6. On hangup, the worker saves turn timing and provider-reported usage to Neon.

## Safety invariants

1. **No unverified record access.** Every protected read and mutation needs a backend
   identity token. The token is minted only after **name + DOB + phone** match,
   using the indexed normalized phone/name keys and an exact DOB. Phone
   numbers compare on the canonical national number (a leading 0 and the
   +91 country code are stripped), so +91 123456789 and 123456789 match. A record whose DOB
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
   only an exact same-key retry may reuse the reference. The gate is also
   refreshed from the committed user turn in `on_user_turn_completed` and again
   inside `get_confirmation_ref`, so a late speech-to-text event cannot hide a
   confirmation. Preemptive LLM generation is disabled in the worker, because
   it could start the reference tool call before the final caller transcript
   reached the gate.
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
| End-of-turn detection | 300–500 ms | Semantic turn detector with a 220 ms minimum endpointing delay |
| STT final | ~200–400 ms | Sarvam `stream_type=fast`, 300 ms server silence threshold, clinic vocabulary hints |
| LLM TTFT | ~250–500 ms | Sarvam `sarvam-105b-conversations`; short context; tools described tightly |
| Tool call (when needed) | 50–800 ms | Direct clinic gateway requests and pooled Neon database connections |
| TTS TTFB | ~150–350 ms | Bulbul v4 Flash streams 24 kHz PCM starting at 30 characters |
| Network | ~100–200 ms | LiveKit Cloud nearest region |

## Cost model

Each call estimate uses Sarvam's reported audio duration, synthesized characters,
and LLM token usage. The Sarvam rates are ₹0.49/minute for Saaras v4,
₹0.002/character for Bulbul v4 Flash, and ₹10 uncached input, ₹0.25 cached input,
and ₹25 output per million conversation-model tokens. The conversation-model
rates are introductory through 2026. [Sarvam pricing](https://docs.sarvam.ai/api/getting-started/pricing)

Cost per resolved call divides the sum of measured call costs by the number of
measured calls with a backend-confirmed workflow. The estimate excludes
embeddings, infrastructure and taxes. Turn latency uses the LiveKit interval
from end of caller speech to first agent audio at the worker, before network
playout in the browser.

Regression tests exercise confirmation, identity, and fault handling without
paid speech calls. The recorded runs and measured latency are in
[challenge verification](CHALLENGE_VERIFICATION.md).

## Failure matrix

| Failure | Behaviour |
| --- | --- |
| Identity mismatch | One retry, then human handoff; no record access |
| Slot taken (409) | Fresh availability, offer alternatives, no retry of the same slot |
| Backend 5xx | "I couldn't confirm that", retry or human; no success claim |
| Timeout | Same as 5xx; an exact same-grant same-key retry replays safely |
| LLM provider throttled | `LLM_PROVIDER=google` or `groq` override; preflight check |
| Sarvam credit/rate limit | Preflight balance check; LLM/STT/TTS retry with backoff, then a booking-free spoken fallback and call end |
| LiveKit reconnect or call ends | Caller and staff UI surface the connection state, and existing handoff context remains in the queue |

## Resilience and operations

The full decision record, failure modes, benchmark, and knobs are in
[RESILIENCE.md](RESILIENCE.md). The architecture-relevant summary:

| Concern | Choice |
| --- | --- |
| Rate limits | In-process token bucket shared by all routes: auth 5/min/IP burst 10; agent 60/min per `X-Call-Id` plus 120/min/IP; staff 120/min per JWT subject; public reads 60/min/IP; `429` + `Retry-After` |
| Caching | In-process TTL cache: clinic/services/dentists 5 min, availability 10 s (invalidated after a committed booking/reschedule/cancel), analytics 30 s; KB query/embedding cache in Postgres 15 min (cleared on ingest); never identity, patients, appointments, handoffs, or tokens |
| Batching | `tool_events` 20 rows or 500 ms, bounded at 200 rows with drop-oldest; turns written once at call finalize; bookings, identity, and handoffs are never batched |
| Queueing | Bounded in-process telemetry buffer, fail-open; handoff creation is synchronous with three attempts (two retries) and a spoken phone fallback; no broker or outbox |
| Provider retries | LLM/STT/TTS: 2 retries (3 attempts), 0.5 s exponential backoff, ±25 % jitter, then a fixed "nothing was booked or changed" apology |
| Worker load | `run_workers.py` defaults to 2 workers under the same agent name; each admits 10 concurrent calls and each call holds at most 4 outbound provider/backend requests. That is ~20 concurrent calls, up to 80 outbound requests in a burst |
| Verification | `Backend/tests/test_rate_limiting.py`, `Backend/tests/test_cache.py`, `services/agent/tests/test_call_telemetry.py`, `test_provider_retries.py`, `test_worker_load_management.py`, `test_handoff_retries.py`, `test_kb_query_cache.py`, and `services/agent/tests/resilience/load_test.py` |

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
- Agent worker: Sarvam speech recognition, conversation and synthesis, semantic
  turn detection, adaptive interruption, fixed disclosure, a code-owned
  confirmation gate, and MCP tools over stdio. Gemini provides the KB embeddings.
- MCP server: business tools over REST, pgvector knowledge search, tool audit events,
  and backend-confirmed resolution marking.
- Browser caller and staff console: microphone and transcript over LiveKit,
  authenticated room tokens, staff handoff queue and takeover, and call history
  and analytics from Neon. The worker pauses its media when authenticated staff
  joins and records the transfer once. On hangup it persists each turn's text
  with its timing, so the staff call detail shows the conversation transcript.
  The staff console also lists booked slots from the same appointment table the
  voice agent writes (`GET /api/appointments`), so a booking committed during a
  call appears to the front desk; DOCTOR accounts are scoped to their own
  dentist profile.
- KB with approved clinic content and attributed MedQuAD sources, ingestion
  script, and LiveKit token helper.
- Contract-complete mock, kept for offline contract tests (identity/confirmation
  enforcement, idempotency, slot races, fault injection).

Anonymous `POST /api/patients` never enrolls or overwrites a DOB on an existing
record; legacy NULL-DOB patients fail voice verification closed until staff enroll
them through the ADMIN-only endpoint.
