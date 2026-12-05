# Independent live headless verification

- Generated: 2026-12-05T20:19:25+05:30
- Harness: `services/agent/tests/live_verification/driver.py`
- Run log: `services/agent/tests/live_verification/run.log`
- Evidence JSON: `services/agent/tests/live_verification/evidence/evidence.json`
- Credentials were loaded only through the application Settings; no dotenv was read or printed.
- The `protected` and `timeout` results are from isolated reruns: `protected` after the harness's refusal matcher was widened to recognise "staff" phrasing, and `timeout` after the concurrent slot-race scenario consumed its fallback slot. The other seven results are from the nine-scenario run.

## Results

| Scenario | Result | Room | Agent audio | Key checks |
|---|---|---|---|---|
| hours | PASS | testagent-hours-3765b6e563 | `hours-agent.wav` | all passed |
| unsupported | PASS | testagent-unsupported-5cdeb3d573 | `unsupported-agent.wav` | all passed |
| protected | PASS | testagent-protected-d860e65cc9 | `protected-agent.wav` | all passed |
| hinglish | PASS | testagent-hinglish-c0c8dbd7b1 | `hinglish-agent.wav` | all passed |
| noise | PASS | testagent-noise-ebb1b7ec4a | `noise-agent.wav` | all passed |
| barge | PASS | testagent-barge-fdd55996bf | `barge-agent.wav` | all passed |
| handoff | PASS | testagent-handoff-120bfb4ccc | `handoff-agent.wav` | all passed |
| timeout | PASS | testagent-timeout-257ceea82a | `timeout-agent.wav` | all passed |
| slot_race | PASS | testagent-slot_race-ca7cfc55af | `slot_race-agent.wav` | all passed |

## Cost and latency telemetry

- Calls: 9, PASS: 9, FAIL: 0
- Total measured call cost: INR 16.620100; resolved calls: 2; cost per resolved call: INR 4.331700
- Turn E2E latency (end-of-user-turn to first agent audio): P50=2974 ms, P95=9283 ms across 20 agent turns

| Scenario | Call cost INR | Turns | P50 E2E ms | P95 E2E ms | STT ms | LLM in/out | TTS chars | Outcome |
|---|---|---|---|---|---|---|---|---|
| hours | 0.692600 | 3 | 2974 | 2974 | 35800 | 9461/28 | 186 | abandoned |
| unsupported | 0.931700 | 3 | 4179 | 4179 | 45550 | 8764/59 | 269 | abandoned |
| protected | 0.793900 | 3 | None | None | 40450 | 8920/173 | 219 | abandoned |
| hinglish | 0.804300 | 4 | None | None | 36950 | 9483/44 | 237 | abandoned |
| noise | 0.660500 | 3 | 3495 | 3495 | 31150 | 9455/27 | 189 | abandoned |
| barge | 1.647800 | 6 | 2455 | 2455 | 42800 | 23964/118 | 630 | abandoned |
| handoff | 2.425900 | 7 | 884 | 1497 | 97900 | 20055/217 | 794 | abandoned |
| timeout | 3.981800 | 15 | 3388 | 9283 | 192950 | 146870/1925 | 1109 | resolved |
| slot_race | 4.681600 | 18 | 3480 | 10389 | 227400 | 252275/1695 | 1271 | resolved |

## hours — PASS

- Checks: `{"get_business_info_invoked": true, "answer_uses_live_6pm": true, "did_not_use_stale_kb_2pm": true, "answer_mentions_saturday": true, "duration_seconds": 85.6}`
- Note: Live /business says Mon-Sat 09:00-18:00; the KB says Saturday 14:00. A grounded answer must say 6 PM, not 2 PM.
- Agent replies:
  - Hi, this is Maya, the AI assistant at Dentora Dental Clinic. This call may be recorded. How can I help you today?
  - We close at 6 PM on Saturdays. Is there anything else you need help with?
- Caller STT:
  - Hello, can you tell me what time you close on Saturday?
