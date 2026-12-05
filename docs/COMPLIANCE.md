# Compliance and Data-Protection Dossier — Dentora Dental Clinic Voice Agent

> **Disclaimer.** This document is an engineering assessment, **not legal
> advice**, and it is **not a certification of compliance**. It records what the
> code does, what it does not do, and the questions the clinic must answer with
> qualified Indian data-protection counsel. Do not describe the system as
> "DPDP-compliant", "HIPAA-compliant", or "certified" on the basis of this
> document.

Operational steps live in [`docs/PUBLIC_DEPLOYMENT.md`](PUBLIC_DEPLOYMENT.md).
Neither document replaces a Data Protection Officer, a lawyer, or a vendor
contract review.

---

## 1. Applicability

### 1.1 India — Digital Personal Data Protection Act, 2023

The clinic is in Mangaluru, Karnataka, India, and serves callers in India, so the
**DPDP Act, 2023** and its rules as notified are the primary regime.

| Role under DPDP | Who | Why |
| --- | --- | --- |
| **Data Fiduciary** | Dentora Dental Clinic | Determines the purpose and means of processing patient data. |
| **Data Principal** | The patient / caller | The individual whose personal data is processed. |
| **Data Processor** | LiveKit, Sarvam, Google, Neon, Brevo, ImageKit, hosting provider | Process data on the clinic's behalf. |
| **Significant Data Fiduciary** | Probably not the clinic | Depends on volume/sensitivity and government notification. Assess with counsel; if designated, additional obligations apply (DPIA, audit, India-based DPO). |

"Personal data" under DPDP includes name, phone, date of birth, email,
appointment history, voice/transcript content, and any identifier linked to a
person. Transcripts that contain a caller's symptoms or identity are personal
data.

Other Indian law may also apply (for example the IT Act and the SPDI Rules until
superseded, and medical-records/clinical-establishment expectations). Counsel
should confirm the full set.

### 1.2 United States — HIPAA

HIPAA applies only if the clinic or a client is a US **covered entity** or
**business associate**, or if US patients' protected health information (PHI) is
processed.

**Current state: no HIPAA Business Associate Agreements (BAAs) are in place with
any vendor.** LiveKit, Sarvam, Google, Neon, Brevo, and ImageKit are not
contracted as HIPAA business associates here.

**Do not accept US patients' PHI or a US covered-entity engagement** until BAAs
and a HIPAA security-rule programme exist. If the clinic ever does, this dossier
must be re-done for HIPAA (Privacy Rule, Security Rule, Breach Notification Rule,
minimum necessary, workforce training, risk analysis).

### 1.3 Other regimes

- **PCI DSS**: the agent does not take payments and does not store card data.
  If payments are added, keep card data out of this system entirely.
- **Consumer protection / advertising**: do not let the agent imply diagnosis or
  treatment advice. The backend and prompt are receptionist-only
  (`Backend/app/main.py`, `services/agent/agent/prompts.py`).
- **Sector rules**: dental clinics may have record-retention expectations; set
  them with counsel, not from this document.

---

## 2. Scope of processing

**In scope:** appointment booking, rescheduling, cancellation, clinic
information, policy/FAQ answers from an approved knowledge base, identity
verification, and human handoff for a dental clinic's phone line and web app.

**Out of scope by design:** diagnosis, treatment recommendations, prescriptions,
payments, insurance adjudication, and emergency medical triage. The agent may
detect a possible emergency and point the caller to an emergency department
(`services/agent/agent/workflow.py`), but it does not provide clinical advice.

---

## 3. Data inventory and PHI flow

### 3.1 Data categories

