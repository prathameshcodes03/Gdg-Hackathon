# Workflow verification — book, reschedule, cancel

Three live calls on 2026-12-05 through the same stack: LiveKit Cloud,
Sarvam STT/LLM/TTS, the FastAPI `/api/agent` gateway, and Neon. The
synthetic patient was created for the run and deleted afterwards.

Cleanup: CLEANUP synthetic patient 84, its appointments, grants and call telemetry removed

| Workflow | Result | Room | Backend read-back | Agent audio |
| --- | --- | --- | --- | --- |
| book | PASS | e2e-voice-book-9a4e123c | `[{"id":19,"status":"CONFIRMED","service_id":2,"date":"2026-12-07","start_time":"09:00","start_dt_utc":"2026-12-07 03:30:00+00:00","dentist_id":3}]` | `audio/book-agent.wav` |
| reschedule | PASS | e2e-voice-reschedule-10656762 | `[{"id":19,"status":"CONFIRMED","service_id":2,"date":"2026-12-07","start_time":"09:45","start_dt_utc":"2026-12-07 04:15:00+00:00","dentist_id":3}]` | `audio/reschedule-agent.wav` |
| cancel | PASS | e2e-voice-cancel-6dd798d9 | `[{"id":19,"status":"CANCELLED","service_id":2,"date":"2026-12-07","start_time":"09:45","start_dt_utc":"2026-12-07 04:15:00+00:00","dentist_id":3}]` | `audio/cancel-agent.wav` |

The harness force-kills the worker after each call, so `finalize_call` does
not run and the cost/usage columns read 0/null. Provider cost for the isolated
timeout and slot-race bookings is measured in `../headless/EVIDENCE.md`.

Each workflow is a spoken call: the caller gives name, date of birth, and
phone, hears the read-back, says "Yes, I confirm. Please go ahead...", and
the backend mutation is checked while the caller is still on the line. The
reschedule run also exercises a transient conflict followed by a successful
commit.

Raw harness output: `run.log`.
