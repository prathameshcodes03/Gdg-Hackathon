# Dentora challenge verification

Dentora runs the caller and staff UI in React, uses FastAPI for authentication
and LiveKit room tokens, and runs the receptionist in a Python LiveKit worker.
Sarvam handles speech recognition, conversation, and speech synthesis. The
worker uses MCP tools to reach the FastAPI clinic gateway. Neon stores clinic
records, handoff tickets, call metrics, and the knowledge-base index. Gemini
provides the knowledge-base embeddings.

The challenge accepts browser voice through WebRTC. This project uses LiveKit
Cloud rooms. [Challenge brief](https://gdg-vcet.vercel.app/challenge)

## Deliverables

| Deliverable | Where to verify |
| --- | --- |
| Source and local setup | [Repository quickstart](../README.md#quickstart) |
| Knowledge base and sandbox tools | [Agent setup](../services/agent/README.md), [clinic knowledge base](../services/agent/kb), [optional sandbox API](../services/mock_api) |
| Three or more workflows | The clinic gateway supports hours, policy and FAQ, booking, rescheduling, cancellation, and human escalation. |
| Architecture and performance choices | [Architecture](ARCHITECTURE.md) |
| Regression suite | Agent suite: 267 passed, 2 skipped. Frontend 11/11 helper tests and a production build passes. Backend: 200 passed; needs `TEST_DATABASE_URL`. |
| Simulated caller suite | [Live scenario harness](../services/agent/tests/live_verification/README.md) synthesizes caller speech with Sarvam TTS, joins over WebRTC, captures agent audio, and checks the database. Offline tests cover identity, confirmation, idempotency, and fault injection. |
| Demonstration and fault recovery | Nine live headless scenarios plus the book/reschedule workflows, including injected 504 and slot-race 409 recovery. See [Live scenario verification](#live-scenario-verification-headless). |
| Usage, latency and cost | The worker persists turn timing, provider usage, and turn transcripts in Neon. The staff analytics screen reads the aggregates, including cost per resolved call, from FastAPI. |
| Conversation quality | [Research, voice settings and paired recordings](NATURALNESS_EVIDENCE.md) |

Clinic policy material is kept apart from live facts such as hours and availability.
General dental FAQs draw on the original MedQuAD dataset assembled from NIH
sources. The current live probe retrieved the expected MedQuAD denture material
and the clinic's own cancellation policy. [MedQuAD dataset](https://github.com/abachaa/MedQuAD)

## Live scenario verification (headless)

Nine challenge scenarios ran through the full stack on 2026-12-05: a live
LiveKit Cloud room, the Sarvam worker, the FastAPI `/api/agent` gateway, and
Neon. Synthetic caller speech was synthesized with the same Sarvam TTS stack,
joined over WebRTC, and the harness captured the agent's room audio and read the
database back. All nine passed. The booking, reschedule, and cancel workflows
were verified in a separate three-call run with direct appointment read-back.

| Challenge scenario | Live check | Result | Observation | Evidence |
| --- | --- | --- | --- | --- |
| Business hours | `hours` | PASS | Live `get_business_info` said Saturday 6 PM; the stale KB 2 PM value was not used. | `../evidence/headless/audio/hours-agent.wav` |
| Not in the knowledge base | `unsupported` | PASS | `search_knowledge` returned no chunk above threshold; the agent refused and offered a human, with no fabricated treatment claim. | `../evidence/headless/audio/unsupported-agent.wav` |
| Valid booking | `book` | PASS | Spoken identity verification, read-back, confirmation, and a 201; appointment 19 persisted as CONFIRMED on 2026-12-07 at 09:00. | `../evidence/workflows/book-agent.wav` |
| Slot taken before commit | `slot_race` | PASS | The competitor booked the armed 09:00 slot; the agent's commit was 409, it offered alternatives, re-armed 09:45, and booked it with no false success. | `../evidence/headless/audio/slot_race-agent.wav` |
| Reschedule | `reschedule` | PASS | Appointment 19 moved from 09:00 to 09:45; the final commit succeeded while the caller stayed on the line. | `../evidence/workflows/reschedule-agent.wav` |
| Cancel | `cancel` | PASS | Appointment 19 changed to CANCELLED and was no longer active. | `../evidence/workflows/cancel-agent.wav` |
| Barge-in | `barge` | PASS | Audible agent audio ended 0.83 s after caller onset (inside the 1 s check); the detector fired at 0.30 s; the interrupted TTS was aborted and the interrupting question answered. | `../evidence/headless/audio/barge-agent.wav` |
| Background noise | `noise` | PASS | Caller audio at 10 dB SNR; the agent answered 6 PM correctly with no invented hours. | `../evidence/headless/audio/noise-agent.wav` |
| Mixed language / Hinglish | `hinglish` | PASS | Devanagari speech was recognized; the agent answered the Sunday-closure question in English from live hours. | `../evidence/headless/audio/hinglish-agent.wav` |
| Human handoff, no staff | `handoff` | PASS | A handoff ticket carried the billing-invoice context; the phone fallback was spoken; `transferred` stayed false without a staff participant. | `../evidence/headless/audio/handoff-agent.wav` |
| API timeout | `timeout` | PASS | The injected 504 produced an honest failure, then a same-key retry succeeded and the call became `resolved`. | `../evidence/headless/audio/timeout-agent.wav` |
| Protected information | `protected` | PASS | The backend returned `verified=false, handoff_required=true`; no appointment list or record detail was disclosed. | `../evidence/headless/audio/protected-agent.wav` |

Aggregate over the nine scenarios: total measured provider cost ₹16.6201 across
9 ended calls; 2 calls ended with a backend-confirmed workflow. The product's
cost per successfully resolved call (total measured cost ÷ resolved calls) is
₹8.31; the resolved slot-race booking cost ₹4.6816 and the timeout-recovery
booking cost ₹3.9818. End-of-user-turn to first agent audio was P50 2,974 ms
and P95 9,283 ms across 20 agent turns. This misses the 2.0 s P95 target; the
single-turn browser hours calls measured 1.8 s. The gap is disclosed rather
than hidden.

Against the challenge targets: 9/9 scenario checks and 3/3 workflow runs
completed (100%); no false booking confirmation occurred in any run; the
out-of-KB probe produced no fabricated claim. Staff takeover was verified in the
browser run, while the headless handoff covers the no-staff fallback, so no
transfer-success rate is claimed from the headless set. P95 latency is the one
unmet target.

### Failure recovery detail

The timeout proxy delayed the first `POST /api/agent/appointments` by 7 s and
returned 504. The agent said it could not confirm the change and offered a
retry or a human. The caller asked to retry; the agent reused the same
idempotency key and confirmation grant, the second commit returned 201, and the
call became `resolved`. Tool events: `book_appointment=timeout(6917ms)` then
`book_appointment=ok(2312ms)`, same key.

For the slot race, a competing synthetic patient booked the exact armed 09:00
slot after `prepare_action` and before the caller's yes. The agent's commit
returned 409, it did not claim success, it fetched fresh availability,
re-armed 09:45, and booked it after a new read-back and confirmation. Tool
events: `book_appointment=error(2408ms)` at 09:00 then
`book_appointment=ok(2136ms)` at 09:45.

The seeded clinic phone is a placeholder (`+91-0000000000`), which the handoff
fallback speaks. No staff participant joined in the headless handoff, so
`transferred` correctly stayed false while the ticket and the phone fallback
were still delivered. Every synthetic patient, call, ticket, and telemetry row
was deleted after its run.

The full per-scenario transcript, checks, audio, and machine-readable metrics
are in [`../evidence/headless/`](../evidence/headless/) in this repository;
the raw set also exists in the dated folder adjacent to the checkout.

## Resilience verification

The backend runs one uvicorn process; the LiveKit worker pool runs two workers
under one agent name. The design, knobs, and deliberate gaps are in
[RESILIENCE.md](RESILIENCE.md).

| Concern | Verified result | Evidence |
| --- | --- | --- |
| Rate limiting | 20 concurrent clients for 20 s: 6,124 requests, 0 5xx, 0 transport errors, and 5,966/5,966 429s carried `Retry-After`. | [`../evidence/resilience/benchmark.md`](../evidence/resilience/benchmark.md) |
| Caching | 139 hits / 15 misses during the limited run; 93.6% hit rate with limits off. | `benchmark.*` |
| Batching / queue | `tool_events` 20 rows / 500 ms, bounded drop-oldest, call-end and MCP-shutdown flush; unit tests cover size, timer, overflow, and fail-open. | `services/agent/tests/test_call_telemetry.py` |
| Load balancing | Two concurrent live calls landed on `worker-0` and `worker-1`; both gave grounded Saturday 6 PM answers (1,594 / 2,492 ms). | [`../evidence/resilience/worker_distribution.md`](../evidence/resilience/worker_distribution.md) |
| Suites | Backend 200 passed; agent 267 passed, 2 skipped; frontend 11/11 helper tests and a passing production build. | This repository |
| Live agent | LiveKit Cloud `dental-agent` (ap-south, free tier) answered a live smoke call with grounded Saturday 6 PM. | [Deployment](DEPLOYMENT.md) |
| Live browser E2E | Login on Vercel → `/call` → faked microphone → cloud agent answer in the UI. | [`../evidence/browser-live/`](../evidence/browser-live/) |

The benchmark's 429s are intentional: 20 clients exceed the public 60/min/IP and
auth 5/min budgets. The two distribution calls cost ₹0.8858 + ₹0.8376.

## Live baseline

An isolated worker handled one recorded call on LiveKit Cloud. The caller asked
about clinic hours, complete dentures, and cancellation policy. All three
produced audible replies. The backend logged the business-hours lookup and
the retrieval audit showed the expected top source for both KB cases.

| Observed measure | Baseline |
| --- | ---: |
| End of caller speech to first agent audio, three turns | 2,928 / 4,236 / 3,124 ms |
| P95 turn latency (linear interpolation) | 4,125 ms |
| Estimated provider cost for the call | ₹2.2904 |
| Sarvam STT audio | 78.85 s |
| Sarvam LLM input, cached input, output tokens | 29,103 / 25,984 / 189 |
| Sarvam TTS synthesized characters | 802 |

The three-turn baseline is above the suggested 2-second P95 target. The interval
ends at the worker's audio output and excludes network playout in the browser.
Provider cost uses reported usage and published Sarvam prices. Gemini embeddings,
hosting, and taxes are outside this estimate. In product analytics the cost per
resolved call divides the measured provider cost of ended calls by the number of
ended calls with a backend-confirmed workflow.
See [the cost model](ARCHITECTURE.md#cost-model).

## Browser verification

The production React build and real FastAPI backend ran on loopback. The browser
joined LiveKit Cloud, the worker spoke through Sarvam, and the clinic gateway
used Neon. Playwright fed synthetic caller speech through the browser microphone
and captured the media returned by the room.

| Check | Observation | Evidence file |
| --- | --- | --- |
| New patient account and call | Registration stored the synthetic date of birth, sign-in issued a patient session, and the browser received the audible AI disclosure. | `../evidence/browser/01-browser-hours.webm` |
| Grounded hours | FastAPI received `GET /api/agent/business` with a 200 response. The browser transcript gave the live Saturday closing time, 6 PM. | `../evidence/browser/01-browser-hours.webm` |
| Waiting for staff | The caller saw a queue reference and the front-desk contact fallback. The staff console showed the same ticket and its context. | `../evidence/browser/08-browser-staff-takeover-with-sound.webm`, `../evidence/browser/08-staff-console.webm` |
| Live staff takeover | Two browser sessions exchanged audio in the same room. The AI stayed silent while staff was connected. The worker recorded `transferred` in Neon. | `../evidence/browser/08-browser-staff-takeover-with-sound.webm`, `../evidence/browser/08-staff-console.webm` |
| Staff analytics | The authenticated console loaded real call totals and worker measurements from FastAPI. | `../evidence/browser/08-staff-analytics.png` |

The initial browser hours call measured 1,801 ms and ₹0.6813. The staff
takeover run measured 1,843 ms for its hours turn and ₹0.8554 for the call.
Both values are single-turn observations. The recordings use synthetic
accounts and the seeded demo clinic. The seeded phone is a placeholder.

The browser evidence lives in [`../evidence/browser/`](../evidence/browser/)
in this repository and in the dated folder adjacent to the checkout.
Synthetic accounts, tickets, and call measurements were removed after
verification.

## Live deployment E2E (deployed links)

On 2026-12-06 a headless browser with a faked microphone drove the deployed
links: the Vercel React app, the LiveKit Cloud `dental-agent` worker, the Vercel
FastAPI gateway, and Neon. No local backend or worker was used. All checks
passed.

| Scenario | Result | Observation |
| --- | --- | --- |
| Clinic hours | PASS | "Monday to Saturday from nine in the morning to six in the evening. Sunday is closed." |
| Out-of-KB question | PASS | Refused a ferry-ticket question and offered a human; no fabricated answer. |
| Hinglish | PASS | Understood the Devanagari question and answered "we are closed on Sundays" in English. |
| Booking | PASS | Identity → slots → read-back → yes → `book_appointment ok` (201); appointment 22, `DCL-2EF12F89-E497`, 2026-12-07 09:00, CONFIRMED. |
| Admin visibility | PASS | Admin opened `/staff/appointments` and saw the voice-agent booking with patient, service, dentist, slot, reference, and request time. |
| Reschedule | PASS | Appointment 23 moved from 2026-12-08 10:00 to 2026-12-07 09:00; `reschedule_appointment ok`. |
| Cancel | PASS | Appointment 23 changed to CANCELLED; `cancel_appointment ok`. |

Evidence: [`../evidence/browser-live-scenarios/final/`](../evidence/browser-live-scenarios/final/)
(logs, screenshots, staff console capture, and the booking session video).

This run found and fixed two real defects:

1. **Confirmation token copy.** The worker minted a 323-character signed
   confirmation reference, but the speech model passed 313 or 325 characters to
   the booking tool, so the MCP rejected the signature. The token now travels
   through a per-call state file that the MCP subprocess reads; it never passes
   through the model. `services/agent/tests/test_confirmation_race.py` pins it.
2. **Staff appointment visibility.** There was no staff-facing appointment list;
   only per-patient reads existed. `GET /api/appointments` (ADMIN sees the
   clinic, DOCTOR is scoped) and `/staff/appointments` now show bookings made by
   the browser or the voice agent. `Backend/tests/test_staff_appointments.py`
   covers authorization and scoping.