| Data category | Examples | Where it lives | Who can access | Notes |
| --- | --- | --- | --- | --- |
| Patient identity | Full name, phone, date of birth, email | `patients` (Neon), `Backend/app/models/patient.py` | Patient (own record via JWT or per-patient token), staff roles, agent after verification | `phone_normalized` / `name_normalized` are indexed for verification. |
| Patient access credential | SHA-256 hash of a one-time patient token | `patients.access_token_hash` | Backend only | Raw token is not stored. |
| Account data | Email, password hash, role, avatar URL/file id, login time | `users` (Neon) | Backend, staff console | `password_hash`, not plaintext. |
| Appointments | Patient id, dentist id, service id, date/time, status, booking reference | `appointments` (Neon) | Backend staff, patient (own records) | Scheduling data only; no clinical notes column. |
| Handoff tickets | Call id, reason, free-text summary, status | `handoff_tickets` (Neon) | Staff (`DOCTOR`/`ADMIN`) | Summary is free text and may contain PHI. |
| Confirmation grants | Confirmation id, endpoint, patient id, request hash, response body | `confirmation_grants` (Neon, migration `0006`) | Backend | `response_body` may contain PHI. |
| Idempotency records | Request key, endpoint, request hash, response body | `idempotency_records` (Neon) | Backend | `response_body` may contain PHI; no purge path today. |
| Call telemetry | Call id, room, timestamps, outcome, cost | `calls` (Neon) | Staff console (`DOCTOR`/`ADMIN`) | Created by `services/agent/agent/metrics.py`. |
| Transcripts | Per-turn caller/agent text and timing | `turns` (Neon) | Staff console (`DOCTOR`/`ADMIN`) | **PHI.** Read through `Backend/app/api/calls.py`. |
| Tool audit | Tool name, arguments, results, status, latency | `tool_events` (Neon) | Staff console / direct DB | **May contain PHI and tokens.** Redaction is pending; see §4. |
| Knowledge base | Approved clinic policy/FAQ chunks and embeddings | `kb_chunks` (Neon), source in `services/agent/kb/` | Agent (retrieval) | No patient data; embeddings are of public clinic content. |
| Live audio | Caller and agent audio | LiveKit Cloud rooms | LiveKit, agent worker | **No recording is implemented.** Configure LiveKit retention. |
| Application logs | Health/errors, gate outcomes | Host log store | Operators | Raw transcripts are not logged by the worker; tool arguments/results are persisted to `tool_events`. |

### 3.2 PHI flow

```
Caller ──audio──▶ LiveKit Cloud ──▶ Agent worker
                                   ├─▶ Sarvam STT (audio → text)
                                   ├─▶ Sarvam LLM (conversation text)
                                   ├─▶ Sarvam TTS (text → audio)
                                   ├─▶ MCP subprocess
                                   │     ├─▶ Google embeddings (KB query text)
                                   │     └─▶ FastAPI /api/agent ──▶ Neon
                                   └─▶ Neon metrics (turns, tool_events, calls)
```

Key points for a privacy review:

- **Audio leaves the clinic's infrastructure** to LiveKit (media) and Sarvam
  (speech and language). This is a cross-border transfer question.
- **Caller questions leave for Google embeddings** on every `search_knowledge`
  call, even when the conversation LLM is Sarvam.
- **The full conversation leaves for the LLM provider** (Sarvam by default;
  Google or Groq if overridden).
- **Transcripts are persisted in Neon** and readable by staff. This is often the
  largest PHI store in the system, not the `patients` table.
- **`tool_events` may store tool arguments and results** (for example a
  verification result) until the redaction hook lands.

---

## 4. Controls matrix

Status: **Implemented** (working in this worktree), **Partial** (some code or
process, not end to end), **Gap** (not present).

