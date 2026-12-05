# Agent worker

LiveKit Agents 1.9.1 worker for Dentora Dental Clinic.

## Setup

Python 3.12 is recommended (3.14 works for the mock tests, but some native wheels
lag). From the repo root, Windows-native (activation optional):

```bat
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r Backend\requirements.txt
.venv\Scripts\python.exe -m pip install -e "services/agent[dev]"
copy .env.example .env
```

On macOS/Linux/Git Bash use `.venv/bin/python`, `cp`, and forward slashes. Both
the agent and the backend load the repo-root `.env`; `services/agent/agent/config.py`
resolves it from the file location, so the working directory no longer matters.

## Run

Apply the backend business schema first, then the agent pgvector tables, then seed.
The full ordered quickstart (including ingest) is in the root `README.md`; the
short version:

```bat
:: terminal 1 — business schema + demo data + backend on :8000
cd Backend
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe seed.py
..\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000

:: terminal 2 — from the repo root: agent schema, preflight, worker
.venv\Scripts\python.exe services\agent\scripts\apply_agent_schema.py
.venv\Scripts\python.exe services\agent\scripts\preflight.py
.venv\Scripts\python.exe services\agent\scripts\preflight.py --live
cd services\agent
..\..\.venv\Scripts\python.exe -m agent.main dev

:: terminal 3 — from the repo root: browser token
.venv\Scripts\python.exe services\agent\scripts\mint_token.py --identity caller
```

Keys required for live audio: `LIVEKIT_*`, `SARVAM_API_KEY`, `GOOGLE_API_KEY`.
`SARVAM_API_KEY` powers STT, TTS and the default conversation LLM; `GOOGLE_API_KEY`
is still required for the Google embeddings behind the existing Neon RAG index.
`DATABASE_URL` is shared with the backend; without it, RAG returns "not configured"
and metrics are skipped.

The optional mock still works offline: `make mock`, then set
`API_BASE_URL=http://127.0.0.1:8001` and `API_PREFIX=` (empty).

### Provider details

- **Sarvam LLM (default).** `LLM_PROVIDER=sarvam` builds
  `livekit.plugins.openai.LLM` against `SARVAM_LLM_BASE_URL`
  (`https://api.sarvam.ai/v1`) with the shared `SARVAM_API_KEY` and Bearer auth.
  The default `SARVAM_LLM_MODEL=sarvam-105b-conversations` is the 32K
  real-time voice model; set `SARVAM_LLM_MODEL=sarvam-105b` for the 128K
  reasoning model. Live verification covered streaming deltas, OpenAI-style tool
  calls (including `strict` schemas), tool results on the next turn, and
  `stream_options.include_usage`.
- **Gemini API mode (explicit override).** With `LLM_PROVIDER=google`, `build_llm`
  passes the loaded `GOOGLE_API_KEY` explicitly and sets `vertexai=False`, so it
  always uses the Gemini API even if `GOOGLE_GENAI_USE_VERTEXAI` is set in the shell.
- **Groq (explicit override).** `LLM_PROVIDER=groq` keeps the existing
  OpenAI-compatible `GROQ_*` settings.
- **Embeddings stay Google.** RAG always uses `gemini-embedding-001` so the
  existing Neon pgvector index remains valid; changing the LLM provider does not
  change embedding vectors.
- **Sarvam TTS.** `livekit-plugins-sarvam 1.9.1` sends `target_language_code` on the
  wire (the REST docs call it `language_code`); use the plugin argument as-is. The
  plugin supports both `bulbul:v4-flash` (default) and `bulbul:v3`, but the two
  share no speaker names. Not every account has v4-flash enabled; if the `--live`
  TTS probe fails, switch both settings to the verified v3 pair:
  `SARVAM_TTS_MODEL=bulbul:v3` and `SARVAM_TTS_SPEAKER=simran`, or run
  `python scripts/preflight.py --live --tts-model bulbul:v3 --tts-speaker simran`.
