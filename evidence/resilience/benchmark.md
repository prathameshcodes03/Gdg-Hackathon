# Dentora resilience benchmark

- Generated: 2026-12-05T15:38:26.441707+00:00
- Base URL: http://127.0.0.1:8000
- Concurrency: 20; duration: 20.0 s
- Requests: 6124 (267.6 req/s)
- Result: **PASS**

## Latency and status codes

| Endpoint | Requests | Statuses | P50 ms | P95 ms | 429s | Errors |
|---|---:|---|---:|---:|---:|---:|
| GET /api/clinic | 1531 | 200: 35, 429: 1496 | 21.67 | 136.78 | 1496/1496 | 0 |
| GET /api/services | 1532 | 200: 39, 429: 1493 | 23.29 | 150.51 | 1493/1493 | 0 |
| GET /api/agent/availability | 1533 | 200: 80, 429: 1453 | 27.01 | 311.59 | 1453/1453 | 0 |
| POST /api/auth/login | 1528 | 401: 4, 429: 1524 | 24.92 | 147.55 | 1524/1524 | 0 |

Overall: P50 24.02 ms, P95 162.59 ms, P99 596.86 ms; 5xx: 0; 429s: 5966 (with Retry-After: 5966, missing: 0); transport errors: 0.

## Assertions

- PASS — no_5xx: 0 5xx response(s)
- PASS — retry_after_on_429: 5966 429(s) with Retry-After, 0 without
- PASS — no_transport_errors: 0 connection/timeout error(s)

## Warnings

- No staff token was supplied, so /api/analytics/summary was not called.

## Resilience counters

- Source: /api/health resilience block
- Normalized: `cache_hits`=139.0, `cache_misses`=15.0, `limiter_rejections`=5966.0
- Health block source: `/api/health`
- Health delta over the run: `{"cache.entries": 0, "cache.evictions": 0, "cache.expired": 2, "cache.hits": 139, "cache.misses": 15, "cache_hits": 139, "cache_misses": 15, "rate_limiter.allowed": 319, "rate_limiter.rejected": 5966, "rate_limiter.tracked_keys": 0, "rejected_requests": 5966}`
- Health after the run: `{"cache.entries": 3, "cache.evictions": 0, "cache.expired": 2, "cache.generation": 0, "cache.hit_rate": 0.843, "cache.hits": 156, "cache.misses": 29, "cache_hits": 156, "cache_misses": 29, "rate_limiter.allowed": 374, "rate_limiter.rejected": 5966, "rate_limiter.tracked_keys": 4, "rejected_requests": 5966}`

| Header | Count | First | Last | Values |
|---|---:|---|---|---|
| `cache-control` | 6124 | private, max-age=300 | private, max-age=10 | no-store×5970, private, max-age=10×80, private, max-age=300×74 |
| `retry-after` | 5966 | 9 | 1 | 1×4575, 3×228, 2×199, 4×191, 5×170 |

## Agent telemetry

- No agent log was supplied (`--agent-log`).

## Endpoints not exercised

- GET analytics: skipped because no --token / LOAD_TEST_TOKEN was supplied

## Assumptions

- Availability query parameters come from /openapi.json; required parameters are filled with a discovered service id and today's date (the benchmark host's local date, matching the clinic timezone in the normal deployment).
- The only mutating request is a deliberately invalid login; no clinic records are created or changed.
- A resilience block is read from /api/analytics/summary when the staff token is accepted; otherwise resilience-related headers are reported.
- The backend's /api/health resilience block is snapshotted before and after the measured run, and its delta is reported as an additional source for cache hits/misses and limiter rejections.
- 429 Retry-After presence is checked on every 429, regardless of endpoint.
- Availability request: GET /api/agent/availability with {"date_from": "2026-12-05", "date_to": "2026-12-12", "service_id": "1"}.

