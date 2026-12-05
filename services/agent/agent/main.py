"""LiveKit worker entrypoint.

Run locally:
    python -m agent.main dev
"""

from __future__ import annotations

import asyncio
import json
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
    room_io,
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

    staff_present = False
    handoff_write: asyncio.Task[None] | None = None

    @session.on("user_input_transcribed")
    def _on_user_transcript(ev) -> None:
        transcript = getattr(ev, "transcript", "") or ""
        if staff_present or not getattr(ev, "is_final", False) or not transcript:
            return
        event = agent.handle_transcript(transcript)
        # Never put raw transcript text in logs (PII, and it duplicates the
        # turn store). Log only the code-owned gate outcome.
        logger.info("caller transcript received | gate=%s", event)

    @session.on("function_tools_executed")
    def _on_handoff_queued(event) -> None:
        calls = event.zipped()
        if staff_present or len(calls) != 1:
            return
        call, output = calls[0]
        if call.name != "create_handoff_ticket" or output.is_error:
            return
        # LiveKit wraps the FastMCP result in one serialized MCP text block.
        try:
            result = json.loads(json.loads(output.output)["text"])
            queued = result["ok"] is True and result["data"]["status"] == "open"
        except (ValueError, TypeError, KeyError):
            return
        if queued:
            event.cancel_tool_reply()
            session.say(
                "I've put your request in the staff queue. You can stay on the line, "
                "or I can give you the clinic's number."
            )

    def on_room_participant_changed(_participant=None) -> None:
        nonlocal staff_present, handoff_write
        present = any(
            participant.identity.startswith("staff:")
            for participant in ctx.room.remote_participants.values()
        )
        if present == staff_present:
            return
        staff_present = present
        if present:
            agent.state.disarm()
            session.interrupt(force=True)
            if handoff_write is None:
                handoff_write = asyncio.create_task(metrics.mark_transferred(call_id))
        session.input.set_audio_enabled(not present)
        session.output.set_audio_enabled(not present)

    def detach_staff_listener(_event=None) -> None:
        ctx.room.off("participant_connected", on_room_participant_changed)
        ctx.room.off("participant_disconnected", on_room_participant_changed)

    async def finalize_call() -> None:
        detach_staff_listener()
        if handoff_write is not None:
            await handoff_write
        try:
            await session.aclose()
            await metrics.record_turns(call_id, session.history.items)
            usage = metrics.summarize_usage(session.usage, settings)
        except Exception:
            logger.warning("session telemetry collection failed", exc_info=True)
            usage = None
        await metrics.finish_call(call_id, usage)

    ctx.add_shutdown_callback(finalize_call)

    session.on("close", detach_staff_listener)
    await session.start(room=ctx.room, agent=agent, room_options=room_io.RoomOptions(text_input=False))
    ctx.room.on("participant_connected", on_room_participant_changed)
    ctx.room.on("participant_disconnected", on_room_participant_changed)
    on_room_participant_changed()


if __name__ == "__main__":
    cli.run_app(server)
