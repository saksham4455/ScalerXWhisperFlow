"""5-Request Telemetry and Contract Smoke Test Harness.

Verifies:
1. NORMAL -> CHECK_IN transition
2. CHECK_IN -> CONFIRMED transition
3. False-positive blocker holds in NORMAL (stress < 70 never jumps to CONFIRMED)
4. Escalated -> SAFE_ABORT -> NORMAL transition
5. POST /api/wipe/{session_id} memory purge
Guarantees TurnResponse NEVER leaks alert, threat, code, or decoded meaning fields.
"""

import os
import sys
from pathlib import Path

# Add backend directory to path so imports resolve cleanly
backend_dir = Path(__file__).resolve().parent.parent / "backend"
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from fastapi.testclient import TestClient
from main import app, sessions
from state_machine import SessionState

FORBIDDEN_RESPONSE_FIELDS = {
    "state",
    "threat",
    "threat_level",
    "decoded_meaning",
    "matched_code",
    "alert",
    "confidence",
    "stress_score",
    "suggested_state",
    "reasoning",
}


def assert_safe_turn_response(data: dict, session_id: str) -> None:
    """Assert TurnResponse adheres strictly to the frozen cover contract."""
    assert "session_id" in data, "TurnResponse must contain 'session_id'"
    assert data["session_id"] == session_id, f"Expected session_id {session_id}, got {data['session_id']}"
    assert "dadi_reply_text" in data, "TurnResponse must contain 'dadi_reply_text'"
    assert "recipe_steps" in data, "TurnResponse must contain 'recipe_steps'"
    assert isinstance(data["recipe_steps"], list), "'recipe_steps' must be a list"

    # Strictly assert NO threat, decoded, or alert telemetry leaked to cover client
    for field in FORBIDDEN_RESPONSE_FIELDS:
        assert field not in data, (
            f"SECURITY BREACH: Sensitive field '{field}' leaked in TurnResponse payload: {data}"
        )


