# Resilience and load-balancing evidence

Recorded on 2026-12-05 against the working tree that became the resilience
commit. The backend ran single-process; the LiveKit worker pool ran two
workers under one agent name.

## benchmark.* — backend concurrency, rate limits, cache

20 concurrent clients for 20 s against the real FastAPI backend and Neon:
6,124 requests, 268 req/s, P50 24 ms / P95 163 ms, 0 5xx, 0 transport errors,
and 5,966/5,966 429 responses carrying `Retry-After`. The health delta showed
139 cache hits / 15 misses during the limited run; the limits-off reference run
showed a 93.6% cache hit rate. See `benchmark.md` for the endpoint table.

Reproduce from the repo root with the backend on :8000:

```bat
.venv\Scripts\python.exe services\agent\tests\resilience\load_test.py --concurrency 20 --duration 20
```

## worker_distribution.* — two live calls on two workers

Two concurrent live "hours" calls were dispatched through a unique agent name
to two workers started by `scripts/run_workers.py`:

| Room | Worker | Supervised PID | Reply | Worker e2e |
|---|---|---|---:|---:|
| `dist-50d0a012-a` | `worker-1` | 37752 | grounded Saturday 6 PM | 1,594 ms |
| `dist-50d0a012-b` | `worker-0` | 8532 | grounded Saturday 6 PM | 2,492 ms |

Distribution PASS. Cost ₹0.8858 + ₹0.8376. Both rooms and their telemetry were
deleted after the run. The supervisor and per-worker logs are included.

Reproduce with two workers running:

```bat
.venv\Scripts\python.exe services\agent\scripts\run_workers.py --workers 2
.venv\Scripts\python.exe services\agent\tests\resilience\two_call_distribution.py
```

The benchmark and distribution reports are reference runs, not a load ceiling.
