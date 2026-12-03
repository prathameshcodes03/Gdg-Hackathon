# Bright Smile — Reliable AI Voice Agent

GDG on Campus VCET Mini Hackathon entry. A browser-based voice agent for a dental
clinic that books, reschedules, and cancels appointments through backend-verified
workflows, answers only from an approved knowledge base, and escalates to a human
with context.

**Deadline:** 4 Dec 2026, 10:30 AM IST.
**Branch:** `feat/ai-voice-agent-scaffold` — see `docs/IMPLEMENTATION_NOTES.md` for
what is built, what was verified, and what remains.

## Stack

| Layer | Choice |
| --- | --- |
| Transport | LiveKit Cloud rooms, browser WebRTC |
| Agent runtime | `livekit-agents==1.9.1` (Python) |
| Voice | Sarvam Saaras v4 streaming STT + Bulbul v4 Flash TTS (`enhi` voice) |
| LLM | Gemini 3.8 Flash free tier; Groq `gpt-oss-120b` fallback |
| Turn-taking | `inference.TurnDetector()` + adaptive barge-in |
| Knowledge | pgvector on Neon, strict refusal below threshold |
| Tools | MCP stdio server over the FastAPI contract |
| Database | Neon Postgres |
| Deploy | Agent on LiveKit Cloud; React on Vercel; FastAPI on a non-sleeping host |

## Layout

```
apps/web/              React TS client (owned by the UI teammates)
services/api/          Real FastAPI backend (owned by the backend teammate)
services/mock_api/     Contract-complete mock used until the real API lands
services/agent/        AI pipeline: LiveKit agent, MCP server, RAG, metrics
packages/shared/       Generated OpenAPI types
db/migrations/         0001 business schema, 0002 agent schema
docs/                  Architecture, contract, decisions
```

## Quickstart

```bash
cp .env.example .env          # fill in the keys you own

# 1. Mock backend
python -m venv .venv
. .venv/bin/activate            # MSYS2/Git Bash; .venv/Scripts/activate for standard Python
pip install "fastapi[standard]" uvicorn
uvicorn services.mock_api.app:app --port 8001 --reload

# 2. Agent worker (Python 3.12 recommended)
cd services/agent
pip install -e ".[dev]"
python -m agent.main dev

# 3. Frontend token (dev helper)
python services/agent/scripts/mint_token.py --room demo --identity caller
```

The agent connects to a LiveKit room and calls the backend only through its MCP
server. `API_BASE_URL` switches from the mock to the real FastAPI without code
changes.

## Safety invariants

- Identity is verified by the backend before any protected read or mutation; the
  verification token is short-lived and required by every mutation.
- Destructive actions require an explicit caller confirmation detected by code,
  not by the LLM, and a signed, single-use confirmation reference.
- The agent only claims success after the backend returns 2xx and the row is
  persisted. On timeout it performs an idempotency lookup and never claims.
- Answers come only from retrieved KB chunks; below-threshold questions are
  refused and escalated.

See `docs/ARCHITECTURE.md` and `docs/CONTRACT.md`.