def run_smoke_tests():
    client = TestClient(app)
    print("\n======================================================================")
    print("STARTING 5-REQUEST TEST HARNESS FOR RASOI RADIO")
    print("======================================================================")

    # -------------------------------------------------------------------------
    # Request 1: NORMAL -> CHECK_IN Transition
    # -------------------------------------------------------------------------
    s1_id = "smoke-session-1"
    sessions.pop(s1_id, None)

    req1_payload = {
        "session_id": s1_id,
        "transcript": "he won't eat without jeera",
        "stress_score": 35,
        "location": None,
        "location_consented": False,
    }
    print("\n[REQUEST 1] Sending warning phrase: 'he won't eat without jeera' (NORMAL -> CHECK_IN)")
    resp1 = client.post("/api/turn", json=req1_payload)
    assert resp1.status_code == 200, f"Request 1 failed: {resp1.text}"
    data1 = resp1.json()
    assert_safe_turn_response(data1, s1_id)

    record1 = sessions.get(s1_id)
    assert record1 is not None, "Session record must exist in backend memory"
    assert record1.state == SessionState.CHECK_IN, (
        f"Expected state CHECK_IN after warning code, got {record1.state}"
    )
    print("  -> Passed: TurnResponse is safe and state transitioned to CHECK_IN.")

    # -------------------------------------------------------------------------
    # Request 2: CHECK_IN -> CONFIRMED Transition
    # -------------------------------------------------------------------------
    req2_payload = {
        "session_id": s1_id,
        "transcript": "make it less spicy today",
        "stress_score": 45,
        "location": None,
        "location_consented": False,
    }
    print("\n[REQUEST 2] Sending confirmation phrase from CHECK_IN: 'make it less spicy today' (CHECK_IN -> CONFIRMED)")
    resp2 = client.post("/api/turn", json=req2_payload)
    assert resp2.status_code == 200, f"Request 2 failed: {resp2.text}"
    data2 = resp2.json()
    assert_safe_turn_response(data2, s1_id)

    record2 = sessions.get(s1_id)
    assert record2.state == SessionState.CONFIRMED, (
        f"Expected state CONFIRMED after confirmation phrase, got {record2.state}"
    )
    print("  -> Passed: TurnResponse is safe and state transitioned to CONFIRMED.")

    # -------------------------------------------------------------------------
    # Request 3: False-Positive Blocker Holds in NORMAL
    # -------------------------------------------------------------------------
    s2_id = "smoke-session-fp"
    sessions.pop(s2_id, None)

    req3_payload = {
        "session_id": s2_id,
        "transcript": "make it less spicy today",
        "stress_score": 25,  # Casual stress < 70
        "location": None,
        "location_consented": False,
    }
    print("\n[REQUEST 3] Testing false-positive blocker in NORMAL with stress=25 < 70")
    resp3 = client.post("/api/turn", json=req3_payload)
    assert resp3.status_code == 200, f"Request 3 failed: {resp3.text}"
    data3 = resp3.json()
    assert_safe_turn_response(data3, s2_id)

    record3 = sessions.get(s2_id)
    assert record3.state != SessionState.CONFIRMED, (
        "False-positive blocker FAILED: Casual mention jumped directly to CONFIRMED!"
    )
    assert record3.state == SessionState.CHECK_IN, (
        f"Expected state CHECK_IN for Dadi verification, got {record3.state}"
    )
    print("  -> Passed: False-positive blocker held! State escalated to CHECK_IN only.")

    # -------------------------------------------------------------------------
    # Request 4: Escalated -> SAFE_ABORT -> NORMAL Transition
    # -------------------------------------------------------------------------
    # Use s1_id which is currently in CONFIRMED
    req4_payload = {
        "session_id": s1_id,
        "transcript": "sweet kheer",
        "stress_score": 15,
        "location": None,
        "location_consented": False,
    }
    print("\n[REQUEST 4a] Sending abort phrase from CONFIRMED: 'sweet kheer' (-> SAFE_ABORT)")
    resp4 = client.post("/api/turn", json=req4_payload)
    assert resp4.status_code == 200, f"Request 4 failed: {resp4.text}"
    data4 = resp4.json()
    assert_safe_turn_response(data4, s1_id)

    record4 = sessions.get(s1_id)
    assert record4.state == SessionState.SAFE_ABORT, (
        f"Expected state SAFE_ABORT, got {record4.state}"
    )
    print("  -> Passed: State transitioned to SAFE_ABORT.")

    print("[REQUEST 4b] Subsequent turn resetting SAFE_ABORT -> NORMAL")
    resp4b = client.post(
        "/api/turn",
        json={
            "session_id": s1_id,
            "transcript": "just making simple rotis",
            "stress_score": 10,
            "location_consented": False,
        },
    )
    assert resp4b.status_code == 200
    assert_safe_turn_response(resp4b.json(), s1_id)
    record4b = sessions.get(s1_id)
    assert record4b.state == SessionState.NORMAL, (
        f"Expected state reset to NORMAL, got {record4b.state}"
    )
    print("  -> Passed: State successfully reset back to NORMAL.")

    # -------------------------------------------------------------------------
    # Request 5: POST /api/wipe/{session_id} Memory Purge
    # -------------------------------------------------------------------------
    print(f"\n[REQUEST 5] Purging session via POST /api/wipe/{s1_id}")
    resp5 = client.post(f"/api/wipe/{s1_id}")
    assert resp5.status_code == 200, f"Request 5 failed: {resp5.text}"
    wipe_data = resp5.json()
    assert wipe_data.get("status") == "wiped"
    assert wipe_data.get("session_id") == s1_id
    assert s1_id not in sessions, f"Session {s1_id} still exists in memory after wipe!"
    print("  -> Passed: In-memory session completely wiped and purged.")

    print("\n======================================================================")
    print("ALL 5 SMOKE TEST REQUESTS PASSED WITH ZERO CONTRACT LEAKS!")
    print("======================================================================\n")


def test_smoke_5_requests():
    """Pytest entrypoint."""
    run_smoke_tests()


if __name__ == "__main__":
    run_smoke_tests()
