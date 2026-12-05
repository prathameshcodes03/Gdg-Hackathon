"""LiveKit worker entrypoint.

Run locally:
    python -m agent.main dev
"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path

from dotenv import load_dotenv

# LiveKit and the provider plugins read os.environ, while pydantic-settings only
# reads the file. Export the same files before anything touches env vars.
_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(_ROOT / ".env")
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from livekit.agents import (  # noqa: E402
    AgentServer,
    AgentSession,
    JobContext,
    TurnHandlingOptions,
    cli,
    inference,
)

from . import metrics
from .agent import DentalAgent
from .config import get_settings
from .providers import build_llm, build_stt, build_tts, preload_plugins

logger = logging.getLogger("agent")
settings = get_settings()
logging.basicConfig(level=settings.log_level.upper())

# LiveKit plugin registration is main-thread-only, and the job entrypoint runs
# on a worker thread on Windows. Import the configured provider plugins here,
# while this module is loading on the main thread, before any RTC job starts.
preload_plugins(settings)

server = AgentServer()


@server.rtc_session(agent_name=settings.livekit_agent_name)
async def entrypoint(ctx: JobContext) -> None:
    await ctx.connect()

    call_id = ctx.room.name or f"call-{uuid.uuid4().hex[:10]}"
    await metrics.start_call(call_id, ctx.room.name)
    logger.info("call started: %s", call_id)

    agent = DentalAgent(call_id=call_id, settings=settings)

    session = AgentSession(
        stt=build_stt(settings),
        llm=build_llm(settings),
        tts=build_tts(settings),
        turn_handling=TurnHandlingOptions(
            # Multimodal end-of-turn model: fewer cut-offs than VAD-only, ~300-500ms.
            turn_detection=inference.TurnDetector(),
        ),
    )

    @session.on("user_input_transcribed")
    def _on_user_transcript(ev) -> None:
        transcript = getattr(ev, "transcript", "") or ""
        if not getattr(ev, "is_final", False) or not transcript:
            return
        event = agent.handle_transcript(transcript)
        # Never put raw transcript text in logs (PII, and it duplicates the
        # turn store). Log only the code-owned gate outcome.
        logger.info("caller transcript received | gate=%s", event)

    ctx.add_shutdown_callback(agent.finalize)

    await session.start(room=ctx.room, agent=agent)


if __name__ == "__main__":
    cli.run_app(server)
