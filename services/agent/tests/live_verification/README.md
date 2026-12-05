# Live scenario verification

A real end-to-end harness for the challenge scenarios. It boots the FastAPI
backend, registers a LiveKit worker, synthesizes synthetic caller speech with
the same Sarvam TTS stack the agent uses, joins the room over WebRTC, captures
the agent's audio, reads the database back, and writes a pass/fail check for
every scenario.

Run it from the repository root so the harness can locate `Backend/` and
`services/agent/`:

```bat
.venv\Scripts\python.exe services\agent\tests\live_verification\driver.py --lanes 3
```

Use `--scenarios` for a subset, for example:

```bat
.venv\Scripts\python.exe services\agent\tests\live_verification\driver.py --scenarios timeout slot_race --lanes 2
```

Scenarios: `hours`, `unsupported`, `protected`, `hinglish`, `noise`, `barge`,
`handoff`, `timeout`, `slot_race`.

Requirements:

- The repository `.env` with `DATABASE_URL`, `LIVEKIT_*`, `SARVAM_API_KEY`, and
  `GOOGLE_API_KEY`. The harness never reads or prints `.env`; the application's
  `Settings` object loads normal configuration.
- A migrated and seeded Neon database, and the KB ingested.
- The Python venv with `services/agent[dev]` and `Backend/requirements.txt`.
- Network access to LiveKit Cloud, Sarvam, and Gemini.

It makes real provider calls and costs real credit (single-digit rupees per
scenario). Every fixture is synthetic and is deleted afterwards; the harness
only removes rows whose ids it created. Evidence is written next to the script:
`evidence/EVIDENCE.md`, `evidence/evidence.json`, `run.log`, and captured WAVs
under `audio/`. The committed 2026-12-05 results are in
[`evidence/headless/`](../../../../evidence/headless/).

The timeout scenario uses a fault proxy that drops the first
`POST /api/agent/appointments` for 7 s and returns 504. The slot-race scenario
watches the worker for the armed slot, books it with a second synthetic patient,
and checks that the agent receives 409, offers a different slot, and books it
only after a new confirmation. The barge scenario measures audible agent audio
after the caller's onset, not just VAD state.