- **LiveKit dispatch.** `LIVEKIT_AGENT_NAME` must match the worker registration.
  `LIVEKIT_DEPLOYMENT` (optional) targets a specific LiveKit Cloud deployment;
  leave it empty for a single-deployment project. `mint_token.py` accepts
  `--agent-name` / `--deployment` overrides.
- **Repeat runs.** `mint_token.py` uses a unique `demo-<random>` room by default so
  stale dispatches do not accumulate. It preserves an explicit `--room`, and prints
  the chosen room to stderr (the JWT goes to stdout).

### Naturalness and turn timing

The worker follows Sarvam's LiveKit production starting points and the research
recorded in [`docs/NATURALNESS_EVIDENCE.md`](../../docs/NATURALNESS_EVIDENCE.md):

- **STT VAD** (server-side, `endpointing=vad`): 300 ms end-of-turn silence,
  80 ms minimum speech, 0.5 onset threshold, 300 ms prefix padding, and a
  clinic-vocabulary `prompt`. The 300 ms silence replaces Sarvam's 500 ms
  default so turns do not sit in avoidable dead air; the semantic turn detector
  still holds a turn when the caller's syntax is incomplete.
- **TTS prosody**: `pace=0.95`, 24 kHz linear16 output, 30-character first
  buffer, 150-character sentence chunks. `pace` is the only expressive knob
  `bulbul:v4-flash` honours (temperature is forced server-side; the expressive
  markup pipeline is not implemented by this plugin).
- **LLM**: `temperature=0.4` and a 512-token ceiling. The prompt still asks for
  one or two short sentences; the ceiling only bounds a runaway monologue.
- **Turn handling**: `DentalAgent` sets 0.22 s / 2.0 s endpointing, adaptive
  interruption (so "mm-hmm"/"right" backchannels do not stop the agent), and
  preemptive LLM generation with preemptive TTS off. These are per-agent
  overrides, so `main.py`'s `AgentSession` setup is unchanged.

The bounded TTS check (four requests, one short paragraph) is:

```bash
cd services/agent
python scripts/naturalness_probe.py
```

It retains the `pace=1.0` vs configured `SARVAM_TTS_PACE` WAV pair plus wide
0.75/1.25 calibration clips under `recordings/naturalness/`, and fails only if a
clip is silent or the calibration is not monotonic. The 0.05 production step is
near the provider's take-to-take timing noise, so the pair is listening evidence
and the wide anchors are the bounded statistical check. It never prints the API
key. Use `--output-dir` to choose where the WAVs and `manifest.json` land.

## Preflight

`scripts/preflight.py` is offline and deterministic by default. It validates the
selected LLM provider and credentials, LiveKit URL/credentials, TTS/embedding
configuration, a loopback backend (including `/api/health` database readiness),
the database's pgvector extension and `kb_chunks.embedding` dimension, and KB row
count. It never calls a hosted provider in this mode.

`--live` adds bounded, read-only probes: the configured Sarvam, Gemini or Groq
completion, Google embeddings (dimension checked), LiveKit `ListRooms`, and the
actual configured Sarvam TTS plugin synthesizing one short sentence. It creates
no rooms or dispatches. `--tts-model` overrides the TTS model for the probe only.

## Database

Apply the backend business schema with Alembic (owned by `Backend/`), then the
agent-owned tables separately:

```bash
cd Backend && python -m alembic upgrade head && cd ..
python services/agent/scripts/apply_agent_schema.py   # or:
psql "$DATABASE_URL" -f db/migrations/0002_agent.sql
```

`apply_agent_schema.py` runs `0002_agent.sql` (pgvector extension, `calls`,
`turns`, `tool_events`, `kb_chunks`, `prices`) via asyncpg and is idempotent, so it
works on Windows without `psql`. It prefers `DIRECT_DATABASE_URL` (the non-pooled
Neon URL the backend uses for Alembic) and falls back to `DATABASE_URL`.
`db/migrations/0001_business.sql` is a deprecated no-op; the backend's Alembic
chain is the source of truth.

