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
| LLM | Gemini 3.8 Flash; Groq `gpt-oss-120b` fallback | Free tier with tool calling; one env var to swap |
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
                                   ├─ Sarvam STT ─▶ Gemini ─▶ Sarvam TTS
                                   ├─ DentalAgent state + confirmation gate
                                   └─ MCPToolset (stdio)
                                        ├─ business tools ──HTTP──▶ FastAPI ──▶ Neon (business)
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
   identity token. The token is minted only after name + DOB + phone match.
2. **No LLM-owned confirmation.** `prepare_action` arms the action; the transcript
   handler (code) flips `confirmed` only on an affirmative utterance; only then can
   `get_confirmation_ref` mint a signed, single-use, action-bound HMAC.
3. **No unconfirmed mutation.** The MCP server verifies the reference before calling
   the backend; the mock also verifies it. A fabricated "yes" fails closed.
4. **No success without persistence.** The prompt forbids claiming success unless the
   tool returns `ok = true`. Timeouts return an error, not a success shape.
5. **No ungrounded answers.** FAQ answers come only from retrieved chunks above the
   threshold; otherwise the agent refuses and offers a human.
6. **No cross-patient disclosure.** `get_appointment` and `list_appointments` are scoped
   to the token; another patient's id returns 404, not 403, to avoid existence leaks.
7. **Idempotency.** Every mutation carries a key; retries return the original result.

## Latency budget (P95 end-of-turn → first audio ≤ 2.0s)

| Stage | Target | Mitigation |
| --- | --- | --- |
| End-of-turn detection | 300–500 ms | Multimodal turn detector |
| STT final | ~200–400 ms | Sarvam `stream_type=fast`, 500 ms windows |
| LLM TTFT | ~250–500 ms | Gemini Flash; short context; tools described tightly |
| Tool call (when needed) | 50–800 ms | Local mock or same-region API; filler phrase above 600 ms |
| TTS TTFB | ~150–350 ms | Bulbul v4 Flash streaming |
| Network | ~100–200 ms | LiveKit Cloud nearest region |

## Cost model

`cost_inr` per turn = STT minutes × ₹0.49 + TTS chars × ₹0.002 + tokens × Gemini rate.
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
| Timeout | Same as 5xx; idempotency key makes retry safe |
| Gemini throttled | `LLM_PROVIDER=groq` fallback; preflight check |
| Sarvam credit/rate limit | Preflight balance check; reduce audio calls; text demo as last resort |
| LiveKit integration blocked | 3-hour checkpoint; simplify to the Sarvam plugin path |

## Status

Implemented in this scaffold:

- Contract-complete mock backend with identity/confirmation token enforcement,
  idempotency, slot races, and fault injection.
- Neon migrations for both schemas, including pgvector and HNSW.
- Agent worker: Sarvam/Gemini wiring, semantic turn detection, fixed disclosure,
  code-owned confirmation gate, MCP stdio toolset.
- MCP server: business tools over REST, pgvector knowledge search, tool audit events,
  resolved/transferred marking.
- KB (approved clinic content), ingestion script, LiveKit token helper.
- Contract tests for the safety invariants (run without keys).

Verified on the dev machine (Python 3.13, `livekit-agents 1.9.1`): Sarvam STT/TTS
and Google LLM constructors, `AgentSession` with `inference.TurnDetector()`, all 11
MCP tools register, a signed-confirmation booking succeeds end-to-end over MCP
against the mock, a forged reference is rejected, and 10 contract tests pass.

Next, in build order:

1. Verify the LiveKit hello-world audio with Sarvam keys (3-hour checkpoint).
2. Swap the mock for the real FastAPI as it lands; keep `API_BASE_URL` as the switch.
3. Wire per-turn timings/tokens from LiveKit usage events into `turns`.
4. Text-mode scenario runner over the real LLM; 3 audio smoke calls.
5. Demo recording, cost report, README/architecture writeup.
