# Live deployment E2E — 2026-12-06

Browser: headless Edge with a faked microphone (`media.js`). Each scenario logged
in through the deployed Vercel frontend, started a real LiveKit Cloud room, and
spoke through the deployed `dental-agent` worker and the Vercel FastAPI gateway
against Neon. No local backend or worker was used.

| Scenario | Result | Observation |
| --- | --- | --- |
| Clinic hours | PASS | "Monday to Saturday from nine in the morning to six in the evening. Sunday is closed." |
| Out-of-KB question | PASS | Refused the ferry-ticket question and offered a human; no fabricated answer. |
| Hindi/English (Hinglish) | PASS | Understood the Devanagari question and answered "we are closed on Sundays" in English. |
| Booking | PASS | Identity → slots → read-back → yes → `book_appointment ok` (201). Appointment 22, `DCL-2EF12F89-E497`, 2026-12-07 09:00 IST, CONFIRMED. |
| Admin visibility | PASS | Admin signed in, opened `/staff/appointments`, and saw appointment 22 for Priya Sharma with service, dentist, slot, reference, and request time (`admin-appointments.png` / `.txt`). |
| Reschedule | PASS | Appointment 23 moved from 2026-12-08 10:00 to 2026-12-07 09:00; `reschedule_appointment ok`. |
| Cancel | PASS | Appointment 23 changed to CANCELLED; `cancel_appointment ok`. |

Files:

- `live-sweep.log` — hours, unsupported, Hinglish, booking. The booking turn
  shows `confirmation ref minted | len=323` followed by `book_appointment ok`.
- `live-reschedule-cancel.log` — the reschedule and cancel calls with their tool
  events and the final DB state.
- `admin-appointments.png` / `admin-appointments.txt` — the staff console
  showing the voice-agent booking while it was CONFIRMED.
- `hours.png`, `unsupported.png`, `hinglish.png`, `reschedule.png`, `cancel.png`.
- `live-sweep-video.webm` — the booking session recording.

Harness notes (not product defects): the first admin check used an ambiguous
"Appointments" heading locator (staff banner + page title) and failed; it was
corrected and re-run successfully. The first reschedule/cancel verification used
a cutoff timestamp that excluded the kept appointment, so it reported null even
though both tool calls succeeded with 200; the re-run binds the exact appointment
id and passes 2/2. The classifier also now checks a confirmation read-back before
a slot offer, because a read-back mentions the time.

The earlier booking failures were a real product defect: the speech model
mangled the 323-character signed confirmation token while copying it into the
tool call (the MCP received 313/325 characters). The worker now writes the token
to a per-call file that the MCP subprocess reads, so it never passes through the
model.
