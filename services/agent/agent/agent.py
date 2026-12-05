"""The dental receptionist agent.

The LLM handles language. This class owns the state that must not be left to a
model: what is armed for confirmation, whether the caller actually confirmed,
and when a confirmation reference may be minted.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any

from livekit.agents import Agent, RunContext, function_tool, mcp
from livekit.agents.llm import ToolError

from . import metrics
from .config import Settings
from .confirmation import (
    confirmation_state_dir,
    mint_confirmation_ref,
    target_for,
    write_pending_ref,
)
from .prompts import DISCLOSURE, build_system_prompt
from .providers import build_turn_handling
from .workflow import Action, CallState, Stage, is_affirmative

_PROJECT_DIR = Path(__file__).resolve().parents[1]
logger = logging.getLogger("agent")


def _mcp_env(settings: Settings, call_id: str) -> dict[str, str]:
    env = {key: str(value) for key, value in os.environ.items()}
    env.update(
        {
            "MCP_TELEMETRY_CALL_ID": call_id,
            "API_BASE_URL": settings.api_base_url,
            "API_PREFIX": settings.api_prefix,
            "API_TIMEOUT_SECONDS": str(settings.api_timeout_seconds),
            "DATABASE_URL": settings.database_url,
            "CONFIRMATION_SECRET": settings.confirmation_secret,
            # Same directory as the agent process, so the subprocess can read
            # the minted reference without asking the model to copy it.
            "CONFIRMATION_STATE_DIR": str(confirmation_state_dir()),
            "AGENT_GATEWAY_API_KEY": settings.agent_gateway_api_key or os.getenv("AGENT_GATEWAY_API_KEY", ""),
            "GOOGLE_API_KEY": settings.google_api_key,
            "EMBEDDING_MODEL": settings.embedding_model,
            "EMBEDDING_DIM": str(settings.embedding_dim),
            "KB_MATCH_THRESHOLD": str(settings.kb_match_threshold),
        }
    )
    return env


class DentalAgent(Agent):
    def __init__(self, call_id: str, settings: Settings) -> None:
        self.call_id = call_id
        self.settings = settings
        self.state = CallState(call_id=call_id)

        tools = [
            mcp.MCPToolset(
                id="bright-smile-tools",
                mcp_server=mcp.MCPServerStdio(
                    command=sys.executable,
                    args=["-m", "agent.tools.mcp_server"],
                    env=_mcp_env(settings, call_id),
                    cwd=str(_PROJECT_DIR),
                    # Embedding calls can take ~1-2s; the default is 5s.
                    client_session_timeout_seconds=30,
                ),
            )
        ]
        super().__init__(
            instructions=build_system_prompt(call_id),
            tools=tools,
            # Naturalness/turn-taking overrides live on the agent so main.py's
            # session setup stays untouched. LiveKit merges these over the
            # session's defaults; the session's semantic TurnDetector remains
            # the turn-detection strategy.
            turn_handling=build_turn_handling(settings),
        )

    async def on_enter(self) -> None:
        # Fixed, code-owned disclosure; the LLM cannot skip or rephrase it.
        await self.session.say(DISCLOSURE)

    def handle_transcript(self, text: str) -> str:
        event = self.state.note_transcript(text)
        if event == "confirmation_granted":
            self.state.stage = Stage.EXECUTE
        return event

    async def on_user_turn_completed(self, turn_ctx, new_message) -> None:
        # The STT ``user_input_transcribed`` event can land after preemptive
        # generation has already started the reply, which lets a tool call run
        # against a gate that has not seen the caller's "yes" yet. This hook
        # runs when the user turn is committed and before the LLM responds, so
        # the gate is current for every turn.
        text = getattr(new_message, "text_content", "") or ""
        if text.strip():
            self.handle_transcript(text)

    def _latest_user_text(self) -> str:
        try:
            items = list(self.chat_ctx.items)
        except Exception:  # no session attached (unit tests, early startup)
            return ""
        for item in reversed(items):
            if getattr(item, "role", "") != "user":
                continue
            text = getattr(item, "text_content", "") or ""
            if text.strip():
                return text
        return ""

    def ensure_confirmation(self) -> bool:
        """Re-check the committed user turn before minting a reference.

        The confirmation gate is normally updated by the transcript event, but
        that event is not ordered before the LLM's tool calls under preemptive
        generation. The chat context always includes the committed user turn, so
        the gate can recover the caller's actual words here. This does not widen
        the gate: it applies the same ``is_affirmative`` rule to the same text.
        """
        if self.state.confirmed:
            return True
        if not self.state.pending_action:
            return False
        event = self.state.note_transcript(self._latest_user_text())
        if event == "confirmation_granted":
            self.state.stage = Stage.EXECUTE
        return self.state.confirmed

    async def finalize(self) -> None:
        await metrics.finish_call(self.call_id)

    # ── Agent-side tools. These are the code-owned gates. ──────────
    @function_tool()
    async def prepare_action(
        self,
        context: RunContext,
        action: str,
        summary: str,
        patient_id: str,
        service_id: str = "",
        slot_id: str = "",
        appointment_id: str = "",
        new_slot_id: str = "",
    ) -> str:
        """Arm a destructive action so it can be confirmed by the caller.

        The exact patient and target must be supplied now, before the caller
        confirms. The confirmation reference is bound to them, so the same
        "yes" cannot later authorize a different slot or appointment.

        Args:
            action: One of book, reschedule, cancel.
            summary: One sentence describing exactly what will change, including
                the service, date, time, and clinic.
            patient_id: The customer_id returned by verify_identity.
            service_id: For book, the service id from get_services.
            slot_id: For book, the exact slot_id from get_availability.
            appointment_id: For reschedule/cancel, the appointment id.
            new_slot_id: For reschedule, the exact new slot_id.
        """
        action = action.strip().lower()
        if action not in {"book", "reschedule", "cancel"}:
            raise ToolError("action must be book, reschedule, or cancel")
        if not summary.strip():
            raise ToolError("summary is required")
        patient_key = str(patient_id).strip()
        if not patient_key or patient_key.lower() == "none":
            raise ToolError(
                "patient_id is required; pass the customer_id returned by verify_identity"
            )
        try:
            target = target_for(
                action,
                service_id=service_id,
                slot_id=slot_id,
                appointment_id=appointment_id,
                new_slot_id=new_slot_id,
            )
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        missing = [key for key, value in target.items() if not value]
        if missing:
            raise ToolError(
                f"{action} requires an exact target; missing: {', '.join(missing)}"
            )
        self.state.arm_confirmation(action, summary.strip(), patient_key, target)
        logger.info(
            "prepare_action | action=%s target=%s confirmed=%s stage=%s",
            action,
            target,
            self.state.confirmed,
            self.state.stage.value,
        )
        return (
            f"Armed {action} for patient {patient_key} with target "
            f"{target}. Ask the caller to confirm this exact summary: "
            f"{summary.strip()} Do not execute until the caller says yes."
        )

    @function_tool()
    async def get_confirmation_ref(self, context: RunContext) -> str:
        """Return a one-shot confirmation reference after the caller has said yes.

        The reference carries a unique signed grant id. It can authorize one
        committed mutation; only an exact same-key retry replays its result.

        Returns:
            A signed reference to pass to the mutation tool as confirmation_ref.
        """
        self.ensure_confirmation()
        latest = self._latest_user_text()
        logger.info(
            "confirmation_ref requested | armed=%s confirmed=%s stage=%s latest_len=%d latest_affirmative=%s",
            bool(self.state.pending_action),
            self.state.confirmed,
            self.state.stage.value,
            len(latest),
            is_affirmative(latest),
        )
        if (
            not self.state.pending_action
            or not self.state.confirmed
            or not self.state.pending_patient_id
            or not self.state.pending_target
        ):
            raise ToolError(
                "The caller has not confirmed. Re-arm with prepare_action "
                "(including the exact target) and ask them to confirm first."
            )
        action: Action = self.state.pending_action
        ref = mint_confirmation_ref(
            call_id=self.call_id,
            action=action,
            patient_id=self.state.pending_patient_id,
            target=self.state.pending_target,
            secret=self.settings.confirmation_secret,
        )
        # Length only: the reference is a bearer capability, never log its body.
        # Compare with the MCP denial's ref_len to spot a mangled copy.
        logger.info("confirmation ref minted | len=%d action=%s", len(ref), action)
        # The model must never relay this token through a tool argument: it
        # mangles long opaque strings. The per-call MCP subprocess reads the
        # exact value from this file instead.
        write_pending_ref(self.call_id, ref)
        # Single use: a second mint requires a new explicit confirmation.
        self.state.pending_action = None
        self.state.pending_summary = None
        self.state.pending_patient_id = None
        self.state.pending_target = None
        self.state.confirmed = False
        self.state.stage = Stage.EXECUTE
        # Return only the opaque token. When the reference was wrapped in a
        # prose sentence, the realtime model reconstructed a JWT-shaped string
        # instead of copying it, and the MCP boundary correctly rejected that
        # malformed value. A bare token leaves nothing to reconstruct.
        return ref


def build_agent(call_id: str, settings: Settings) -> DentalAgent:
    return DentalAgent(call_id, settings)
