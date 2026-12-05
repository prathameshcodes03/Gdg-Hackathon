"""Keyless regression test for the preflight Sarvam TTS probe.

The Sarvam plugin resolves its ``aiohttp.ClientSession`` from the SDK's HTTP
context, which only exists inside an agent worker job. Running the plugin from
the standalone preflight CLI therefore needs ``http_context.open()``; without it
``synthesize`` raises "Attempted to use an http session outside of a job
context". This test drives ``probe_tts`` with a fake plugin, so it needs no API
key and makes no network call, and asserts the session is bound during
synthesis and closed after the plugin's own cleanup.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

AGENT_ROOT = Path(__file__).resolve().parents[1]
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

from scripts import preflight  # noqa: E402


class _ProbeSettings:
    """Only the attributes ``probe_tts`` reads; avoids loading any dotenv file."""

    sarvam_api_key = "test-key"
    sarvam_tts_model = "bulbul:v3"
    sarvam_tts_speaker = "simran"
    sarvam_tts_language = "en-IN"

    def model_copy(self, *, update: dict[str, str]) -> "_ProbeSettings":
        clone = _ProbeSettings()
        for name, value in update.items():
            setattr(clone, name, value)
        return clone


class _FakeTTS:
    def __init__(self) -> None:
        self.session = None
        self.session_was_open_at_aclose: bool | None = None

    def synthesize(self, text: str):
        from livekit.agents.utils import http_context

        # This is the call that raised RuntimeError before the fix.
        self.session = http_context.http_session()

        async def _events():
            yield types.SimpleNamespace(frame=types.SimpleNamespace(data=b"\x00\x01"))

        return _events()

    async def aclose(self) -> None:
        assert self.session is not None
        self.session_was_open_at_aclose = not self.session.closed


async def test_probe_tts_binds_and_closes_sdk_http_context(monkeypatch) -> None:
    from agent import providers

    fake = _FakeTTS()
    monkeypatch.setattr(providers, "build_tts", lambda settings: fake)

    report = preflight.Report()
    await preflight.probe_tts(
        _ProbeSettings(),
        report,
        timeout=1.0,
        model_override=None,
        speaker_override=None,
    )

    assert report.problems == []
    assert report.warnings == []
    assert fake.session is not None
    # The plugin was closed before the SDK context released the session.
    assert fake.session_was_open_at_aclose is True
    # http_context.open() owns the session, so it is closed on exit.
    assert fake.session.closed is True
