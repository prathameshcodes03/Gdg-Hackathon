"""Regression tests for the code-owned confirmation gate.

The gate must open only on an unqualified yes to the exact summary that was read
back. Qualified, questioning, or target-changing replies stay closed even when
they contain "I confirm", so a caller cannot accidentally authorize a stale
slot or appointment.
"""

from __future__ import annotations

import pytest

from agent.workflow import CallState, Stage, is_affirmative


@pytest.mark.parametrize(
    "text",
    [
        "yes",
        "yes please",
        "yes, I confirm. Please go ahead and book it.",
        "Yes, please try again. I confirm.",
        "Please use the earliest available appointment, I confirm.",
        "yes, please book it",
        "I confirm the cancellation.",
    ],
)
def test_unqualified_confirmations_open_the_gate(text: str) -> None:
    assert is_affirmative(text)


@pytest.mark.parametrize(
    "text",
    [
        "okay",
        "mm-hmm",
        "right",
        "sure",
        "yes?",
        "I confirm?",
        "Yes if it's Friday.",
        "I confirm, but I want the other slot",
        "I confirm I want a different slot",
        "yes, actually change it to Friday",
        "I confirm, but make it 3pm instead",
    ],
)
def test_qualified_replies_do_not_open_the_gate(text: str) -> None:
    assert not is_affirmative(text)


def test_changed_target_after_confirmation_word_does_not_confirm() -> None:
    state = CallState(call_id="call-test")
    state.arm_confirmation(
        "book",
        "cleaning on Friday at four",
        "patient-1",
        {"service_id": "1", "slot_id": "slot-1"},
    )

    event = state.note_transcript("I confirm, but I want the other slot")

    assert event == "none"
    assert state.confirmed is False


def test_unqualified_yes_after_arming_confirms() -> None:
    state = CallState(call_id="call-test")
    state.arm_confirmation(
        "book",
        "cleaning on Friday at four",
        "patient-1",
        {"service_id": "1", "slot_id": "slot-1"},
    )

    event = state.note_transcript("Yes, I confirm. Please go ahead and book it.")

    assert event == "confirmation_granted"
    assert state.confirmed is True


def test_rearming_the_same_target_keeps_the_callers_yes() -> None:
    state = CallState(call_id="call-test")
    target = {"service_id": "2", "slot_id": "2026-12-07T09:00:00+05:30"}
    state.arm_confirmation("book", "cleaning Monday at nine", "90", target)
    assert (
        state.note_transcript("Yes, I confirm. Please go ahead and book it.")
        == "confirmation_granted"
    )
    # The model often calls prepare_action again on the yes turn. The same
    # exact target must not revoke the confirmation that was just granted.
    state.arm_confirmation("book", "cleaning Monday at nine", "90", dict(target))
    assert state.confirmed is True
    assert state.stage is Stage.EXECUTE


def test_rearming_a_different_target_requires_a_new_yes() -> None:
    state = CallState(call_id="call-test")
    state.arm_confirmation(
        "book", "cleaning Monday at nine", "90",
        {"service_id": "2", "slot_id": "slot-09"},
    )
    state.note_transcript("Yes, I confirm. Please go ahead and book it.")
    assert state.confirmed is True
    state.arm_confirmation(
        "book", "cleaning Monday at nine forty-five", "90",
        {"service_id": "2", "slot_id": "slot-0945"},
    )
    assert state.confirmed is False
    assert state.stage is Stage.CONFIRM
