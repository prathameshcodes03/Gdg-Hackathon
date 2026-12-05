"""Bounded paired-audio check for the Sarvam TTS naturalness change.

The worker moves from Sarvam's default ``pace=1.0`` to the ``pace=0.95`` used
in Sarvam's own LiveKit production guide. A 0.05 pace step is close to the
provider's take-to-take timing noise, so this probe does two things:

1. Retains the actual A/B pair (pace 1.0 vs the configured pace) as WAV files
   for human listening and for root's recording consolidation.
2. Adds two deliberately wide calibration points (pace 0.75 and 1.25) and
   requires the synthesized duration to scale monotonically with pace. That is
   a bounded, robust check that the provider is honouring ``pace`` at all; it
   does not pretend that a single 0.05 step is a precise calibration.

Four requests total, one short paragraph, a hard timeout, and no writes outside
``--output-dir``. It never prints the API key or any other secret.

Run from ``services/agent``:

    python scripts/naturalness_probe.py
    python scripts/naturalness_probe.py --output-dir ./recordings/naturalness

Exit codes: 0 = both A/B clips are valid and the calibration is monotonic;
1 = missing key, provider error, silent clip, or non-monotonic calibration.
It is not part of pytest because it calls a paid provider.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import math
import sys
import wave
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import httpx

# services/agent/scripts -> services/agent
AGENT_ROOT = Path(__file__).resolve().parents[1]
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

from agent.config import Settings, get_settings  # noqa: E402

SARVAM_TTS_URL = "https://api.sarvam.ai/text-to-speech"
MAX_TEXT_CHARS = 200
DEFAULT_OUTPUT_DIR = AGENT_ROOT / "recordings" / "naturalness"
DEFAULT_TEXT = (
    "Okay, a cleaning on Friday at four. It usually takes about thirty minutes, "
    "and Doctor Rao will see you. Does that work for you?"
)
# Wide anchors, not production values: they make the pace effect larger than
# take-to-take timing noise. The 0.95 pair is the setting under test.
CALIBRATION_PACES = (0.75, 1.25)
MIN_RMS = 100


@dataclass(frozen=True)
class Clip:
    label: str
    pace: float
    duration_s: float
    bytes_len: int
    rms: float
    raw: bytes = field(repr=False)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.raw).hexdigest()

    @property
    def filename(self) -> str:
        return f"{self.label}-pace{self.pace:.2f}.wav"


def _wav_stats(raw: bytes) -> tuple[float, float]:
    """Return (duration seconds, RMS) for a mono 16-bit WAV payload."""
    with wave.open(io.BytesIO(raw), "rb") as wav:
        frames = wav.readframes(wav.getnframes())
        rate = wav.getframerate()
        channels = wav.getnchannels()
        width = wav.getsampwidth()
        duration = wav.getnframes() / rate
    if width != 2 or channels != 1:
        raise ValueError(f"expected mono 16-bit WAV, got channels={channels} width={width}")
    samples = memoryview(frames).cast("h")
    if not samples:
        return duration, 0.0
    mean_square = sum(int(sample) * int(sample) for sample in samples) / len(samples)
    return duration, math.sqrt(mean_square)


async def _synthesize(
    client: httpx.AsyncClient,
    *,
    api_key: str,
    model: str,
    speaker: str,
    language: str,
    text: str,
    label: str,
    pace: float,
) -> Clip:
    payload = {
        "target_language_code": language,
        "text": text,
        "speaker": speaker,
        "pace": pace,
        "speech_sample_rate": 24000,
        "model": model,
        "output_audio_bitrate": "128k",
        "min_buffer_size": 30,
        "max_chunk_length": 150,
        "output_audio_codec": "wav",
        "temperature": 0.6,
        "pitch": 0.0,
        "loudness": 1.0,
        "enable_preprocessing": True,
    }
    response = await client.post(
        SARVAM_TTS_URL,
        headers={"api-subscription-key": api_key, "Content-Type": "application/json"},
        json=payload,
    )
    if response.status_code != 200:
        raise RuntimeError(
            f"Sarvam TTS returned HTTP {response.status_code}: {response.text[:300]}"
        )
    body = response.json()
    audios = body.get("audios") or []
    if not audios:
        raise RuntimeError("Sarvam TTS response contained no audio")
    raw = base64.b64decode(audios[0])
    duration, rms = _wav_stats(raw)
    return Clip(
        label=label,
        pace=pace,
        duration_s=duration,
        bytes_len=len(raw),
        rms=rms,
        raw=raw,
    )


def _write_samples(
    output_dir: Path,
    *,
    text: str,
    settings: Settings,
    clips: list[Clip],
    pair_ratio: float,
) -> Path:
    """Write the WAV clips plus a secret-free JSON manifest for consolidation."""
    output_dir.mkdir(parents=True, exist_ok=True)
    entries = []
    for clip in clips:
        path = output_dir / clip.filename
        path.write_bytes(clip.raw)
        entries.append(
            {
                "label": clip.label,
                "path": str(path.resolve()),
                "pace": clip.pace,
                "duration_s": round(clip.duration_s, 6),
                "bytes": clip.bytes_len,
                "rms": round(clip.rms, 3),
                "sha256": clip.sha256,
            }
        )
    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "provider": "sarvam",
        "endpoint": SARVAM_TTS_URL,
        "text": text,
        "model": settings.sarvam_tts_model,
        "speaker": settings.sarvam_tts_speaker,
        "language": settings.sarvam_tts_language,
        "sample_rate": 24000,
        "output_audio_codec": "wav",
        "ab_pair_duration_ratio": round(pair_ratio, 6),
        "calibration_paces": list(CALIBRATION_PACES),
        "clips": entries,
    }
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest_path


async def _run(text: str, output_dir: Path) -> int:
    settings = get_settings()
    api_key = settings.sarvam_api_key.strip()
    if not api_key:
        print("skip: SARVAM_API_KEY is not configured")
        return 1

    timeout = httpx.Timeout(60.0, connect=10.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        async def synth(label: str, pace: float) -> Clip:
            return await _synthesize(
                client,
                api_key=api_key,
                model=settings.sarvam_tts_model,
                speaker=settings.sarvam_tts_speaker,
                language=settings.sarvam_tts_language,
                text=text,
                label=label,
                pace=pace,
            )

        baseline = await synth("tts-baseline", 1.0)
        improved = await synth("tts-improved", settings.sarvam_tts_pace)
        low = await synth("calibration", CALIBRATION_PACES[0])
        high = await synth("calibration", CALIBRATION_PACES[1])

    pair_ratio = improved.duration_s / baseline.duration_s if baseline.duration_s else 0.0
    low_ratio = low.duration_s / baseline.duration_s if baseline.duration_s else 0.0
    high_ratio = high.duration_s / baseline.duration_s if baseline.duration_s else 0.0

    print(f"model={settings.sarvam_tts_model} speaker={settings.sarvam_tts_speaker}")
    print(f"text={text!r}")
    for clip in (baseline, improved, low, high):
        print(
            f"{clip.label:16s} pace={clip.pace:.3f} duration={clip.duration_s:.3f}s "
            f"bytes={clip.bytes_len} rms={clip.rms:.0f}"
        )
    print(
        f"A/B ratio improved/baseline={pair_ratio:.3f}; "
        f"calibration low/baseline={low_ratio:.3f}, high/baseline={high_ratio:.3f}"
    )

    manifest_path = _write_samples(
        output_dir,
        text=text,
        settings=settings,
        clips=[baseline, improved, low, high],
        pair_ratio=pair_ratio,
    )
    print(f"samples written to {output_dir.resolve()}")
    for clip in (baseline, improved, low, high):
        print(
            f"  {output_dir.resolve() / clip.filename} "
            f"sha256={clip.sha256}"
        )
    print(f"manifest: {manifest_path.resolve()}")

    if min(clip.rms for clip in (baseline, improved, low, high)) < MIN_RMS:
        print("FAIL: at least one clip is effectively silent")
        return 1
    # The wide anchors must move in the documented direction with a clear
    # margin. If they do not, the request shape or provider behaviour drifted.
    if low_ratio < 1.10:
        print(f"FAIL: pace {CALIBRATION_PACES[0]} is not clearly slower (ratio {low_ratio:.3f})")
        return 1
    if high_ratio > 0.90:
        print(f"FAIL: pace {CALIBRATION_PACES[1]} is not clearly faster (ratio {high_ratio:.3f})")
        return 1
    if pair_ratio < 1.0:
        print(
            f"WARN: the 0.05 pace step did not lengthen this take "
            f"(ratio {pair_ratio:.3f}); it is within take-to-take noise"
        )
    print("PASS: A/B pair retained and pace calibration is monotonic")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--text",
        default=DEFAULT_TEXT,
        help=f"paragraph to synthesize (max {MAX_TEXT_CHARS} characters)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=(
            "directory for the A/B and calibration WAVs plus manifest.json "
            "(default: services/agent/recordings/naturalness)"
        ),
    )
    args = parser.parse_args()
    text = args.text.strip()
    if not text:
        print("text must not be empty")
        return 1
    if len(text) > MAX_TEXT_CHARS:
        print(f"text is {len(text)} characters; keep the probe bounded to {MAX_TEXT_CHARS}")
        return 1

    import asyncio

    return asyncio.run(_run(text, args.output_dir))


if __name__ == "__main__":
    raise SystemExit(main())
