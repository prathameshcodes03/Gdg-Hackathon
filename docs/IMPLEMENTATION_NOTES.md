# Implementation notes — AI voice pipeline scaffold

- **Branch:** `feat/ai-voice-agent-scaffold`
- **Date:** 3 Dec 2026
- **Owner:** AI pipeline / agentic workstream (Sahil)
- **Status:** scaffold complete; live audio path pending provider keys

This branch contains everything the AI pipeline needs before real keys exist: the
agent worker, the code-owned safety gates, the MCP tool boundary, the pgvector
knowledge base, telemetry, and a contract-complete mock backend that the real
FastAPI can replace without changing agent code.

## What is in the branch

| Path | Purpose |
| --- | --- |
| `apps/web/README.md` | Integration requirements for the UI teammates |
| `services/api/README.md` | Requirements for the backend teammate |
| `services/mock_api/app.py` | Executable contract: identity, booking, reschedule, cancel, handoff, idempotency, fault injection |
| `services/agent/agent/main.py` | LiveKit worker; Sarvam + Gemini + semantic turn detection; transcript event wiring |
| `services/agent/agent/agent.py` | `DentalAgent`; fixed disclosure; code-owned confirmation gate |
| `services/agent/agent/workflow.py` | Stage machine, `CallState`, affirmative/negative/human detection |
| `services/agent/agent/prompts.py` | System prompt policy: grounding, identity, confirmation, recovery, privacy |
| `services/agent/agent/providers.py` | One place to swap Sarvam STT/TTS and Gemini/Groq |
| `services/agent/agent/confirmation.py` | Signed, single-use confirmation references (HMAC) |
| `services/agent/agent/metrics.py` | Fail-open Neon telemetry, per-turn cost estimate |
| `services/agent/agent/tools/mcp_server.py` | MCP stdio server: 11 tools, pgvector search, audit events |
| `services/agent/kb/bright_smile.md` | Approved clinic knowledge base |
| `services/agent/scripts/ingest_kb.py` | Chunk, embed, upsert into `kb_chunks` |
| `services/agent/scripts/mint_token.py` | Room token with agent dispatch |
| `services/agent/scripts/preflight.py` | Key, backend, Gemini, and Neon checks |
| `services/agent/tests/test_mock_api.py` | 10 contract/safety tests |
| `services/agent/tests/scenarios.yaml` | 12 simulated-caller scenarios for the text harness |
| `db/migrations/0001_business.sql` | Business schema + seed (backend-owned) |
| `db/migrations/0002_agent.sql` | Agent schema: calls, turns, tool events, KB, prices |
| `docs/ARCHITECTURE.md` | Frozen decisions, runtime, safety invariants, latency/cost model |
| `docs/CONTRACT.md` | HTTP contract, tokens, error semantics, MCP tools, ownership |

## Verification performed

Environment: Python 3.13 (standard Windows build), `livekit-agents 1.9.1`,
`livekit-plugins-sarvam 1.9.1`, `mcp 2.3.0`.

| Check | Result |
| --- | --- |
| `python -m py_compile` over all Python files | pass |
| `pytest tests -q` | **10 passed** |
| `sarvam.STTRealtime`, `sarvam.TTS`, `google.LLM` constructors | pass |
| `AgentSession` with `TurnHandlingOptions(turn_detection=inference.TurnDetector())` | pass |
| `DentalAgent` construction | pass; 3 tool entries (MCP toolset + 2 gate tools) |
| MCP tool registration | 11 tools |
| MCP stdio end-to-end against the mock | `/business` 200, identity verified, 128 slots, booking 201 |
| Forged confirmation reference | rejected before reaching the backend |
| `ctx.add_shutdown_callback` / `session.say` / transcript event fields | signatures match 1.9.1 |

Commands used:

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install -e "services/agent[dev]"
cd services/agent && ../../.venv/Scripts/python.exe -m pytest tests -q
```

## Decisions and deviations

1. **MCP SDK 2.x.** The installed SDK renames `FastMCP` to
   `mcp.server.mcpserver.MCPServer`. The server was adapted and the dependency is
   pinned as `mcp>=2,<3`.
2. **Python 3.13 for wheels.** The machine's default `python` is MSYS2 3.14, which
   forced source builds for native dependencies. The venv uses the standard Windows
   Python 3.13; the package still declares `>=3.11,<3.15`.
3. **Sarvam `mode="codemix"`.** The plugin accepts `transcribe`, `codemix`, and
   `translate`; `codemix` is now the default for Hindi-English input. Replies remain
   English (`simran_en_customer`), per the frozen decision.
4. **Mock owns the contract first.** The backend teammate has nothing yet, so the
   mock is the source of truth and `API_BASE_URL` switches to the real FastAPI later.
5. **Confirmation is code-owned.** The LLM can call `prepare_action`; only the final
   transcript handler (code) can mark `confirmed`; only then can
   `get_confirmation_ref` mint an HMAC bound to `call_id + action + expiry`. The MCP
   server verifies it before any mutation, and the mock verifies it again.
6. **Fail-open telemetry.** Metrics and RAG never take down a live call; they log and
   degrade to "not configured".
7. **No cross-patient disclosure.** Other patients' appointments return `404`, not
   `403`, so existence is not leaked.

## Not verified yet

- Live audio with Sarvam/LiveKit (requires keys and a LiveKit project).
- The real FastAPI backend (requires the teammate's implementation).
- The LLM-driven text scenario runner (scenario definitions exist; the runner is
  next).
- Per-turn token/latency capture from LiveKit usage events (schema is ready).
- LiveKit Cloud deployment of the worker.

## Runbook

```bash
cp .env.example .env                 # fill LiveKit, Sarvam, Google, Neon
psql "$DATABASE_URL" -f db/migrations/0002_agent.sql

uvicorn services.mock_api.app:app --port 8001 --reload

cd services/agent
python scripts/ingest_kb.py
python scripts/preflight.py
python -m agent.main dev

python scripts/mint_token.py --room demo --identity caller
```

## Secrets and data handling

- No secrets are committed. `.env` and `.venv` are gitignored; only
  `.env.example` is tracked.
- Tool audit events mask dates of birth and all but the last four phone digits.
- Calls, turns, and tool events are in Neon; audio is captured client-side for the
  demo. `DELETE /calls/{id}` exists via `delete_call`; retention is 7 days.
- The agent discloses AI use and recording on every call.

## Next steps (in order)

1. Create the four accounts/keys; run `preflight.py`.
2. Verify the 3-hour audio checkpoint with the Sarvam plugin.
3. Build the text-mode LLM scenario runner over `scenarios.yaml`.
4. Wire per-turn latency/token usage into `turns`.
5. Swap the mock for the real FastAPI and re-run the contract tests.
6. Record the demo and write the cost report.
