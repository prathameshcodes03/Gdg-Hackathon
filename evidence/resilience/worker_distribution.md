# Two-call worker-distribution evidence

- Generated: 2026-12-05T15:53:38.780438+00:00
- Agent name: `dentora-distribution-71967c90`
- Backend: `http://127.0.0.1:57747` (rate limiting disabled by the live harness)
- Caller audio: cached
- Distribution verdict: **PASS** — the two concurrent rooms were handled by different workers

## Workers

| Worker | Supervised PID | Registered | Rooms |
|---|---:|---|---|
| `worker-0` | 8532 | yes | dist-50d0a012-b |
| `worker-1` | 37752 | yes | dist-50d0a012-a |

Worker ids are the supervisor's ids and the `AGENT_WORKER_ID` value set on each child; the PID is the supervised process. On Windows the venv `python.exe` launcher may own a child interpreter, so this is the PID the supervisor manages, not necessarily the interpreter's own PID.

## Calls

| Call | Room | Worker | Outcome | Greeting ms | Reply round-trip ms | Total ms | 6 PM | Saturday |
|---|---|---|---|---:|---:|---:|---|---|
| call-a | `dist-50d0a012-a` | worker-1 | answered | 34926.5 | 19098.8 | 54032.0 | yes | yes |
| call-b | `dist-50d0a012-b` | worker-0 | answered | 32022.2 | 19384.1 | 51417.4 | yes | yes |

Reply round-trip is client-measured from the start of the caller line through the harness's silence/grace windows; it includes caller audio playout. The worker-measured end-to-end turn latency is the `e2e_latency_ms` value in the database section below.

## Replies

- **call-a** (`dist-50d0a012-a`, worker-1): We close at six in the evening on Saturdays, and we open at nine. Is there anything else I can help you with?
- **call-b** (`dist-50d0a012-b`, worker-0): We close at six in the evening on Saturdays, so at 6 PM. Is there anything else I can help you with?

## Database evidence

- `dist-50d0a012-a`: ended=2026-12-05T15:53:30.277269+00:00, outcome=abandoned, cost=₹0.8858, stt_audio_ms=50050, tts_chars=222, e2e_latency_ms=[1594]
- `dist-50d0a012-b`: ended=2026-12-05T15:53:23.715337+00:00, outcome=abandoned, cost=₹0.8376, stt_audio_ms=46350, tts_chars=213, e2e_latency_ms=[2492]

`abandoned` is the worker's terminal outcome for a completed Q&A call with no booking or transfer; it is not a failed call.

## Distribution

- Concurrent pair: dist-50d0a012-a, dist-50d0a012-b → workers ['worker-1', 'worker-0']
- Pair distinct: True; observed workers across all calls: ['worker-0', 'worker-1']

## Telemetry

telemetry batch stats found in worker logs
- `worker-1`: 2 line(s), headline={"dropped": 0.0, "flushed": 0.0, "max_queue": 0.0}
- `worker-0`: 2 line(s), headline={"dropped": 0.0, "flushed": 0.0, "max_queue": 0.0}
- `all`: 4 line(s), headline={"dropped": 0.0, "flushed": 0.0, "max_queue": 0.0}

MCP shutdown lines were observed for both workers with queued=0, flushed=0, dropped=0, batches=0: nothing was pending at shutdown and no rows were dropped. Tool-event batches that completed earlier are not visible in these shutdown counters.
The MCP shutdown dataclass repr wraps over multiple physical log lines, so the line count is roughly two per worker for one stats line.

## Cleanup

- Rooms: delete requested via LiveKit RoomService; post-run RoomService list_rooms confirmed both rooms absent at 2026-12-05T15:55:18.448764+00:00
- Call telemetry rows removed: True

