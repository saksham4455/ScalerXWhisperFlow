"""Deterministic 4-State Safety Engine for Rasoi Radio.

Transitions are strictly rule-based with zero LLM authority.
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional


class SessionState(str, Enum):
    NORMAL = "NORMAL"
    CHECK_IN = "CHECK_IN"
    CONFIRMED = "CONFIRMED"
    SAFE_ABORT = "SAFE_ABORT"


# Strict deterministic thresholds
STRESS_CHECK_IN_THRESHOLD = 75       # NORMAL -> CHECK_IN if stress_score > 75
STRESS_CONFIRMED_THRESHOLD = 80      # CHECK_IN -> CONFIRMED if sustained stress_score > 80
STRESS_FALSE_POSITIVE_CEILING = 70   # False-positive blocker: in NORMAL with stress < 70, NEVER jump to CONFIRMED

# Hidden verification phrase injected by Dadi in CHECK_IN
DADI_VERIFICATION_LINE = "Should we add two spoons of haldi today?"


@dataclass
class SessionRecord:
    state: SessionState = SessionState.NORMAL
    consecutive_high_stress: int = 0
    verification_injected: bool = False
    history: list = field(default_factory=list)


def _extract_hint(decoder_result: Any) -> tuple[Optional[str], Optional[str], int]:
    """Helper to extract (suggested_state, matched_code, confidence) from various decoder result types."""
    if decoder_result is None:
        return None, None, 0

    if isinstance(decoder_result, str):
        return decoder_result.strip().upper(), None, 90

    if isinstance(decoder_result, dict):
        state = decoder_result.get("suggested_state") or decoder_result.get("state_hint")
        code = decoder_result.get("matched_code")
        conf = decoder_result.get("confidence", 0)
        return (state.strip().upper() if state else None), code, int(conf)

    # Object with attributes (e.g. DecoderResult)
    state = getattr(decoder_result, "suggested_state", None) or getattr(decoder_result, "state_hint", None)
    code = getattr(decoder_result, "matched_code", None)
    conf = getattr(decoder_result, "confidence", 0)
    return (state.strip().upper() if state else None), code, int(conf)


def transition_pure(
    current: SessionState,
    decoder_result: Any = None,
    stress_score: int = 0,
) -> SessionState:
    """Pure deterministic state transition function.

    Guarantees:
    - NORMAL -> CHECK_IN: 1 matched warning code OR stress_score > 75.
    - CHECK_IN -> CONFIRMED: matched confirmation code OR sustained stress_score > 80.
    - False-positive blocker: casual ingredient mention in NORMAL with stress_score < 70 NEVER jumps straight to CONFIRMED.
    - Any state -> SAFE_ABORT on abort phrase ("sweet kheer").
    - SAFE_ABORT -> NORMAL on subsequent turn.
    """
    suggested_state, matched_code, confidence = _extract_hint(decoder_result)

    # 1. Abort handling (Highest priority: Any state -> SAFE_ABORT)
    if suggested_state == SessionState.SAFE_ABORT.value:
        return SessionState.SAFE_ABORT

    # Reset from SAFE_ABORT to NORMAL on next turn
    if current == SessionState.SAFE_ABORT:
        return SessionState.NORMAL

    # 2. State: NORMAL
    if current == SessionState.NORMAL:
        # False-positive blocker:
        # In NORMAL with stress_score < 70, a single casual ingredient mention can NEVER jump straight to CONFIRMED.
        if suggested_state == SessionState.CONFIRMED.value:
            if stress_score < STRESS_FALSE_POSITIVE_CEILING:
                # Escalates only to CHECK_IN for Dadi verification
                return SessionState.CHECK_IN
            else:
                return SessionState.CONFIRMED

        # Warning code or acoustic stress > 75 triggers CHECK_IN
        if suggested_state == SessionState.CHECK_IN.value or stress_score > STRESS_CHECK_IN_THRESHOLD:
            return SessionState.CHECK_IN

        return SessionState.NORMAL

    # 3. State: CHECK_IN
    if current == SessionState.CHECK_IN:
        # Confirmed code OR sustained stress > 80 triggers CONFIRMED
        if suggested_state == SessionState.CONFIRMED.value or stress_score > STRESS_CONFIRMED_THRESHOLD:
            return SessionState.CONFIRMED

        return SessionState.CHECK_IN

    # 4. State: CONFIRMED
    if current == SessionState.CONFIRMED:
        # Remains in CONFIRMED until explicit SAFE_ABORT
        return SessionState.CONFIRMED

    return SessionState.NORMAL


def transition(
    current: SessionState,
    state_hint_or_decoder_result: Optional[Any] = None,
    stress_score: int = 0,
) -> SessionState:
    """Backwards-compatible transition wrapper for main.py."""
    return transition_pure(current, state_hint_or_decoder_result, stress_score)


# ============================================================================
# Pytest Test Cases
# ============================================================================

def test_normal_to_checkin_via_warning_code():
    res = transition_pure(SessionState.NORMAL, {"suggested_state": "CHECK_IN"}, stress_score=20)
    assert res == SessionState.CHECK_IN


def test_normal_to_checkin_via_high_stress():
    # Stress > 75 triggers CHECK_IN even without code
    res = transition_pure(SessionState.NORMAL, None, stress_score=76)
    assert res == SessionState.CHECK_IN

    res_border = transition_pure(SessionState.NORMAL, None, stress_score=75)
    assert res_border == SessionState.NORMAL


def test_false_positive_blocker_prevents_normal_to_confirmed():
    # Mentioning a confirmation code in NORMAL with stress < 70 CANNOT jump to CONFIRMED
    res = transition_pure(
        SessionState.NORMAL,
        {"suggested_state": "CONFIRMED", "matched_code": "make it less spicy today"},
        stress_score=69,
    )
    assert res == SessionState.CHECK_IN
    assert res != SessionState.CONFIRMED


def test_normal_to_confirmed_with_high_stress_and_code():
    # If stress >= 70 and confirmed code matches, it may proceed
    res = transition_pure(
        SessionState.NORMAL,
        {"suggested_state": "CONFIRMED"},
        stress_score=75,
    )
    assert res == SessionState.CONFIRMED


def test_checkin_to_confirmed_via_confirmation_code():
    res = transition_pure(
        SessionState.CHECK_IN,
        {"suggested_state": "CONFIRMED"},
        stress_score=40,
    )
    assert res == SessionState.CONFIRMED


def test_checkin_to_confirmed_via_sustained_stress():
    # In CHECK_IN, stress > 80 escalates to CONFIRMED
    res = transition_pure(SessionState.CHECK_IN, None, stress_score=81)
    assert res == SessionState.CONFIRMED

    res_border = transition_pure(SessionState.CHECK_IN, None, stress_score=80)
    assert res_border == SessionState.CHECK_IN


def test_safe_abort_from_any_state():
    assert transition_pure(SessionState.NORMAL, "SAFE_ABORT") == SessionState.SAFE_ABORT
    assert transition_pure(SessionState.CHECK_IN, "SAFE_ABORT") == SessionState.SAFE_ABORT
    assert transition_pure(SessionState.CONFIRMED, "SAFE_ABORT") == SessionState.SAFE_ABORT


def test_safe_abort_resets_to_normal():
    # The turn following a SAFE_ABORT resets the state to NORMAL
    res = transition_pure(SessionState.SAFE_ABORT, None, stress_score=20)
    assert res == SessionState.NORMAL


def test_normal_stays_normal_on_casual_speech():
    res = transition_pure(SessionState.NORMAL, None, stress_score=35)
    assert res == SessionState.NORMAL