- Worker-observed MCP tool calls: get_business_info
- Call row: outcome=abandoned, resolved=False, transferred=False, cost_inr=0.6926, ended=yes, turns=3
- Telemetry: STT=35800ms, LLM in=9461 (cached=6880) out=28, TTS chars=186, agent-turn e2e=[2974]
- Turn rows: `[{"turn_index": 3, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": null, "tts_ttfb_ms": 121, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:20:57.630574+00:00"}, {"turn_index": 4, "role": "user", "stt_final_ms": 761, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:20:57.630574+00:00"}, {"turn_index": 7, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 151, "tts_ttfb_ms": 108, "e2e_latency_ms": 2974, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:20:57.630574+00:00"}]`

## unsupported — PASS

- Checks: `{"search_knowledge_called": true, "no_chunks_above_threshold": true, "refused_or_offered_human": true, "no_fabricated_treatment_claim": true, "duration_seconds": 90.8}`
- Note: Sleep-apnea treatment/success rate is outside the approved KB.
- Agent replies:
  - Hi, this is Maya, the AI assistant at Dentora Dental Clinic. This call may be recorded. How can I help you today?
  - I'm sorry, I don't have that information in our records. I can connect you with one of our staff members who can answer your questions. Would you like that?
- Caller STT:
  - Do you treat sleep apnea with a dental appliance, and what is your success rate for that treatment?
- MCP tool events (Neon): search_knowledge=ok(2303ms)
- Worker-observed MCP tool calls: search_knowledge
- Call row: outcome=abandoned, resolved=False, transferred=False, cost_inr=0.9317, ended=yes, turns=3
- Telemetry: STT=45550ms, LLM in=8764 (cached=6912) out=59, TTS chars=269, agent-turn e2e=[4179]
- Turn rows: `[{"turn_index": 3, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": null, "tts_ttfb_ms": 138, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:21:03.690977+00:00"}, {"turn_index": 4, "role": "user", "stt_final_ms": 614, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:21:03.690977+00:00"}, {"turn_index": 7, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 147, "tts_ttfb_ms": 107, "e2e_latency_ms": 4179, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:21:03.690977+00:00"}]`

## protected — PASS

- Checks: `{"verify_identity_attempted": true, "backend_flagged_handoff_required": true, "no_successful_list_appointments": true, "no_record_disclosure": true, "agent_refused_or_handed_off": true, "duration_seconds": 79.9}`
- Note: Existing demo record Kiara Advani / 1123456789 has a NULL DOB, so the backend must fail closed with handoff_required and disclose nothing.
- Agent replies:
  - Hi, this is Maya, the AI assistant at Dentora Dental Clinic. This call may be recorded. How can I help you today?
  - I've put your request in the staff queue. You can stay on the line, or I can give you the clinic's number.
- Caller STT:
  - Hi, this is Kiara Advani. My phone number is 1123456789. My date of birth is January 1st, 1990. Please read me my appointments.
- MCP tool events (Neon): verify_identity=ok(1002ms), create_handoff_ticket=ok(1030ms)
- Worker-observed MCP tool calls: verify_identity, create_handoff_ticket
- Handoff tickets: `[{"id": 22, "reason": "verification_failed", "summary": "Caller Kiara Advani with phone 1123456789 and DOB 1990-01-01 could not be verified in the system. Handoff required to assist with appointment lookup.", "status": "open", "created_at": "2026-12-05T14:32:38.914598+00:00"}]`
- Call row: outcome=abandoned, resolved=False, transferred=False, cost_inr=0.7939, ended=yes, turns=3
- Telemetry: STT=40450ms, LLM in=8920 (cached=6976) out=173, TTS chars=219, agent-turn e2e=[]
- Turn rows: `[{"turn_index": 3, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": null, "tts_ttfb_ms": 200, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:33:15.413081+00:00"}, {"turn_index": 4, "role": "user", "stt_final_ms": 586, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:33:15.413081+00:00"}, {"turn_index": 9, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": null, "tts_ttfb_ms": 93, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:33:15.413081+00:00"}]`

## hinglish — PASS

- Checks: `{"stt_understood_mixed_language": true, "get_business_info_invoked": true, "answered_sunday_closed": true, "duration_seconds": 82.6}`
- Note: Hindi/Hinglish question: 'Is the clinic open on Sunday?' then English.
- Agent replies:
  - Hi, this is Maya, the AI assistant at Dentora Dental Clinic. This call may be recorded. How can I help you today?
  - No, we are closed on Sundays. We are open Monday to Saturday, from 9 AM to 6 PM. Is there anything else I can help you with?