| # | Control | Status | Evidence |
| --- | --- | --- | --- |
| 1 | Fixed, code-owned AI-and-recording disclosure at call start | Implemented (wording needs correction; see §6) | `services/agent/agent/agent.py` (`on_enter` → `session.say(DISCLOSURE)`), `services/agent/agent/prompts.py` |
| 1a | Clinical scope guardrail: no diagnosis/treatment/prescription; explicit emergency escalation; prompt-injection and sensitive-data rules | Implemented | `services/agent/agent/prompts.py` (`SCOPE AND SAFETY`, `UNTRUSTED INPUT`), `services/agent/agent/workflow.py` (`is_emergency`) |
| 2 | Identity gate: name + DOB + phone, exact DOB, fail closed on ambiguity/legacy NULL DOB | Implemented | `Backend/app/api/agent.py` (`verify_identity`, `_verification_unavailable`), `Backend/app/models/patient.py` |
| 3 | Scoped, short-lived identity token (15 min) bound to patient id | Implemented | `Backend/app/api/agent.py` (`_mint_identity`, `_require_identity`), `Backend/app/core/config.py` (`agent_identity_ttl_seconds`) |
| 4 | Cross-patient reads return 404, not 403 | Implemented | `Backend/app/api/agent.py` (`get_appointment`, `list_appointments`) |
| 5 | Code-owned two-phase confirmation; LLM cannot confirm | Implemented | `services/agent/agent/workflow.py` (`CallState.note_transcript`, `is_affirmative`), `services/agent/agent/agent.py` (`prepare_action`, `get_confirmation_ref`) |
| 6 | Confirmation bound to patient + action + exact target, single-use `jti` | Implemented | `services/agent/agent/confirmation.py`, `Backend/app/api/agent.py` (`_require_confirmation`), `Backend/migrations/versions/0006_confirmation_grants.py` |
| 7 | Double verification (MCP + backend) before mutation | Implemented | `services/agent/agent/tools/mcp_server.py` (`_confirmation_error`), `Backend/app/api/agent.py` |
| 8 | Staff-only transcript/telemetry endpoints | Implemented | `Backend/app/api/calls.py` (`require_role("DOCTOR","ADMIN")`) |
| 9 | KB grounding threshold; refuse below threshold | Implemented | `services/agent/agent/tools/mcp_server.py` (`KB_MATCH_THRESHOLD`), `services/agent/agent/prompts.py` |
| 10 | Backend production guards for `JWT_SECRET_KEY` and `CONFIRMATION_SECRET` | Implemented | `Backend/app/core/config.py` (validators) |
| 11 | CORS wildcard rejected | Implemented | `Backend/app/core/config.py` (`cors_origin_list`) |
| 12 | Safe error envelope; no stack traces or DB internals | Implemented | `Backend/app/core/exceptions.py` |
| 13 | Secrets not committed; `.env` ignored | Implemented | `.gitignore`, `.env.example` |
| 14 | Emergency symptom detector and code-owned spoken escalation | Implemented | `services/agent/agent/workflow.py` (`is_emergency`, `EMERGENCY_MESSAGE`), `services/agent/agent/main.py` (`session.say` on `emergency_suspected`) |
| 15 | Shared-key auth for `/api/agent` | Implemented | `Backend/app/core/agent_gateway_auth.py`, `Backend/app/api/agent.py` (router dependency), `Backend/tests_security/test_agent_gateway_auth.py` |
| 16 | MCP sends `X-Agent-Api-Key` | Implemented | `services/agent/agent/tools/mcp_server.py` (`_call` adds the header) |
| 17 | Tool-event / transcript redaction before persistence | Implemented | `services/agent/agent/redaction.py`; wired in `services/agent/agent/metrics.py` (`record_turns`, `record_tool_event`) |
| 18 | Agent worker production-secret validator | Implemented | `services/agent/agent/config.py` (`model_validator`); tests active in `services/agent/tests/test_agent_safety.py` |
| 19 | Retention enforcement | Partial — script implemented, not scheduled | `services/agent/scripts/purge_retention.py`, `CALL_RETENTION_DAYS` |
| 20 | Consent capture / opt-out record | Gap | No consent table or flag |
| 21 | Access audit for denied mutations and staff transcript reads | Gap | No audit table for these reads/denials |
| 22 | Vendor DPAs/BAAs and residency assessment | Gap | Not in repository |
| 23 | DSAR / grievance / breach playbook | Gap | Not in repository |
| 24 | Children / parental consent | Gap | No age gate; see §8 |
| 25 | Data minimisation in prompts and UI | Partial | Prompt masks DOB/phone (`services/agent/agent/prompts.py`); full transcript still stored |
| 26 | Encryption in transit | Implemented (config required) | `sslmode=require`, `wss://`, HTTPS; verify deployment |
| 27 | Encryption at rest | Vendor-dependent | Neon/LiveKit/provider disk encryption; obtain written confirmation |
| 28 | Rate limiting / abuse protection | Partial | `Backend/app/core/security.py`; in-memory per process, not distributed |
| 29 | Patient-scoped API access (JWT or hashed per-patient token) | Implemented | `Backend/app/api/patients.py`, `Backend/app/api/appointments.py`, `Backend/app/core/security.py` |

