"""Regression test for LiveKit plugin registration before RTC jobs.

LiveKit registers each provider plugin with ``Plugin.register_plugin`` at module
import time and raises ``RuntimeError: Plugins must be registered on the main
thread`` when that import happens off the main thread. On Windows LiveKit's
default job executor is a thread, so importing plugins lazily inside the room
entrypoint crashed dispatched jobs before the disclosure.

``agent.providers.preload_plugins`` imports the configured provider modules
while the worker module loads on the main thread; the ``build_*`` helpers then
reuse them from the job thread. This test runs in a fresh subprocess (so the
plugin modules start unimported) with explicit dummy config (so no dotenv file
or API key is read) and builds STT/LLM/TTS from a worker thread.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

AGENT_ROOT = Path(__file__).resolve().parents[1]

_SCRIPT = r"""
import json
import sys
import threading

from livekit.agents import Plugin

from agent import providers
from agent.config import Settings

settings = Settings(
    _env_file=None,
    database_url="postgresql://user:pass@127.0.0.1:5432/test",
    direct_database_url="postgresql://user:pass@127.0.0.1:5432/test",
    llm_provider=sys.argv[1],
    sarvam_api_key="test",
    google_api_key="test",
    groq_api_key="test",
)

providers.preload_plugins(settings)

result = {
    "main_thread": threading.current_thread() is threading.main_thread(),
    "plugins": sorted(plugin.title for plugin in Plugin.registered_plugins),
    "errors": [],
}


def job() -> None:
    try:
        providers.build_stt(settings)
        providers.build_llm(settings)
        providers.build_tts(settings)
    except BaseException as exc:  # noqa: BLE001 - report the original failure
        result["errors"].append(f"{type(exc).__name__}: {exc}")


thread = threading.Thread(target=job, name="livekit-job")
thread.start()
thread.join()
print(json.dumps(result))
"""


@pytest.mark.parametrize(
    ("provider", "llm_plugin"),
    [
        ("sarvam", "livekit.plugins.openai"),
        ("google", "livekit.plugins.google"),
        ("groq", "livekit.plugins.openai"),
    ],
)
def test_preload_plugins_makes_job_thread_builds_safe(
    provider: str, llm_plugin: str
) -> None:
    completed = subprocess.run(
        [sys.executable, "-c", _SCRIPT, provider],
        cwd=AGENT_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout.strip().splitlines()[-1])
    assert payload["main_thread"] is True
    assert "livekit.plugins.sarvam" in payload["plugins"]
    assert llm_plugin in payload["plugins"]
    assert payload["errors"] == []