## Knowledge base

```bash
cd services/agent
python scripts/ingest_kb.py --dry-run
python scripts/ingest_kb.py        # requires DATABASE_URL + GOOGLE_API_KEY
```

The ingested content is `kb/bright_smile.md`. Editing the KB is the intended way to
change policy/FAQ answers. Live clinic facts (hours, services, prices, slots) are
never answered from the KB; they come from the structured backend tools, and the
KB must not override them.

## Tests

```bash
cd services/agent
pip install pytest fastapi[standard]
python -m pytest tests -q
```

The tests run without LiveKit, provider keys, or Neon. They cover the mock
contract: identity, confirmation gating, single-use confirmation grants,
idempotent retries, slot races, cross-patient access, cancellation, rescheduling,
handoffs, and fault injection.

For a real end-to-end pass — LiveKit Cloud, Sarvam STT/LLM/TTS, the FastAPI
gateway, and Neon — run `tests/live_verification/driver.py` from the repository
root; see [the live verification README](tests/live_verification/README.md).
It covers the nine challenge scenarios (hours, out-of-KB refusal, protected
information, Hinglish, noise, barge-in, handoff, API timeout, slot race), writes
per-scenario audio and checks, makes paid provider calls, and deletes its
synthetic fixtures.

## Structure

```
agent/main.py          LiveKit worker + transcript event wiring
agent/agent.py         DentalAgent: disclosure, confirmation gate, agent tools
agent/workflow.py      Stage enum, CallState, affirmative/negative detection
agent/prompts.py       System prompt policy
agent/providers.py     Sarvam STT/TTS, Sarvam/Gemini/Groq LLM factories
agent/metrics.py       Best-effort Neon telemetry and cost estimate
agent/tools/mcp_server.py  MCP stdio server: REST tools + pgvector search
scripts/apply_agent_schema.py  Apply db/migrations/0002_agent.sql (pgvector)
scripts/ingest_kb.py   Chunk + embed + upsert
scripts/preflight.py   Offline config checks; --live for bounded provider probes
scripts/mint_token.py  Dev room token with agent dispatch (unique room by default)
tests/live_verification/  Live WebRTC scenario harness (paid providers; deletes fixtures)
```

## LiveKit Cloud deploy

The worker needs a long-running container (not Vercel). Free tier: 1,000 agent
minutes/month, 5 concurrent sessions, 1 deployment. Use the LiveKit CLI or a
Dockerfile; the agent registers as `dental-agent`.

## Known integration points

- MCP SDK 2.x is in use: the server class is `mcp.server.mcpserver.MCPServer`
  (FastMCP's new name). Pinned as `mcp>=2,<3`.
- The real backend serves the contract at `/api/agent` (see
  `Backend/app/api/agent.py`); `API_PREFIX` switches to the mock's root paths.
- Identity verifies name + DOB + phone. The backend's `patients.date_of_birth` is
  additive and nullable (`0005`); a NULL DOB fails closed with
  `handoff_required=true`. The public registration endpoint never fills or changes
  a DOB on an existing record, so legacy patients are onboarded by clinic staff
  (`PATCH /api/admin/patients/{id}/date-of-birth`, ADMIN JWT) and the agent hands
  off. `dob` is required by `verify_identity`.
- The backend's error envelope is `{"error":{"code","message","details"}}`; the MCP
  client extracts `message` and still accepts the mock's `{"detail":...}`.
- `sarvam.STTRealtime` / `sarvam.TTS` and `google.LLM` were constructed successfully
  against `livekit-plugins-sarvam 1.9.1` / `livekit-plugins-google 1.9.1`.
- The shutdown callback closes the LiveKit session and persists per-turn timing
  and provider usage. Staff analytics reads those measurements from Neon.