---

## 5. DPDP obligation mapping

The table paraphrases the Act's themes in plain language. It is not a section-by-
section legal analysis; counsel must confirm wording and applicability.

| DPDP theme | What it expects (plain language) | Current state | Gap / action |
| --- | --- | --- | --- |
| **Notice** | Give an itemised notice: what data, why, how to exercise rights, how to complain to the Board. | A spoken disclosure names the AI and possible recording. No itemised notice; no link to a privacy notice. | Publish a privacy notice; make the agent point to it; decide whether a spoken summary is enough. |
| **Consent** | Free, specific, informed, unconditional, unambiguous, by clear affirmative action; withdrawable. | No consent is captured. The call proceeds after a notice. | Decide the lawful basis (consent vs legitimate uses). If consent, capture and store it, and provide withdrawal. |
| **Purpose limitation** | Use data only for the stated purpose. | Data is used for booking, service, and telemetry. Transcripts and tool events are also used for analytics. | Document purposes; stop using transcripts for analytics if that is outside the notice; separate operational telemetry from product analytics. |
| **Data minimisation** | Collect only what is necessary. | Name + DOB + phone are required for identity; transcripts capture the whole conversation. | Justify DOB; avoid collecting unrelated health details; consider transcript minimisation or shorter retention. |
| **Accuracy** | Keep data accurate; correct on request. | Patients can update profile data through the app (subject to the existing endpoints); staff can enrol DOB. | Document correction workflow and SLA; add a staff procedure for transcript/record corrections. |
| **Storage limitation / retention** | Do not keep data longer than necessary. | `CALL_RETENTION_DAYS` (default 7) is read by a purge script, but **nothing schedules it**. Business records have no deletion path. | Schedule the purge; set and document retention for every table; add `idempotency_records` cleanup. |
| **Security safeguards** | Reasonable technical and organisational safeguards. | Strong controls exist for identity/confirmation; several hardening items are pending (gateway key wiring, redaction, rate limits). | Close P0 items in `PUBLIC_DEPLOYMENT.md` §11; do a risk assessment; restrict DB access. |
| **Children** | Verifiable parental consent for under-18s; no tracking/behavioural monitoring or targeted ads directed at children. | No age gate; a parent can book for a child. No advertising. | Add an age/guardian flow and verifiable parental consent; document it. |
| **Grievance redressal** | Provide a readily available grievance channel and respond within the prescribed time. | No published grievance contact or SLA. | Publish a grievance email/phone, assign an owner, log and track complaints. |
| **Breach notification** | Notify the Board and affected Data Principals as required, without delay. | No playbook or notification template. | Write the playbook (§11), assign roles, test it. |
| **Data Principal rights** | Access, correction, erasure, grievance, nomination. | No self-service DSAR or erasure. Admin endpoints cover DOB enrolment only. | Build a DSAR register and manual procedure; add erasure across business and agent tables and backups. |
| **Cross-border transfer** | Transfers are permitted unless the Government restricts a country; assess vendor locations. | LiveKit/Google/Neon/Brevo/ImageKit may process outside India; Sarvam is India-based. No assessment on file. | Complete the vendor residency review (§7); document the decision and safeguards. |
| **Accountability** | Be able to demonstrate compliance. | This dossier and the runbook are a start; no DPIA, audit, or training record. | Consider a DPIA for voice/health data; keep records of processing, vendor contracts, and training. |