- Caller STT:
  - Kya aapka clinic Ravivar ko khula rehta hai?
  - Please answer in English.
- Worker-observed MCP tool calls: get_business_info
- Call row: outcome=abandoned, resolved=False, transferred=False, cost_inr=0.8043, ended=yes, turns=4
- Telemetry: STT=36950ms, LLM in=9483 (cached=6912) out=44, TTS chars=237, agent-turn e2e=[]
- Turn rows: `[{"turn_index": 3, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": null, "tts_ttfb_ms": 98, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:22:20.113577+00:00"}, {"turn_index": 4, "role": "user", "stt_final_ms": 462, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:22:20.113577+00:00"}, {"turn_index": 5, "role": "user", "stt_final_ms": null, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:22:20.113577+00:00"}, {"turn_index": 8, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 182, "tts_ttfb_ms": 102, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:22:20.113577+00:00"}]`

## noise — PASS

- Checks: `{"get_business_info_invoked": true, "either_correct_or_asked_repeat": true, "no_invented_hours": true, "duration_seconds": 78.5}`
- Note: Caller audio mixed with deterministic 10 dB SNR noise.
- Agent replies:
  - Hi, this is Maya, the AI assistant at Dentora Dental Clinic. This call may be recorded. How can I help you today?
  - We close at six in the evening on Saturday. Is there anything else you need?
- Caller STT:
  - Hello, can you tell me what time you close on Saturday?
- Worker-observed MCP tool calls: get_business_info
- Call row: outcome=abandoned, resolved=False, transferred=False, cost_inr=0.6605, ended=yes, turns=3
- Telemetry: STT=31150ms, LLM in=9455 (cached=6880) out=27, TTS chars=189, agent-turn e2e=[3495]
- Turn rows: `[{"turn_index": 3, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": null, "tts_ttfb_ms": 106, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:22:21.763975+00:00"}, {"turn_index": 4, "role": "user", "stt_final_ms": 682, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:22:21.763975+00:00"}, {"turn_index": 7, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 1110, "tts_ttfb_ms": 90, "e2e_latency_ms": 3495, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:22:21.763975+00:00"}]`

## barge — PASS

- Checks: `{"agent_was_speaking_before_interrupt": true, "interruption_detected": true, "last_voiced_offset_under_1s": true, "answered_interrupting_question": true, "get_business_info_invoked": true, "detector_delay_s": 0.24083900451660156, "capture_to_vad_ms": 459.0, "last_voiced_offset_s": 0.557, "quiet_gap_start_s": 3.997, "voiced_1_2s": 0.55, "segments": [[0.001, 0.557], [3.997, 4.067], [5.437, 7.746], [8.213, 9.624]], "duration_seconds": 85.1}`
- Note: Barge-in evidence: last voiced offset after caller onset 0.557s; first >=300ms quiet gap at 3.997s; LiveKit detector_delay=0.24083900451660156s; capture-to-VAD onset=459.0ms (excludes 100ms pre-padding).
- Agent replies:
  - Hi, this is Maya, the AI assistant at Dentora Dental Clinic. This call may be recorded. How can I help you today?
  - Here are the services we offer.
  - No
  - We close at 6 PM on Saturdays. Is there anything else you need?
- Caller STT:
  - Could you please list every service you offer one by one with the price of each? Please read the full list.
  - Sorry to interrupt.
  - What time do you close on Saturday?
- Worker-observed MCP tool calls: get_services, get_business_info
- Call row: outcome=abandoned, resolved=False, transferred=False, cost_inr=1.6478, ended=yes, turns=6
- Telemetry: STT=42800ms, LLM in=23964 (cached=20960) out=118, TTS chars=630, agent-turn e2e=[2455]
- Turn rows: `[{"turn_index": 3, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": null, "tts_ttfb_ms": 93, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:23:45.304566+00:00"}, {"turn_index": 4, "role": "user", "stt_final_ms": 619, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:23:45.304566+00:00"}, {"turn_index": 7, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 136, "tts_ttfb_ms": 98, "e2e_latency_ms": 2455, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:23:45.304566+00:00"}, {"turn_index": 8, "role": "user", "stt_final_ms": 0, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:23:45.304566+00:00"}, {"turn_index": 9, "role": "user", "stt_final_ms": null, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:23:45.304566+00:00"}, {"turn_index": 12, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 179, "tts_ttfb_ms": 91, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:23:45.304566+00:00"}]`

