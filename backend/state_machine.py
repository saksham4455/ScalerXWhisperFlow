import json
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Optional

from config import settings


class SessionState(str, Enum):
    NORMAL = "NORMAL"
    CHECK_IN = "CHECK_IN"
    CONFIRMED = "CONFIRMED"
    SAFE_ABORT = "SAFE_ABORT"


STRESS_CHECK_IN_THRESHOLD = settings.stress_check_in_threshold
STRESS_CONFIRMED_THRESHOLD = settings.stress_confirmed_threshold
REQUIRED_HIGH_STRESS_TURNS = settings.required_high_stress_turns
DADI_VERIFICATION_LINE = "बेटा, should we add two spoons of haldi today?"


def _normalize(text: str) -> str:
    text = re.sub(r"[^\w\s]", " ", text.lower(), flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


_CODES_FILE = Path(__file__).resolve().parent / "codes.json"
with _CODES_FILE.open(encoding="utf-8") as file:
    _CODE_STATES = {
        _normalize(phrase): SessionState(code["state"])
        for code in json.load(file)["codes"]
        for phrase in (
            code.get("phrases", [])
            + code.get("keywords", [])
            + [code["phrase"], code.get("id", "")]
        )
        if phrase
    }


@dataclass
class SessionRecord:
    state: SessionState = SessionState.NORMAL
    consecutive_high_stress: int = 0
    verification_injected: bool = False
    history: list = field(default_factory=list)
    alert_active: bool = False
    active_recipe_title: Optional[str] = None
    recipe_steps: list[str] = field(default_factory=list)
    current_step_index: int = 0
    conversation_history: list[dict[str, str]] = field(default_factory=list)


def calculate_alert_confidence(code_probability: float, stress_score: int) -> int:
    probability = max(0.0, min(1.0, code_probability))
    stress = max(0, min(100, stress_score)) / 100.0
    return round((0.65 * probability + 0.35 * stress) * 100)


def guardrail_note(
    current: SessionState,
    next_state: SessionState,
    decoder_result: Any = None,
) -> str:
    reasoning = (
        decoder_result.get("reasoning")
        if isinstance(decoder_result, dict)
        else getattr(decoder_result, "reasoning", None)
    )
    if reasoning == "Casual cooking mention of jeera ignored":
        return reasoning
    if next_state == SessionState.SAFE_ABORT:
        return "Safe-abort phrase matched; active alert cleared."
    if current == SessionState.NORMAL and next_state == SessionState.NORMAL:
        return "No distress confirmed — casual cooking chat."
    if current == SessionState.CHECK_IN and next_state == SessionState.CHECK_IN:
        return "Awaiting explicit haldi/less-spicy confirmation."
    if next_state == SessionState.CONFIRMED:
        return "Confirmation threshold met while already in check-in."
    if next_state == SessionState.CHECK_IN:
        return "Coded phrase or elevated stress started a check-in."
    return "Session remains in its current state."


def _matched_code_state(decoder_result: Any) -> Optional[SessionState]:
    if decoder_result is None:
        return None
    if isinstance(decoder_result, str):
        matched_code = decoder_result
    elif isinstance(decoder_result, dict):
        matched_code = decoder_result.get("matched_code")
    else:
        matched_code = getattr(decoder_result, "matched_code", None)
    if not isinstance(matched_code, str) or not matched_code.strip():
        return None

    return _CODE_STATES.get(_normalize(matched_code))


def transition_pure(
    current: SessionState,
    decoder_result: Any = None,
    stress_score: int = 0,
    consecutive_high_stress: int = 0,
    alert_confidence: Optional[int] = None,
) -> SessionState:
    matched_state = _matched_code_state(decoder_result)

    if matched_state == SessionState.SAFE_ABORT:
        return SessionState.SAFE_ABORT
    if current == SessionState.SAFE_ABORT:
        return SessionState.NORMAL
    if current == SessionState.CONFIRMED:
        return SessionState.CONFIRMED
    if current == SessionState.CHECK_IN:
        if (
            matched_state == SessionState.CONFIRMED
            or (alert_confidence is not None and alert_confidence >= 78)
            or consecutive_high_stress >= REQUIRED_HIGH_STRESS_TURNS
        ):
            return SessionState.CONFIRMED
        return SessionState.CHECK_IN

    if (
        matched_state in {SessionState.CHECK_IN, SessionState.CONFIRMED}
        or stress_score >= STRESS_CHECK_IN_THRESHOLD
    ):
        return SessionState.CHECK_IN
    return SessionState.NORMAL


def transition(
    current: SessionState,
    state_hint_or_decoder_result: Optional[Any] = None,
    stress_score: int = 0,
    consecutive_high_stress: int = 0,
    alert_confidence: Optional[int] = None,
) -> SessionState:
    return transition_pure(
        current,
        state_hint_or_decoder_result,
        stress_score,
        consecutive_high_stress,
        alert_confidence,
    )