---

## 6. Recording and consent

### 6.1 What the code actually does

- The disclosure in `services/agent/agent/prompts.py` says:
  *"This call may be recorded."*
- **No call recording is implemented.** The worker does not call LiveKit's
  recording APIs and does not write call audio. `RECORDINGS_DIR` exists in
  `services/agent/agent/config.py`, but the only writer is the local
  `scripts/naturalness_probe.py` (development WAVs), not production calls.
- LiveKit may still retain room metadata or media according to the project's
  settings; check and configure that separately.
- Transcripts **are** stored in `turns` and are readable by staff.

Telling a caller a call "may be recorded" when it is not is inaccurate. Choose
one of the options below before launch.

### 6.2 Options

| Option | What it means | Pros | Cons |
| --- | --- | --- | --- |
| **A. Do not record; change the disclosure** (recommended for launch) | Remove "may be recorded"; say the AI transcribes the conversation and a human may review it. | Honest, lowest storage and breach surface. | No audio evidence for disputes. |
| **B. Record with explicit consent** | Play a notice, wait for an affirmative, record audio, store encrypted with short retention, allow opt-out. | Audio available for quality/disputes. | New consent capture, storage, access control, retention, and vendor questions; higher breach impact. |
| **C. Notice + opt-out, no consent gate** | Tell the caller they may opt out; continue unless they object. | Low friction. | May not satisfy a consent-based basis; counsel must confirm. |

Whichever option is chosen:

- align the spoken words, the privacy notice, and the actual behaviour;
- decide whether the lawful basis is consent or a legitimate use, and record the
  decision;
- provide a documented opt-out and honour it;
- include recording in the retention schedule and vendor review.

### 6.3 Language

The disclosure is **English-only**. Callers may speak Hindi, Kannada, or Tulu.
For accessibility and valid notice, add at least Kannada and Hindi wording (and
Tulu if the clinic serves Tulu speakers), or route non-English callers to a
human early. A translated disclosure must be reviewed by a native speaker and by
counsel.

---

## 7. Vendor / subprocessor register

Every row is a **question list**, not an approval. Obtain written answers and
contracts before launch.

| Vendor | Purpose | Data it can receive | DPA / BAA | Residency | Retention / training questions |
| --- | --- | --- | --- | --- | --- |
| **LiveKit Cloud** | WebRTC rooms, agent dispatch, media | Call audio, participant identities, room metadata | DPA? BAA? (no BAA now) | Which region hosts rooms and recordings? | Does LiveKit store media? For how long? Is it used for model training? Can retention be set to zero/short? |
| **Sarvam AI** | STT, conversation LLM, TTS | Caller audio, conversation text, synthesized text | DPA? | India? | Retention of audio/text? Training on customer data? Sub-processors? Deletion on request? |
| **Google (Gemini API)** | KB embeddings; optional LLM | Caller questions (embeddings), full conversation if `LLM_PROVIDER=google` | DPA? | Global regions | Does the paid API train on data? Retention? Data-processing terms? |
| **Neon** | Postgres + pgvector | All business and agent data | DPA? | Which region is the project in? | Encryption at rest? Backup/PITR window? Sub-processors? Deletion propagation? |
| **Brevo** | Registration email OTP | Email address, OTP content | DPA? | EU/global | Retention? Sub-processors? |
| **ImageKit** | Profile image upload/signing | Profile images, possibly file metadata | DPA? | Which region? | Retention? Public URL exposure? |
| **Groq** (optional) | LLM override | Full conversation if enabled | DPA? | US/global | Retention? Training? |
| **Hosting provider** (backend/worker) | Compute, logs | Traffic, logs, environment secrets | DPA? | Region? | Log retention? Access controls? |
| **Vercel / static host** (frontend) | Serves the React app | No PHI beyond what the browser holds | DPA? | Global edge | Analytics/tracking? |

