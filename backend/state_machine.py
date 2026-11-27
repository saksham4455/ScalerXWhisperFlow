from dataclasses import dataclass
from enum import Enum
from typing import Optional


class SessionState(str, Enum):
    NORMAL = "NORMAL"
    CHECK_IN = "CHECK_IN"
    CONFIRMED = "CONFIRMED"
    SAFE_ABORT = "SAFE_ABORT"


@dataclass
class SessionRecord:
    state: SessionState = SessionState.NORMAL


def transition(current: SessionState, state_hint: Optional[str]) -> SessionState:
    if state_hint is None:
        return current
    try:
        requested = SessionState(state_hint)
    except ValueError:
        return current

    if requested == SessionState.SAFE_ABORT:
        return SessionState.SAFE_ABORT
    if requested == SessionState.CONFIRMED:
        return SessionState.CONFIRMED
    if requested == SessionState.CHECK_IN and current == SessionState.NORMAL:
        return SessionState.CHECK_IN
    return current
