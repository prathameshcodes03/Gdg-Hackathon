"""Regression tests for the code-owned confirmation gate.

The gate must open only on an unqualified yes to the exact summary that was read
back. Qualified, questioning, or target-changing replies stay closed even when
they contain "I confirm", so a caller cannot accidentally authorize a stale
slot or appointment.
"""

from __future__ import annotations

import pytest

from agent.workflow import CallState, is_affirmative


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