For each vendor, record: contract date, DPA/BAA status, security questionnaire,
residency, retention, training-on-data answer, subprocessor list, breach notice
terms, and the owner who verified it.

**Do not enable a vendor or an LLM override (`LLM_PROVIDER=google|groq`) for real
patient traffic until its row is complete.**

---

## 8. Retention schedule (proposed)

This is a starting proposal. The clinic must set final periods with counsel and
record them in the privacy notice.

| Data | Proposed period | Mechanism | Status |
| --- | --- | --- | --- |
| Live call audio in LiveKit | Shortest the project allows (ideally not stored) | LiveKit project settings | Required — configure and verify |
| `calls`, `turns`, `tool_events` | `CALL_RETENTION_DAYS` (default 7) | `services/agent/scripts/purge_retention.py` | Script implemented; schedule required |
| `handoff_tickets` | Clinic-defined (for example 30–90 days after closure) | `purge_retention.py --include-handoffs` | Decide; enable |
| `confirmation_grants` | Short (for example 30 days) | `purge_retention.py --include-grants` | Decide; enable |
| `idempotency_records` | Short (for example 30 days) | **No purge path** | Gap — add cleanup |
| `patients`, `users`, `appointments` | Business/legal retention set by counsel | Manual procedure | Gap — document and implement |
| Backups / PITR | Neon backup window | Neon settings | Configure; reflect in notice |
| Application logs | Short (for example 7–30 days) | Log store | Required — configure |
| KB content | Until replaced | `scripts/ingest_kb.py` | Implemented |

Deletion must cover **all** copies: primary tables, `tool_events` JSON,
`confirmation_grants.response_body`, `idempotency_records.response_body`,
backups, and vendor-side copies. A deletion that leaves a transcript in a backup
or a tool-event JSON is not complete.

---

## 9. Data Principal rights (DSAR) procedure

**Required.** There is no automated DSAR workflow. Build a manual one:

1. **Intake** — a published email/phone and a register with date, requester,
   right requested, and identity-verification method.
2. **Verify identity** — do not disclose records on a phone call alone; use the
   same name + DOB + phone standard, or an in-person/ID check.
3. **Access** — export the patient's `patients`, `users` (non-secret fields),
   `appointments`, `handoff_tickets`, `calls`/`turns`/`tool_events` for their
   calls. Redact other patients and staff-only metadata.
4. **Correction** — correct `patients`/`users` fields; record the change.
5. **Erasure** — delete or de-identify across the tables above, plus backups per
   the documented policy. Note that legal retention may override erasure; record
   the reason.
6. **Nomination** — record the nominee if the Act's nomination right applies.
7. **Grievance** — escalate complaints to the named grievance officer.
8. **Respond** — within the period counsel confirms; log the outcome.

Suggested register columns: `request_id`, `received_at`, `principal`,
`right`, `verification`, `deadline`, `action_taken`, `closed_at`, `owner`.

The existing admin endpoint
`PATCH /api/admin/patients/{id}/date-of-birth` only enrols a DOB; it is not a
DSAR tool.

---

## 10. Minors

DPDP treats a person under 18 as a child and requires **verifiable parental
consent** before processing, with restrictions on tracking, behavioural
monitoring, and targeted advertising.

Current state:

- There is no age field or age gate in `patients` (`Backend/app/models/patient.py`).
- A parent or guardian can book for a child without any guardian verification.
- The agent does not ask for the patient's age.

**Required before launch if the clinic accepts paediatric bookings:**