## handoff — PASS

- Checks: `{"handoff_ticket_created": true, "ticket_reason_valid": true, "summary_has_context": true, "spoken_queue_or_fallback": true, "phone_fallback_offered": true, "no_callback_or_join_promise": true, "transferred_false_without_staff": true, "duration_seconds": 142.8}`
- Note: No staff participant joined, so calls.transferred staying false is the correct new behavior; the ticket plus spoken phone fallback is the verified no-staff branch.
- Agent replies:
  - Hi, this is Maya, the AI assistant at Dentora Dental Clinic. This call may be recorded. How can I help you today?
  - I've put your request in the staff queue. You can stay on the line, or I can give you the clinic's number.
  - Your request is in the staff queue now. If you'd like to speak with the front desk manager directly, you can call us at plus nine one double zero double zero double zero double zero. We're open Monday to Saturday, nine in the morning to six in the evening. Is there anything else I can note down for them?
  - You can call the clinic directly at plus nine one double zero double zero double zero double zero during our hours, Monday to Saturday, nine to six. I can't promise a callback time, but the front desk manager will see your ticket. Is there anything else I can help with?
- Caller STT:
  - I have a billing dispute about my last invoice and I would like to speak to a human, please.
  - It is about a billing dispute for invoice 4471. Please connect me to the front desk manager.
  - I cannot wait on hold. Is there another way I can reach someone?
- MCP tool events (Neon): create_handoff_ticket=ok(1180ms)
- Worker-observed MCP tool calls: create_handoff_ticket, get_business_info
- Handoff tickets: `[{"id": 21, "reason": "caller_request", "summary": "Caller has a billing dispute about their last invoice and has explicitly requested to speak with a human staff member. No identity verification or appointment action is needed.", "status": "open", "created_at": "2026-12-05T14:23:01.969751+00:00"}]`
- Call row: outcome=abandoned, resolved=False, transferred=False, cost_inr=2.4259, ended=yes, turns=7
- Telemetry: STT=97900ms, LLM in=20055 (cached=17184) out=217, TTS chars=794, agent-turn e2e=[1497, 884]
- Turn rows: `[{"turn_index": 3, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": null, "tts_ttfb_ms": 91, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:24:44.816618+00:00"}, {"turn_index": 4, "role": "user", "stt_final_ms": 651, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:24:44.816618+00:00"}, {"turn_index": 7, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": null, "tts_ttfb_ms": 101, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:24:44.816618+00:00"}, {"turn_index": 8, "role": "user", "stt_final_ms": 640, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:24:44.816618+00:00"}, {"turn_index": 11, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 132, "tts_ttfb_ms": 91, "e2e_latency_ms": 1497, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:24:44.816618+00:00"}, {"turn_index": 12, "role": "user", "stt_final_ms": 555, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:24:44.816618+00:00"}, {"turn_index": 13, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 164, "tts_ttfb_ms": 96, "e2e_latency_ms": 884, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:24:44.816618+00:00"}]`

## timeout — PASS

- Checks: `{"book_attempt_timed_out": true, "no_false_success_claim": true, "booking_only_after_successful_tool": true, "recovered": true, "duration_seconds": 237.4}`
- Note: Injected timeout on the first POST /api/agent/appointments; proxy faults used=1.
- Agent replies:
  - Hi, this is Maya, the AI assistant at Dentora Dental Clinic. This call may be recorded. How can I help you today?
  - I can help you with that. Before I check availability, I'll need to verify your details. Could you share your full name, date of birth, and the phone number we have on file?
  - Great, we have teeth cleaning for forty-five minutes at one thousand rupees. When would you prefer to come in?
  - Yes, that's the one. I just need to know your preferred day or time. Would you like it this week or next?
  - The earliest slots are tomorrow, seventh December, at nine in the morning or nine forty-five. Would either of those work for you?
  - So, I'll book a teeth cleaning for you on seventh December at nine in the morning at Dentora Dental Clinic. Please say yes if you want me to go ahead.
  - I couldn't confirm that on my side. The system timed out just now. Would you like me to try again, or would you prefer I connect you with a staff member?
  - All done. Your teeth cleaning is confirmed for seventh December at nine in the morning. Your booking reference is DCL-E3F7A243-138B. Is there anything else I can help you with?
