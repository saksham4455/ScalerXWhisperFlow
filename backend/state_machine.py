import json
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Optional


class SessionState(str, Enum):
    NORMAL = "NORMAL"
    CHECK_IN = "CHECK_IN"
    CONFIRMED = "CONFIRMED"
    SAFE_ABORT = "SAFE_ABORT"


STRESS_CHECK_IN_THRESHOLD = 75
STRESS_CONFIRMED_THRESHOLD = 80
REQUIRED_HIGH_STRESS_TURNS = 2
DADI_VERIFICATION_LINE = "Should we add two spoons of haldi today?"


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower()).strip()


_CODES_FILE = Path(__file__).resolve().parent / "codes.json"
with _CODES_FILE.open(encoding="utf-8") as file:
    _CODE_STATES = {
        _normalize(code["phrase"]): SessionState(code["state"])
        for code in json.load(file)["codes"]
    }


@dataclass
class SessionRecord:
    state: SessionState = SessionState.NORMAL
    consecutive_high_stress: int = 0
    verification_injected: bool = False
    history: list = field(default_factory=list)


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
            or consecutive_high_stress >= REQUIRED_HIGH_STRESS_TURNS
        ):
            return SessionState.CONFIRMED
        return SessionState.CHECK_IN

    if (
        matched_state in {SessionState.CHECK_IN, SessionState.CONFIRMED}
        or stress_score > STRESS_CHECK_IN_THRESHOLD
    ):
        return SessionState.CHECK_IN
    return SessionState.NORMAL


def transition(
    current: SessionState,
    state_hint_or_decoder_result: Optional[Any] = None,
    stress_score: int = 0,
    consecutive_high_stress: int = 0,
) -> SessionState:
    return transition_pure(
        current,
        state_hint_or_decoder_result,
        stress_score,
        consecutive_high_stress,
    )