- a policy stating whether minors are served;
- a verifiable parental/guardian consent step (for example an OTP to the
  guardian's phone plus a recorded relationship);
- a way to record the guardian, the consent, and its scope;
- a rule that the agent does not collect unnecessary health details from a
  child;
- staff training and a review path.

If the clinic chooses not to serve minors through the agent, the prompt and the
website must say so and route those callers to a human.

---

## 11. Security incident and breach

**Required.** Write and rehearse a playbook covering:

1. **Detection and triage** — what counts as a personal-data breach (lost
   credentials, exposed database, misdirected transcript, vendor incident,
   prompt-injection data exfiltration).
2. **Containment** — disable voice (`PUBLIC_DEPLOYMENT.md` §9.3), rotate
   `JWT_SECRET_KEY`, `CONFIRMATION_SECRET`, `AGENT_GATEWAY_API_KEY`, provider
   keys, and database credentials; revoke sessions; restrict network access.
3. **Evidence** — preserve logs, database snapshots, and vendor notices; do not
   destroy evidence during cleanup.
4. **Assessment** — identify data categories, affected principals, cause, and
   whether the breach is notifiable.
5. **Notification** — notify the Data Protection Board and affected Data
   Principals as required by DPDP and its rules, and any contractual/vendor
   notice obligations. **Have counsel confirm recipients, content, and
   timelines; do not improvise them.**
6. **Recovery** — restore service, verify with `preflight.py --live` and a
   supervised call, and monitor for recurrence.
7. **Post-incident** — root cause, corrective actions, owners, dates; update this
   dossier and the runbook.

Keep a contact list: clinic owner, technical on-call, counsel, DPO/grievance
officer, and each vendor's security contact.

---

## 12. Open items and priorities

### P0 — before any real patient traffic

1. Replace the inaccurate "may be recorded" disclosure or implement recording
   with consent (§6).
2. Publish a DPDP notice and decide the lawful basis for each processing purpose.
3. Wire and enforce the `/api/agent` gateway key; keep the route off the public
   internet (`PUBLIC_DEPLOYMENT.md` §4.3).
4. Schedule and verify telemetry retention; cover `idempotency_records`.
5. Complete vendor DPA/residency/training review; no US PHI without BAAs.
6. Publish a grievance channel and stand up a DSAR procedure.
7. Write the breach playbook and name owners.
8. Decide the minors policy and, if needed, implement verifiable parental
   consent.
9. Verify the agent production-secret validator and telemetry redaction in the
   deployed configuration (implemented in code).
10. Backups and a restore drill.

### P1 — before scale or broader rollout

11. Distributed rate limiting in front of identity verification and auth.
12. Least-privilege database roles.
13. Access audit for denied mutations and staff transcript reads.
14. Emergency path verified end to end (detector and spoken hook are wired;
    verify the staff alert/queue).
15. Load test at expected concurrency; verify LiveKit plan limits.
16. Translate the disclosure/notice (Kannada, Hindi, Tulu as applicable).
17. Automate DSAR export/erasure.

### P2 — maturity

18. DPIA for voice/health data.
19. Records-of-processing register and annual vendor review.
20. Staff privacy/security training records.
21. Dual-key rotation window for `AGENT_GATEWAY_API_KEY`.
22. Data-residency decision documented (including whether an India-region
    deployment is required).

---

## 13. What this document does not claim

- It does **not** claim that the system is compliant with the DPDP Act, HIPAA,
  PCI DSS, or any other regime.
- It does **not** replace a legal opinion, a DPIA, a vendor contract review, or a
  security audit.
- It records the state of the repository at the time of writing. Code and vendor
  terms change; re-verify before launch and after any material change.
- "Implemented" describes code present in this worktree, not proof that a
  deployment has been configured correctly. Configuration and evidence must be
  checked in the live environment.

---

## 14. Related documents

- [`docs/PUBLIC_DEPLOYMENT.md`](PUBLIC_DEPLOYMENT.md) — topology, secrets,
  retention cron, incident runbook, go-live checklist.
- [`docs/ARCHITECTURE.md`](ARCHITECTURE.md) — safety invariants and runtime.
- [`docs/CONTRACT.md`](CONTRACT.md) — agent ↔ backend contract.
- [`README.md`](../README.md) — local setup and commands.