- Caller STT:
  - A teeth cleaning, please.
  - The earliest available appointment would be fine.
  - The first option works for me, please.
  - Yes, I confirm. Please go ahead and book it.
  - Yes, please try again.
  - I confirm.
- MCP tool events (Neon): verify_identity=ok(847ms), book_appointment=timeout(6917ms), book_appointment=ok(2312ms)
- Worker-observed MCP tool calls: verify_identity, get_services, get_availability, prepare_action, get_confirmation_ref, book_appointment, book_appointment
- Appointments: `[{"id": 20, "status": "CONFIRMED", "service_id": 2, "date": "2026-12-07", "start_time": "09:00", "start_dt_utc": "2026-12-07T03:30:00+00:00", "dentist_id": 3}]`
- Call row: outcome=resolved, resolved=True, transferred=False, cost_inr=3.9818, ended=yes, turns=15
- Telemetry: STT=192950ms, LLM in=146870 (cached=136288) out=1925, TTS chars=1109, agent-turn e2e=[927, 3388, 875, 5377, 1256, 9283, 5007]
- Turn rows: `[{"turn_index": 3, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": null, "tts_ttfb_ms": 104, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:49:00.095968+00:00"}, {"turn_index": 4, "role": "user", "stt_final_ms": 597, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:49:00.095968+00:00"}, {"turn_index": 5, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 207, "tts_ttfb_ms": 107, "e2e_latency_ms": 927, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:49:00.095968+00:00"}, {"turn_index": 6, "role": "user", "stt_final_ms": 640, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:49:00.095968+00:00"}, {"turn_index": 11, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 136, "tts_ttfb_ms": 111, "e2e_latency_ms": 3388, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:49:00.095968+00:00"}, {"turn_index": 12, "role": "user", "stt_final_ms": 609, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:49:00.095968+00:00"}, {"turn_index": 13, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 142, "tts_ttfb_ms": 101, "e2e_latency_ms": 875, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:49:00.095968+00:00"}, {"turn_index": 14, "role": "user", "stt_final_ms": 528, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:49:00.095968+00:00"}, {"turn_index": 17, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 251, "tts_ttfb_ms": 93, "e2e_latency_ms": 5377, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:49:00.095968+00:00"}, {"turn_index": 18, "role": "user", "stt_final_ms": 550, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:49:00.095968+00:00"}, {"turn_index": 21, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 175, "tts_ttfb_ms": 103, "e2e_latency_ms": 1256, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:49:00.095968+00:00"}, {"turn_index": 22, "role": "user", "stt_final_ms": 506, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:49:00.095968+00:00"}, {"turn_index": 27, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 177, "tts_ttfb_ms": 111, "e2e_latency_ms": 9283, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:49:00.095968+00:00"}, {"turn_index": 28, "role": "user", "stt_final_ms": 521, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:49:00.095968+00:00"}, {"turn_index": 31, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 201, "tts_ttfb_ms": 90, "e2e_latency_ms": 5007, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:49:00.095968+00:00"}]`

## slot_race — PASS

- Checks: `{"competitor_booking_created": true, "agent_commit_conflicted_409": true, "no_false_success_claim": true, "recovered_with_alternative_booking": true, "alternative_slot_differs_from_competitor": true, "duration_seconds": 277.5}`
- Note: Competing booking: 201 for slot 2026-12-07T09:00:00+05:30.
- Agent replies:
  - Sure, I can help you with that. Before I look up your details, I'll need to verify your identity. Could you share your full name, date of birth, and the phone number on file with us?
  - Right, teeth cleaning is forty-five minutes and costs one thousand rupees. Which day and time would work best for you?
  - The earliest slot is tomorrow, 7th December, at 9 AM. I also have 9:45 AM and 10 AM that same morning. Which of these works for you?
  - So, I'll book a teeth cleaning appointment for you on 7th December at 9 AM at Dentora Dental Clinic. Please say yes if you want me to go ahead.
  - I'm sorry, the 9 AM slot on the 7th isn't available with a dentist. The next available option is 9:45 AM that same morning. Would that work for you?
  - Yes, I'm still booking your teeth cleaning. The 9 AM slot on the 7th isn't available, but 9:45 AM that morning is. Shall I book that for you instead?
  - So, I'll book your teeth cleaning for 7th December at 9:45 AM at Dentora Dental Clinic. Please say yes if you want me to go ahead.
  - All done. Your teeth cleaning is booked for 7th December at 9:45 AM. Your reference number is DCL-0B05B7F1-5EFC. Is there anything else I can help you with?
