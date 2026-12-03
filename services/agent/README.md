# Agent worker

LiveKit Agents 1.9.1 worker for Bright Smile Dental.

## Setup

Python 3.12 is recommended (3.14 works for the mock tests, but some native wheels
lag). From the repo root:

```bash
python -m venv .venv
. .venv/bin/activate              # MSYS2/Git Bash; .venv/Scripts/activate for standard Python
pip install -e "services/agent[dev]"
pip install "fastapi[standard]" uvicorn
cp .env.example .env
```

## Run

```bash
# terminal 1 — mock backend
uvicorn services.mock_api.app:app --port 8001 --reload

# terminal 2 — agent worker
cd services/agent
python -m agent.main dev

# terminal 3 — browser token (paste into the LiveKit client)
python services/agent/scripts/mint_token.py --room demo --identity caller
```

Keys required for live audio: `LIVEKIT_*`, `SARVAM_API_KEY`, `GOOGLE_API_KEY`.
`DATABASE_URL` is optional; without it, RAG returns "not configured" and metrics are
skipped (the call still works).

## Database

Apply the agent schema to Neon (the backend teammate applies `0001_business.sql`):

```bash
psql "$DATABASE_URL" -f db/migrations/0002_agent.sql
```

## Knowledge base

```bash
cd services/agent
python scripts/ingest_kb.py --dry-run
python scripts/ingest_kb.py        # requires DATABASE_URL + GOOGLE_API_KEY
```

The ingested content is `kb/bright_smile.md`. Editing the KB is the intended way to
change FAQ answers; never put clinic facts in the prompt.

## Tests

```bash
cd services/agent
pip install pytest fastapi[standard]
python -m pytest tests -q
```

The tests run without LiveKit, provider keys, or Neon. They cover identity,
confirmation gating, idempotency, slot races, cross-patient access, cancellation,
rescheduling, handoffs, and fault injection.

## Structure

```
agent/main.py          LiveKit worker + transcript event wiring
agent/agent.py         DentalAgent: disclosure, confirmation gate, agent tools
agent/workflow.py      Stage enum, CallState, affirmative/negative detection
agent/prompts.py       System prompt policy
agent/providers.py     Sarvam STT/TTS, Gemini/Groq factories
agent/metrics.py       Best-effort Neon telemetry and cost estimate
agent/tools/mcp_server.py  MCP stdio server: REST tools + pgvector search
scripts/ingest_kb.py   Chunk + embed + upsert
scripts/mint_token.py  Dev room token with agent dispatch
```

## LiveKit Cloud deploy

The worker needs a long-running container (not Vercel). Free tier: 1,000 agent
minutes/month, 5 concurrent sessions, 1 deployment. Use the LiveKit CLI or a
Dockerfile; the agent registers as `dental-agent`.

## Known integration points

- MCP SDK 2.x is in use: the server class is `mcp.server.mcpserver.MCPServer`
  (FastMCP's new name). Pinned as `mcp>=2,<3`.
- `sarvam.STTRealtime` / `sarvam.TTS` and `google.LLM` were constructed successfully
  against `livekit-plugins-sarvam 1.9.1` / `livekit-plugins-google 1.9.1`.
- `ctx.add_shutdown_callback(agent.finalize)` accepts a no-arg coroutine, which
  matches `finalize` in LiveKit 1.9.1.
- Per-turn latency/token fields are schema-ready; wire them from LiveKit usage events
  once audio is live.
