"""LiveKit worker entrypoint.

Run locally:
    python -m agent.main dev

Two operational guards live here:

* **Worker load management** — a process-wide admission limit bounds how many
  calls this worker runs at once (``MAX_CONCURRENT_CALLS_PER_WORKER``, default
  10). A dispatched call waits for a slot rather than being dropped; the wait is
  bounded (``CALL_SLOT_WAIT_TIMEOUT_SECONDS``, default 60 s), and a call that
  exceeds it proceeds anyway with a loud warning. Active and peak call counts
  are logged on every acquire/release.
* **Provider-exhaustion fallback** — the retry wrappers in ``providers.py``
  speak nothing themselves. When a provider's retries are exhausted the session
  emits an unrecoverable error; this module then speaks one short, booking-free
  apology through ``session.say`` (TTS only, no LLM) and ends the call. If TTS
  itself is the exhausted provider it logs and ends without speaking.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from dotenv import load_dotenv

# LiveKit and the provider plugins read os.environ, while pydantic-settings only
# reads the file. Export the same files before anything touches env vars.
try:
    _ROOT = Path(__file__).resolve().parents[3]
except IndexError:
    # Container image layout (/app/agent/main.py); env vars are already set.
    _ROOT = Path(__file__).resolve().parents[2]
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

from . import metrics  # noqa: E402
from .agent import DentalAgent  # noqa: E402
from .config import get_settings  # noqa: E402
from .providers import (  # noqa: E402
    build_llm,
    build_stt,
    build_tts,
    env_float,
    env_int,
    preload_plugins,
    with_retries,
)
from .workflow import EMERGENCY_MESSAGE  # noqa: E402

logger = logging.getLogger("agent")
settings = get_settings()
logging.basicConfig(level=settings.log_level.upper())

# LiveKit plugin registration is main-thread-only, and the job entrypoint runs
# on a worker thread on Windows. Import the configured provider plugins here,
# while this module is loading on the main thread, before any RTC job starts.
preload_plugins(settings)


DEFAULT_MAX_CONCURRENT_CALLS_PER_WORKER = 10
DEFAULT_CALL_SLOT_WAIT_TIMEOUT_SECONDS = 60.0
DEFAULT_FALLBACK_PLAYOUT_TIMEOUT_SECONDS = 15.0

PROVIDER_EXHAUSTION_FALLBACK_TEXT = (
    "I'm sorry, I'm having trouble responding right now. "
    "Nothing has been booked or changed. Please call the clinic back in a few minutes."
)

_PROVIDER_ERROR_TYPES = frozenset({"llm_error", "stt_error", "tts_error"})


def provider_retries_exhausted(error: Any) -> bool:
    """Whether a session error is a provider giving up after its retries."""
    return (
        getattr(error, "type", "") in _PROVIDER_ERROR_TYPES
        and getattr(error, "recoverable", True) is False
    )


@dataclass
class CallSlot:
    """One admitted call; ``release`` is idempotent across every exit path."""

    limiter: "WorkerCallLimiter"
    acquired: bool
    call_id: str = ""
    _released: bool = field(default=False, init=False)

    async def release(self) -> None:
        self.limiter._release(self)


class WorkerCallLimiter:
    """Process-wide call admission for one worker.

    The counter is a ``threading.BoundedSemaphore`` rather than an
    ``asyncio.Semaphore`` because LiveKit's thread job executor (the Windows
    default) runs each job in its own thread with its own event loop; an
    ``asyncio`` primitive cannot be shared across those loops. The semaphore
    wait is executed on the loop's default executor so the event loop keeps
    serving audio while a call is queued.
    """

    def __init__(self, *, limit: int, wait_timeout: float) -> None:
        self._limit = max(1, int(limit))
        self._wait_timeout = max(0.0, float(wait_timeout))
        self._semaphore = threading.BoundedSemaphore(self._limit)
        self._lock = threading.Lock()
        self._active = 0
        self._peak = 0

    @property
    def limit(self) -> int:
        return self._limit

    @property
    def active(self) -> int:
        with self._lock:
            return self._active

    @property
    def peak(self) -> int:
        with self._lock:
            return self._peak

    async def acquire(self, *, call_id: str = "") -> CallSlot:
        started = time.monotonic()
        acquired = await self._wait_for_slot(self._wait_timeout)
        waited = time.monotonic() - started

        with self._lock:
            self._active += 1
            self._peak = max(self._peak, self._active)
            active, peak = self._active, self._peak

        if acquired:
            logger.info(
                "call slot acquired | call=%s active=%d peak=%d limit=%d wait=%.3fs",
                call_id or "-",
                active,
                peak,
                self._limit,
                waited,
            )
        else:
            # A dispatched call is never dropped: past the bound we admit it
            # over the limit and make the overload visible in the logs.
            logger.warning(
                "call slot wait exceeded %.1fs; proceeding without a slot | "
                "call=%s active=%d peak=%d limit=%d",
                self._wait_timeout,
                call_id or "-",
                active,
                peak,
                self._limit,
            )
        return CallSlot(limiter=self, acquired=acquired, call_id=call_id)

    def _release(self, slot: CallSlot) -> None:
        with self._lock:
            if slot._released:
                return
            slot._released = True
            self._active = max(0, self._active - 1)
            active, peak = self._active, self._peak

        if slot.acquired:
            self._semaphore.release()
        logger.info(
            "call slot released | call=%s active=%d peak=%d limit=%d",
            slot.call_id or "-",
            active,
            peak,
            self._limit,
        )

    async def _wait_for_slot(self, timeout: float) -> bool:
        if timeout <= 0:
            return self._semaphore.acquire(blocking=False)

        loop = asyncio.get_running_loop()
        result: asyncio.Future[bool] = loop.create_future()

        def _deliver(acquired: bool) -> None:
            if result.cancelled():
                # The waiting task went away (job shutdown); don't leak the slot.
                if acquired:
                    self._semaphore.release()
                return
            result.set_result(acquired)

        def _worker() -> None:
            acquired = self._semaphore.acquire(blocking=True, timeout=timeout)
            try:
                loop.call_soon_threadsafe(_deliver, acquired)
            except RuntimeError:
                # The job loop closed before we could hand the result back.
                if acquired:
                    self._semaphore.release()

        executor_future = loop.run_in_executor(None, _worker)

        def _on_worker_done(fut: asyncio.Future[Any]) -> None:
            if fut.cancelled():
                return
            exc = fut.exception()
            if exc is not None and not result.done():
                result.set_exception(exc)

        executor_future.add_done_callback(_on_worker_done)

        try:
            return await result
        except asyncio.CancelledError:
            # ``_deliver`` releases the slot if the blocking acquire succeeded
            # after the caller was cancelled.
            result.cancel()
            raise


class ProviderExhaustionFallback:
    """Speak exactly one short apology after provider retries run out.

    ``say`` is expected to be ``session.say`` (text only, no LLM). ``end_call``
    tears the call down after the apology has played, or immediately when TTS
    is the unavailable provider. The message deliberately states that nothing
    was booked or changed.
    """

    def __init__(
        self,
        *,
        say: Callable[[str], Any],
        end_call: Callable[[], Any],
        text: str = PROVIDER_EXHAUSTION_FALLBACK_TEXT,
        playout_timeout: float = DEFAULT_FALLBACK_PLAYOUT_TIMEOUT_SECONDS,
    ) -> None:
        self._say = say
        self._end_call = end_call
        self._text = text
        self._playout_timeout = max(0.0, playout_timeout)
        self._spoken = False

    async def handle(self, error: Any) -> bool:
        if self._spoken or not provider_retries_exhausted(error):
            return False
        self._spoken = True

        if getattr(error, "type", "") == "tts_error":
            logger.error(
                "TTS provider retries exhausted; cannot speak a fallback, ending the call"
            )
            self._end_call_safely()
            return True

        try:
            handle = self._say(self._text)
            wait_for_playout = getattr(handle, "wait_for_playout", None)
            if wait_for_playout is not None:
                await asyncio.wait_for(
                    wait_for_playout(), timeout=self._playout_timeout or None
                )
        except Exception:
            logger.error(
                "could not speak the provider-exhaustion fallback; ending the call",
                exc_info=True,
            )
        finally:
            self._end_call_safely()
        return True

    def _end_call_safely(self) -> None:
        try:
            self._end_call()
        except Exception:
            logger.warning("could not end the call after provider exhaustion", exc_info=True)


_call_limiter = WorkerCallLimiter(
    limit=env_int(
        "MAX_CONCURRENT_CALLS_PER_WORKER",
        DEFAULT_MAX_CONCURRENT_CALLS_PER_WORKER,
        minimum=1,
    ),
    wait_timeout=env_float(
        "CALL_SLOT_WAIT_TIMEOUT_SECONDS",
        DEFAULT_CALL_SLOT_WAIT_TIMEOUT_SECONDS,
        minimum=0.0,
    ),
)

server = AgentServer()


@server.rtc_session(agent_name=settings.livekit_agent_name)
async def entrypoint(ctx: JobContext) -> None:
    # Admission happens before connect so a queued call never joins the room and
    # starts talking until this worker actually has capacity for it.
    job_id = getattr(getattr(ctx, "job", None), "id", "") or ""
    slot = await _call_limiter.acquire(call_id=job_id)
    try:
        await _run_call(ctx, slot)
    except BaseException:
        # The shutdown callback owns the slot once it is registered; release
        # here only if setup failed before that point. release() is idempotent.
        await slot.release()
        raise


async def _run_call(ctx: JobContext, slot: CallSlot) -> None:
    await ctx.connect()

    call_id = ctx.room.name or f"call-{uuid.uuid4().hex[:10]}"
    await metrics.start_call(call_id, ctx.room.name)
    logger.info("call started: %s", call_id)

    agent = DentalAgent(call_id=call_id, settings=settings)

    session = AgentSession(
        stt=with_retries(build_stt(settings)),
        llm=with_retries(build_llm(settings)),
        tts=with_retries(build_tts(settings)),
        turn_handling=TurnHandlingOptions(
            # Multimodal end-of-turn model: fewer cut-offs than VAD-only, ~300-500ms.
            turn_detection=inference.TurnDetector(),
        ),
    )

    fallback = ProviderExhaustionFallback(
        say=lambda text: session.say(text, add_to_chat_ctx=False),
        end_call=lambda: ctx.shutdown("provider retries exhausted"),
        playout_timeout=env_float(
            "PROVIDER_FALLBACK_PLAYOUT_TIMEOUT_SECONDS",
            DEFAULT_FALLBACK_PLAYOUT_TIMEOUT_SECONDS,
            minimum=0.0,
        ),
    )
    fallback_tasks: set[asyncio.Task[bool]] = set()

    @session.on("error")
    def _on_session_error(event: Any) -> None:
        # Retries report recoverable errors; only the final, unrecoverable one
        # triggers the booking-free apology and call teardown.
        error = getattr(event, "error", None)
        if not provider_retries_exhausted(error):
            return
        task = asyncio.create_task(fallback.handle(error))
        fallback_tasks.add(task)
        task.add_done_callback(fallback_tasks.discard)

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
        if event == "emergency_suspected":
            # Deterministic safety response: say the fixed emergency text now
            # instead of leaving an urgent symptom to the LLM.
            session.say(EMERGENCY_MESSAGE)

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
        # The entrypoint coroutine returns as soon as the session starts; the
        # call keeps running until the job shuts down. This callback is the
        # call-lifetime ``finally``, so it owns the admission slot.
        try:
            detach_staff_listener()
            if handoff_write is not None:
                await handoff_write
            for task in list(fallback_tasks):
                await asyncio.gather(task, return_exceptions=True)
            try:
                await session.aclose()
                await metrics.record_turns(call_id, session.history.items)
                usage = metrics.summarize_usage(session.usage, settings)
            except Exception:
                logger.warning("session telemetry collection failed", exc_info=True)
                usage = None
            await metrics.finish_call(call_id, usage)
        finally:
            await slot.release()

    ctx.add_shutdown_callback(finalize_call)

    session.on("close", detach_staff_listener)
    await session.start(room=ctx.room, agent=agent, room_options=room_io.RoomOptions(text_input=False))
    ctx.room.on("participant_connected", on_room_participant_changed)
    ctx.room.on("participant_disconnected", on_room_participant_changed)
    on_room_participant_changed()


if __name__ == "__main__":
    cli.run_app(server)
