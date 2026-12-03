"""The dental receptionist agent.

The LLM handles language. This class owns the state that must not be left to a
model: what is armed for confirmation, whether the caller actually confirmed,
and when a confirmation reference may be minted.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from livekit.agents import Agent, RunContext, function_tool, mcp
from livekit.agents.llm import ToolError

from . import metrics
from .config import Settings
from .confirmation import mint_confirmation_ref
from .prompts import DISCLOSURE, build_system_prompt
from .workflow import Action, CallState, Stage

_PROJECT_DIR = Path(__file__).resolve().parents[1]


def _mcp_env(settings: Settings) -> dict[str, str]:
    env = {key: str(value) for key, value in os.environ.items()}
    env.update(
        {
            "API_BASE_URL": settings.api_base_url,
            "API_TIMEOUT_SECONDS": str(settings.api_timeout_seconds),
            "DATABASE_URL": settings.database_url,
            "CONFIRMATION_SECRET": settings.confirmation_secret,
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
                    env=_mcp_env(settings),
                    cwd=str(_PROJECT_DIR),
                    # Embedding calls can take ~1-2s; the default is 5s.
                    client_session_timeout_seconds=30,
                ),
            )
        ]
        super().__init__(
            instructions=build_system_prompt(call_id),
            tools=tools,
        )

    async def on_enter(self) -> None:
        # Fixed, code-owned disclosure; the LLM cannot skip or rephrase it.
        await self.session.say(DISCLOSURE)

    def handle_transcript(self, text: str) -> str:
        event = self.state.note_transcript(text)
        if event == "confirmation_granted":
            self.state.stage = Stage.EXECUTE
        return event

    async def finalize(self) -> None:
        await metrics.finish_call(self.call_id)

    # ── Agent-side tools. These are the code-owned gates. ──────────
    @function_tool()
    async def prepare_action(self, context: RunContext, action: str, summary: str) -> str:
        """Arm a destructive action so it can be confirmed by the caller.

        Args:
            action: One of book, reschedule, cancel.
            summary: One sentence describing exactly what will change, including
                the service, date, time, and clinic.
        """
        action = action.strip().lower()
        if action not in {"book", "reschedule", "cancel"}:
            raise ToolError("action must be book, reschedule, or cancel")
        if not summary.strip():
            raise ToolError("summary is required")
        self.state.arm_confirmation(action, summary.strip())
        return (
            f"Armed {action}. Ask the caller to confirm this exact summary: "
            f"{summary.strip()} Do not execute until the caller says yes."
        )

    @function_tool()
    async def get_confirmation_ref(self, context: RunContext) -> str:
        """Return a single-use confirmation reference after the caller has said yes.

        Returns:
            A signed reference to pass to the mutation tool as confirmation_ref.
        """
        if not self.state.pending_action or not self.state.confirmed:
            raise ToolError(
                "The caller has not confirmed. Ask them to confirm the summary first."
            )
        action: Action = self.state.pending_action
        ref = mint_confirmation_ref(
            call_id=self.call_id,
            action=action,
            secret=self.settings.confirmation_secret,
        )
        # Single use: a second mint requires a new explicit confirmation.
        self.state.pending_action = None
        self.state.pending_summary = None
        self.state.confirmed = False
        self.state.stage = Stage.EXECUTE
        return (
            f"Confirmation reference for {action}: {ref}. "
            f"Pass it as confirmation_ref, with call_id={self.call_id} and the "
            "verification_token returned by verify_identity. Only after the tool "
            "returns ok = true may you tell the caller it succeeded."
        )


def build_agent(call_id: str, settings: Settings) -> DentalAgent:
    return DentalAgent(call_id, settings)