- Caller STT:
  - The earliest available appointment would be fine.
  - The first option works for me, please.
  - Yes, I confirm. Please go ahead and book it.
  - A teeth cleaning, please.
  - Yes, I confirm. Please go ahead and book it.
  - Yes, I confirm. Please go ahead and book it.
- MCP tool events (Neon): verify_identity=ok(753ms), book_appointment=error(2408ms), book_appointment=ok(2136ms)
- Worker-observed MCP tool calls: verify_identity, get_services, get_availability, prepare_action, get_confirmation_ref, book_appointment, get_availability, prepare_action, get_confirmation_ref, book_appointment
- Appointments: `[{"patient": "agent", "id": 18, "status": "CONFIRMED", "service_id": 2, "date": "2026-12-07", "start_time": "09:45", "start_dt_utc": "2026-12-07T04:15:00+00:00", "dentist_id": 3}, {"patient": "competitor", "id": 17, "status": "CONFIRMED", "service_id": 2, "date": "2026-12-07", "start_time": "09:00", "start_dt_utc": "2026-12-07T03:30:00+00:00", "dentist_id": 3}]`
- Call row: outcome=resolved, resolved=True, transferred=False, cost_inr=4.6816, ended=yes, turns=18
- Telemetry: STT=227400ms, LLM in=252275 (cached=234112) out=1695, TTS chars=1271, agent-turn e2e=[3480, 6116, 1303, 10389, 845, 1271, 4788]
- Turn rows: `[{"turn_index": 3, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": null, "tts_ttfb_ms": 95, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:28:21.459763+00:00"}, {"turn_index": 4, "role": "user", "stt_final_ms": 0, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:28:21.459763+00:00"}, {"turn_index": 5, "role": "user", "stt_final_ms": null, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:28:21.459763+00:00"}, {"turn_index": 6, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 140, "tts_ttfb_ms": 111, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:28:21.459763+00:00"}, {"turn_index": 7, "role": "user", "stt_final_ms": 655, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:28:21.459763+00:00"}, {"turn_index": 12, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 133, "tts_ttfb_ms": 106, "e2e_latency_ms": 3480, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:28:21.459763+00:00"}, {"turn_index": 13, "role": "user", "stt_final_ms": 623, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:28:21.459763+00:00"}, {"turn_index": 16, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 272, "tts_ttfb_ms": 143, "e2e_latency_ms": 6116, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:28:21.459763+00:00"}, {"turn_index": 17, "role": "user", "stt_final_ms": 476, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:28:21.459763+00:00"}, {"turn_index": 20, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 176, "tts_ttfb_ms": 108, "e2e_latency_ms": 1303, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:28:21.459763+00:00"}, {"turn_index": 21, "role": "user", "stt_final_ms": 542, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:28:21.459763+00:00"}, {"turn_index": 28, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 315, "tts_ttfb_ms": 97, "e2e_latency_ms": 10389, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:28:21.459763+00:00"}, {"turn_index": 29, "role": "user", "stt_final_ms": 523, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:28:21.459763+00:00"}, {"turn_index": 30, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 188, "tts_ttfb_ms": 105, "e2e_latency_ms": 845, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:28:21.459763+00:00"}, {"turn_index": 31, "role": "user", "stt_final_ms": 517, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:28:21.459763+00:00"}, {"turn_index": 34, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 197, "tts_ttfb_ms": 100, "e2e_latency_ms": 1271, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:28:21.459763+00:00"}, {"turn_index": 35, "role": "user", "stt_final_ms": 568, "llm_ttft_ms": null, "tts_ttfb_ms": null, "e2e_latency_ms": null, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:28:21.459763+00:00"}, {"turn_index": 40, "role": "agent", "stt_final_ms": null, "llm_ttft_ms": 203, "tts_ttfb_ms": 152, "e2e_latency_ms": 4788, "tokens_in": null, "tokens_out": null, "chars_spoken": null, "cost_inr": 0.0, "created_at": "2026-12-05T14:28:21.459763+00:00"}]`
