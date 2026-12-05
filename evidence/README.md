# Verification evidence

Recorded on 2026-12-05 against the working tree that became this commit. Every
caller is a synthetic patient; each harness deletes its patients, calls,
confirmation grants, tickets, and telemetry rows after the run.

## headless/ — nine-scenario live run

- `EVIDENCE.md` — checks, caller/agent transcripts, tool events, cost and
  latency for each scenario.
- `evidence.json` — machine-readable results (identity tokens redacted).
- `audio/` — agent room audio plus the synthesized caller lines, named
  `<scenario>-agent.wav` and `<scenario>-caller-N.wav`.
- `run.log` — raw harness output, including the LiveKit worker events.

The `protected` and `timeout` rows are isolated reruns: `protected` after the
harness's refusal matcher was widened to recognise "staff" phrasing, and
`timeout` after the concurrent slot-race scenario consumed its fallback slot.
The note at the top of `EVIDENCE.md` records this.

Reproduce it from the repository root:

```bat
.venv\Scripts\python.exe services\agent\tests\live_verification\driver.py --lanes 3
```

See [the harness README](../services/agent/tests/live_verification/README.md).

## workflows/ — book, reschedule, cancel

Three live calls on the same stack with direct appointment read-back. See
`WORKFLOWS.md` and the agent audio.

## browser/ — browser WebRTC demo

Playwright recordings of the React caller and staff console: registration,
grounded hours, staff takeover, expired room, and analytics.

## naturalness/ — paired TTS pace clips

The pace 1.00 vs 0.95 pair, the 0.75/1.25 calibration anchors, and the manifest.

## resilience/ — limits, caches, batching, queueing, load balancing

- `benchmark.*` — 20-client, 20-second backend run: 6,124 requests, 0 5xx, every
  429 with `Retry-After`, cache hit counters.
- `worker_distribution.*` — two concurrent live calls handled by `worker-0` and
  `worker-1`, both grounded on Saturday 6 PM.
- Supervisor and per-worker logs are included.

See `resilience/README.md` for the exact commands and numbers.

The same raw set also exists in the dated
`Dentora-Challenge-Evidence-2026-12-05` folder adjacent to the checkout.
