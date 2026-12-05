"""Code-owned conversation state and the confirmation gate."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum

Action = str  # "book" | "reschedule" | "cancel"

# Fixed, code-owned words for a suspected dental emergency. The caller is
# already on the line, so never tell them to call the clinic back; point them
# to an emergency department when the clinic is closed or cannot see them now.
EMERGENCY_MESSAGE = (
    "Please listen carefully. This may be a dental emergency, and I'm alerting "
    "the clinic team now. If the clinic is closed or cannot see you right away, "
    "please go to the nearest hospital emergency department. I can stay on the "
    "line with you."
)


class Stage(str, Enum):
    GREETING = "greeting"
    DISCLOSURE = "disclosure"
    INTENT = "intent"
    IDENTIFY = "identify"
    VERIFY = "verify"
    COLLECT = "collect"
    CONFIRM = "confirm"
    EXECUTE = "execute"
    CLOSED = "closed"
    HANDOFF = "handoff"


_CONFIRM_COMMAND = (
    r"go ahead(?: and (?:book|reschedule|cancel) it)?|do it|"
    r"(?:book|reschedule|cancel|confirm) (?:it|that)|"
    r"(?:book |cancel |reschedule )?kar (?:do|dijiye)|कर (?:दो|दीजिए)"
)
_AFFIRMATIVE = re.compile(
    rf"(?:yes|yeah|yep|yup|haan|han|हाँ|हां)"
    rf"(?:[,\s]+(?:i confirm|please|(?:{_CONFIRM_COMMAND})(?:\s+please)?))?"
    rf"(?:[,.\s]+please\s+(?:{_CONFIRM_COMMAND}))?"
    rf"|(?:please\s+)?(?:{_CONFIRM_COMMAND})(?:\s+please)?"
    # An explicit "I confirm" inside a longer, polite reply still confirms.
    # Bare acknowledgements ("okay", "mm-hmm", "right") do not contain it.
    rf"|.*\bi confirm\b.*",
    re.IGNORECASE,
)

_NEGATIVE = re.compile(
    r"\b(no|nope|nah|not now|don'?t|do not|change it|wrong|"
    r"nahi|na|mat karo|cancel that)\b",
    re.IGNORECASE,
)

# A confirmation must be an unqualified yes to the exact summary that was read
# back. Words like "but", "instead", or "different" mean the caller is still
# changing the target, so the gate must stay closed even when the utterance also
# contains "I confirm". Asking again is safe; booking the wrong slot is not.
_QUALIFIER = re.compile(
    r"\b(but|however|actually|instead|different|other|another|"
    r"change|changed|move|wait|hold on|not|except|unless|maybe|perhaps|if)\b",
    re.IGNORECASE,
)

_HUMAN = re.compile(
    r"\b(human|agent|representative|staff|person|someone|talk to|"
    r"insaan|aadmi|manager|receptionist)\b",
    re.IGNORECASE,
)

# Conservative, high-signal emergency phrases only. Routine concerns like
# "mild pain", "sensitivity", or "cleaning" must not match: a false positive
# ends the booking flow and pushes the caller to hospital advice. "pain" alone
# is deliberately not a trigger.
_EMERGENCY = re.compile(
    r"\bemergenc(?:y|ies)\b"
    r"|\burgent(?:ly)?\b"
    r"|\b(?:severe|worsening|unbearable|excruciating)\b[^.!?]{0,25}\bpain\b"
    r"|\b(?:uncontrolled|heavy|severe)\s+bleeding\b"
    r"|\b(?:face|facial|throat|neck|jaw)\b[^.!?]{0,25}\bswell(?:ing|ed|en)?\b"
    r"|\bswell(?:ing|ed|en)?\b[^.!?]{0,25}\b(?:face|facial|throat|neck)\b"
    r"|\b(?:can'?t|cannot|can not|difficulty|trouble|hard time)\b"
    r"[^.!?]{0,25}\bbreath(?:e|ing)\b"
    r"|\b(?:can'?t|cannot|can not|difficulty|trouble|hard time)\b"
    r"[^.!?]{0,25}\bswallow(?:ing)?\b"
    r"|\bknocked[- ]out\s+tooth\b"
    r"|\bdental\s+injur(?:y|ies)\b"
    r"|\bbroken\s+(?:tooth|jaw|teeth)\b"
    r"|\babscess(?:ed)?\b"
    r"|\b(?:accident|trauma)\b",
    re.IGNORECASE,
)


def is_emergency(text: str) -> bool:
    """True when the caller describes a high-signal dental emergency.

    This is code-owned so an urgent symptom never waits on LLM judgement.
    """
    return bool(text and _EMERGENCY.search(text))


@dataclass
class CallState:
    call_id: str
    stage: Stage = Stage.GREETING
    pending_action: Action | None = None
    pending_summary: str | None = None
    # Exact operation/target armed by code before the caller confirms. The
    # confirmation reference is minted from these, so a "yes" for one slot or
    # appointment cannot authorize another.
    pending_patient_id: str | None = None
    pending_target: dict[str, str] | None = None
    confirmed: bool = False
    identity_attempts: int = 0
    verification_token: str | None = None
    resolved: bool = False
    transferred: bool = False
    emergency_suspected: bool = False
    last_tool_error: str | None = None
    history: list[dict] = field(default_factory=list)

    def arm_confirmation(
        self,
        action: Action,
        summary: str,
        patient_id: str,
        target: dict[str, str],
    ) -> None:
        target = dict(target)
        # Re-arming the exact same action/patient/target must not revoke a
        # confirmation the caller already gave for it. Models routinely call
        # prepare_action again on the turn where the caller says yes; resetting
        # `confirmed` there made get_confirmation_ref refuse a valid yes on the
        # live browser call. A different target still needs a fresh yes.
        same = (
            self.pending_action == action
            and self.pending_patient_id == patient_id
            and self.pending_target == target
        )
        self.pending_action = action
        self.pending_summary = summary
        self.pending_patient_id = patient_id
        self.pending_target = target
        if same and self.confirmed:
            self.stage = Stage.EXECUTE
            return
        self.confirmed = False
        self.stage = Stage.CONFIRM

    def disarm(self) -> None:
        self.pending_action = None
        self.pending_summary = None
        self.pending_patient_id = None
        self.pending_target = None
        self.confirmed = False
        self.stage = Stage.COLLECT

    def note_transcript(self, text: str) -> str:
        """Update the gate from the final user transcript. Returns an event name."""
        # Emergency first: an urgent symptom must never be blocked behind a
        # pending "yes". Any armed operation is discarded, because the caller
        # needs hospital advice, not a booking.
        if is_emergency(text):
            self.pending_action = None
            self.pending_summary = None
            self.pending_patient_id = None
            self.pending_target = None
            self.confirmed = False
            self.emergency_suspected = True
            self.stage = Stage.HANDOFF
            return "emergency_suspected"

        if _HUMAN.search(text):
            self.stage = Stage.HANDOFF
            return "human_requested"

        if self.stage is Stage.CONFIRM and self.pending_action:
            if _NEGATIVE.search(text):
                self.disarm()
                return "confirmation_declined"
            if is_affirmative(text):
                self.confirmed = True
                self.stage = Stage.EXECUTE
                return "confirmation_granted"
        return "none"


def is_affirmative(text: str) -> bool:
    # Acknowledgements, questions, and qualified or conditional replies cannot
    # authorize a change. "I confirm, but make it Friday" confirms nothing.
    cleaned = text.strip().rstrip(".!।").strip()
    if not cleaned or "?" in cleaned or _QUALIFIER.search(cleaned):
        return False
    return bool(_AFFIRMATIVE.fullmatch(cleaned))


def is_negative(text: str) -> bool:
    return bool(_NEGATIVE.search(text))
