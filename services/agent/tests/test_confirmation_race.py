"""The gate must see a committed "yes" even if the STT event is late.

LiveKit's preemptive generation can start the reply (and its tool calls) before
the ``user_input_transcribed`` event handler runs. The worker log from the live
browser call showed ``gate=confirmation_granted`` one millisecond *after* the
final transcript, while the model was already calling get_confirmation_ref.
That ordering let the gate miss a valid confirmation and forced a handoff.

``ensure_confirmation`` re-applies the same rule to the committed user turn in
the chat context, so the tool call cannot outrun the gate.
"""

from __future__ import annotations

import pytest
from livekit.agents import llm
from livekit.agents.llm import ToolError

from agent.agent import DentalAgent
from agent.config import Settings
from agent.confirmation import verify_confirmation_ref


def _agent() -> DentalAgent:
    return DentalAgent(call_id="call-race", settings=Settings())


async def _armed(agent: DentalAgent) -> None:
    await agent.prepare_action(
        None,
        "book",
        "Teeth cleaning on Monday at nine in the morning.",
        patient_id="90",
        service_id="2",
        slot_id="2026-12-07T09:00:00+05:30",
    )


@pytest.mark.asyncio
async def test_confirmation_survives_late_stt_event() -> None:
    agent = _agent()
    await _armed(agent)
    assert agent.state.confirmed is False

    # The committed turn is in the chat context, but no transcript event has
    # reached the gate yet.
    ctx = llm.ChatContext()
    ctx.add_message(role="user", content="Yes, I confirm. Please go ahead and book it.")
    await agent.update_chat_ctx(ctx)

    ref = await agent.get_confirmation_ref(None)
    assert verify_confirmation_ref(
        ref=ref,
        call_id="call-race",
        action="book",
        patient_id="90",
        target={"service_id": "2", "slot_id": "2026-12-07T09:00:00+05:30"},
        secret=agent.settings.confirmation_secret,
    )


@pytest.mark.asyncio
async def test_late_chat_context_cannot_confirm_a_qualified_yes() -> None:
    agent = _agent()
    await _armed(agent)

    ctx = llm.ChatContext()
    ctx.add_message(role="user", content="Yes, but make it Friday instead.")
    await agent.update_chat_ctx(ctx)

    with pytest.raises(ToolError):
        await agent.get_confirmation_ref(None)
    assert agent.state.confirmed is False


@pytest.mark.asyncio
async def test_user_turn_hook_updates_the_gate() -> None:
    agent = _agent()
    await _armed(agent)

    message = llm.ChatMessage(
        role="user",
        content=["Yes, please book it."],
    )
    await agent.on_user_turn_completed(llm.ChatContext(), message)
    assert agent.state.confirmed is True


def test_pending_ref_file_roundtrip(tmp_path, monkeypatch) -> None:
    from agent.confirmation import (
        clear_pending_ref,
        read_pending_ref,
        write_pending_ref,
    )

    monkeypatch.setenv("CONFIRMATION_STATE_DIR", str(tmp_path))
    token = "body.signature"
    write_pending_ref("call-u25-abc123", token)
    assert read_pending_ref("call-u25-abc123") == token
    clear_pending_ref("call-u25-abc123")
    assert read_pending_ref("call-u25-abc123") == ""


@pytest.mark.asyncio
async def test_get_confirmation_ref_writes_the_per_call_file(tmp_path, monkeypatch) -> None:
    from agent.confirmation import read_pending_ref

    monkeypatch.setenv("CONFIRMATION_STATE_DIR", str(tmp_path))
    agent = _agent()
    await _armed(agent)
    agent.handle_transcript("Yes, I confirm. Please go ahead and book it.")
    ref = await agent.get_confirmation_ref(None)
    # The MCP subprocess reads exactly this value, so the model never copies it.
    assert read_pending_ref("call-race") == ref
