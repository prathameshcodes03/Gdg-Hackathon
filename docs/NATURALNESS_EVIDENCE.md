# Why Dentora changed its conversation timing

Dentora now answers in shorter turns, uses one question at a time, allows a
caller to finish a correction, and distinguishes brief acknowledgements from
interruptions and booking consent. The full voice path uses Sarvam. Gemini
provides the knowledge-base embeddings.

## Research applied

| Finding | Implementation | Paper |
| --- | --- | --- |
| Speakers across languages tend to minimize the gap between turns, often replying within a few hundred milliseconds. | Shorter speech endpointing and shorter agent turns give the caller a clear opportunity to respond. | [Stivers et al., PNAS 2009](https://www.pnas.org/doi/10.1073/pnas.0903616106) |
| People predict when a turn will end. A fixed period of silence is an incomplete cue. | A semantic turn detector remains active alongside speech activity detection. LiveKit can begin LLM generation before the turn fully settles. | [Levinson and Torreira, Frontiers in Psychology 2015](https://www.frontiersin.org/journals/psychology/articles/10.3389/fpsyg.2015.00731) |
| Spoken dialogue models can use context to predict turn changes and backchannels. | Adaptive interruption keeps conversational acknowledgements from acting like a new speaking turn. Booking changes still require an explicit yes after the read-back. | [Ekstedt and Skantze, SIGDIAL 2021](https://aclanthology.org/2021.sigdial-1.45/) |
| Filled pauses and self-repairs reflect planning in natural speech. | The prompt gives the caller time to finish a correction and uses the corrected detail. The assistant uses specific acknowledgements and avoids scripted filler. | [Shriberg, Journal of the International Phonetic Association 2001](https://doi.org/10.1017/S0025100301001128) |

The studies motivated which aspects to tune. The exact Sarvam settings use the
provider's WebRTC guidance as a starting point. [Sarvam LiveKit guide](https://docs.sarvam.ai/api/integration/livekit-production-best-practices)

## Settings and trade-offs

- Saaras v4 uses 300 ms of server-side silence, an 80 ms minimum speech
  segment, and a 0.5 speech-onset threshold. It receives clinic and dental
  vocabulary hints to help recognize service names.
- LiveKit has a 220 ms minimum and 2 s maximum endpointing delay, semantic
  turn detection, and adaptive interruption. Preemptive (speculative) LLM
  generation is disabled: it can start a reply, and therefore a
  `get_confirmation_ref` tool call, before the final caller transcript reaches
  the code-owned confirmation gate. The live browser booking call reproduced
  that race, so the confirmation invariant takes priority over the few hundred
  milliseconds it saves. TTS also starts only after the turn is committed, to
  avoid audible false starts.
- Bulbul v4 Flash speaks at 0.95 pace for appointment details and streams
  24 kHz PCM. The first buffer starts at 30 characters. Sentence
  boundaries and short clauses give the synthesizer clearer phrasing.
- Sarvam conversation uses temperature 0.4 and a 512-token completion cap.
  The prompt asks for one detail at a time, concise verified results, and a
  spoken read-back of the exact booking change. The code-owned gate rejects
  acknowledgements such as “okay” and “mm-hmm” as authorization.

The lower silence threshold can split a mid-sentence pause. The live scenario
tests exercise caller interruptions, short confirmations, and code-switching.
[Challenge verification](CHALLENGE_VERIFICATION.md)

The live headless runs confirmed those paths. During barge-in, audible agent
audio stopped 0.83 s after the caller's voiced onset in the nine-scenario run
(detector delay 0.30 s); an independent probe measured 0.36 s. The interrupted
TTS was aborted and the interrupting question was answered.
The Hinglish question was recognized from Devanagari speech and answered in
English from live hours. After an injected 504, the agent said it could not
confirm the change; in the isolated timeout run the caller's retry reused the
same idempotency key and confirmation grant and completed the booking. The
audio and transcripts are in the headless evidence set linked from challenge
verification.

## Paired audio verification

The same synthetic sentence and Sarvam speaker produced 7.680 s at pace 1.00
and 8.145 s at pace 0.95. The 6.1% longer recording confirms that the pace
change reached the provider. Calibration clips at 0.75 and 1.25 pace moved
duration in the expected direction. The clips demonstrate delivery and
pacing. Listener preference has not been measured.

The [`../evidence/naturalness/`](../evidence/naturalness/) folder includes
all four WAV files and a manifest.
To reproduce the comparison from `services/agent`, run the following with the
worker's usual Sarvam configuration.

```powershell
python scripts/naturalness_probe.py --output-dir recordings/naturalness
```

The agent test suite recorded 267 passed and 2 skipped. A live request also
confirmed that the conversation model accepted the generation settings.
