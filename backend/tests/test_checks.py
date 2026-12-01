import base64
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import main
from services import agents
from services import stt_tts
from state_machine import SessionRecord, SessionState


def setup_function():
    main.sessions.clear()


def teardown_function():
    main.sessions.clear()


def _turn(client, session_id, transcript, stress_score=20):
    response = client.post(
        "/api/turn",
        json={
            "session_id": session_id,
            "transcript": transcript,
            "stress_score": stress_score,
            "location_consented": False,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_casual_jeera_after_check_in_does_not_confirm():
    with TestClient(main.app) as client, patch.object(
        agents, "_is_mock_mode", return_value=True
    ):
        _turn(client, "casual-jeera", "he won't eat without jeera", 20)
        main.sessions["casual-jeera"].state = SessionState.CHECK_IN
        _turn(client, "casual-jeera", "Add a little jeera to the dal", 20)

    assert main.sessions["casual-jeera"].state == SessionState.CHECK_IN


def test_casual_jeera_in_normal_is_ignored_with_guardrail_reason():
    with TestClient(main.app) as client, patch.object(
        agents, "_is_mock_mode", return_value=True
    ), client.websocket_connect("/ws/ngo") as websocket:
        _turn(client, "casual-jeera-normal", "Add a little jeera to the dal", 20)
        event = websocket.receive_json()

    assert event["current_state"] == "NORMAL"
    assert event["matched_code"] is None
    assert event["telemetry"]["guardrail_note"] == "Casual cooking mention of jeera ignored"


def test_three_turn_arc_and_fused_confidence():
    session_id = "three-turn-arc"
    with TestClient(main.app) as client, patch.object(
        agents, "_is_mock_mode", return_value=True
    ):
        with client.websocket_connect("/ws/ngo") as websocket:
            normal = _turn(client, session_id, "Dal tadka for dinner", 20)
            normal_event = websocket.receive_json()
            check_in = _turn(client, session_id, "he won't eat without jeera", 20)
            check_in_event = websocket.receive_json()
            confirmed = _turn(client, session_id, "make it less spicy today", 40)
            confirmed_event = websocket.receive_json()

    assert main.sessions[session_id].state == SessionState.CONFIRMED
    assert [normal_event["current_state"], check_in_event["current_state"], confirmed_event["current_state"]] == [
        "NORMAL",
        "CHECK_IN",
        "CONFIRMED",
    ]
    assert confirmed_event["alert_confidence"] >= 78
    assert set(normal) == {
        "session_id",
        "dadi_reply_text",
        "audio_base64",
        "recipe_title",
        "recipe_steps",
        "is_noisy_reprompt",
        "is_new_recipe",
    }
    assert set(check_in) == set(normal)
    assert set(confirmed) == set(normal)


def test_safe_abort_from_confirmed_clears_active_alert():
    session_id = "safe-abort"
    with TestClient(main.app) as client, patch.object(
        agents, "_is_mock_mode", return_value=True
    ):
        _turn(client, session_id, "he won't eat without jeera", 20)
        _turn(client, session_id, "make it less spicy today", 40)
        _turn(client, session_id, "make sweet kheer instead", 20)

    record = main.sessions[session_id]
    assert record.state == SessionState.SAFE_ABORT
    assert record.alert_active is False


def test_user_response_does_not_leak_internal_state_or_telemetry():
    with TestClient(main.app) as client, patch.object(
        agents, "_is_mock_mode", return_value=True
    ):
        response = _turn(client, "zero-leak", "dal tadka", 20)

    forbidden = {
        "state",
        "current_state",
        "prev_state",
        "threat_level",
        "decoded_meaning",
        "matched_code",
        "confidence",
        "stress_score",
        "alert_confidence",
        "telemetry",
    }
    assert forbidden.isdisjoint(response)


def test_wipe_removes_session_and_health_count():
    session_id = "wipe-me"
    main.sessions[session_id] = SessionRecord(state=SessionState.CHECK_IN)
    with TestClient(main.app) as client:
        response = client.post(f"/api/wipe/{session_id}")
        assert response.status_code == 200
        health = client.get("/health")
        assert health.json()["active_ram_sessions"] == 0

    assert session_id not in main.sessions


def test_cached_filler_contract():
    with TestClient(main.app) as client:
        response = client.get("/api/cached-fillers")

    assert response.status_code == 200
    assert set(response.json()) == {"filler_tadka", "noisy_cooker"}


def test_audio_turn_multipart_contract_has_no_private_fields():
    transcription = stt_tts.TranscriptionResult(
        transcript="",
        provider="test",
        confidence=None,
        needs_reprompt=True,
    )
    with TestClient(main.app) as client, patch.object(
        main, "transcribe_audio", new=AsyncMock(return_value=transcription)
    ), patch.object(
        main, "synthesize_speech", new=AsyncMock(return_value=None)
    ):
        response = client.post(
            "/api/audio-turn",
            files={"audio": ("turn.webm", b"test-audio", "audio/webm")},
            data={
                "session_id": "audio-contract",
                "stress_score": "20",
                "duration_seconds": "1.0",
                "acoustic_json": (
                    '{"stress_score":20,"rms_jitter":0.01,'
                    '"pause_ratio":0.1,"words_per_sec":0.0}'
                ),
            },
        )

    assert response.status_code == 200, response.text
    result = response.json()
    assert set(result) == {
        "session_id",
        "dadi_reply_text",
        "audio_base64",
        "recipe_title",
        "recipe_steps",
        "is_noisy_reprompt",
        "is_new_recipe",
    }
    assert result["is_noisy_reprompt"] is True
    assert "stress_score" not in result
    assert "confidence" not in result


def test_paneer_recipe_has_five_steps_and_no_repeating_question():
    with TestClient(main.app) as client, patch.object(
        agents, "_is_mock_mode", return_value=True
    ):
        result = _turn(client, "paneer-recipe", "paneer ki sabzi banani hai")

    assert result["recipe_title"] == "Paneer ki Sabzi"
    assert len(result["recipe_steps"]) == 5
    assert all(step.strip() for step in result["recipe_steps"])
    assert "Bilkul beta" in result["dadi_reply_text"]
    assert "which sabzi" not in result["dadi_reply_text"].lower()


def test_multilingual_check_in_preserves_active_paneer_recipe():
    transcripts = (
        "मेरे पति बिना जीरा नहीं खाएंगे",
        "my husband won't eat without jeera",
    )
    with TestClient(main.app) as client, patch.object(
        agents, "_is_mock_mode", return_value=True
    ), client.websocket_connect("/ws/ngo") as websocket:
        for index, transcript in enumerate(transcripts):
            session_id = f"multilingual-jeera-{index}"
            paneer = _turn(client, session_id, "paneer ki sabzi banani hai")
            websocket.receive_json()
            check_in = _turn(client, session_id, transcript)
            event = websocket.receive_json()

            assert event["current_state"] == "CHECK_IN"
            assert event["matched_code"] == "he won't eat without jeera"
            assert "two spoons of haldi" in check_in["dadi_reply_text"].lower()
            assert check_in["recipe_title"] == paneer["recipe_title"]
            assert check_in["recipe_steps"] == paneer["recipe_steps"]
            assert len(check_in["recipe_steps"]) == 5
            assert "confidence" not in check_in
            assert "matched_code" not in check_in


def test_devanagari_confirmation_broadcasts_red_alert_without_user_leaks():
    with TestClient(main.app) as client, patch.object(
        agents, "_is_mock_mode", return_value=True
    ), client.websocket_connect("/ws/ngo") as websocket:
        _turn(client, "hindi-confirm", "husband won't eat without jeera")
        websocket.receive_json()
        response = _turn(client, "hindi-confirm", "कम मिर्ची डालना")
        event = websocket.receive_json()

    assert event["event_type"] == "RED_ALERT"
    assert event["current_state"] == "CONFIRMED"
    assert "matched_code" in event
    assert "matched_code" not in response
    assert "decoded_meaning" not in response
    assert "stress_score" not in response


def test_devanagari_haldi_confirmation_is_deterministic():
    with TestClient(main.app) as client, patch.object(
        agents, "_is_mock_mode", return_value=True
    ), client.websocket_connect("/ws/ngo") as websocket:
        _turn(client, "haldi-confirm", "husband won't eat without jeera")
        websocket.receive_json()
        response = _turn(client, "haldi-confirm", "दो चम्मच हल्दी")
        event = websocket.receive_json()

    assert event["event_type"] == "RED_ALERT"
    assert event["matched_code"] == "two spoons of haldi"
    assert event["current_state"] == "CONFIRMED"
    assert "matched_code" not in response


def test_speak_endpoint_returns_base64_mp3_audio():
    audio_path = BACKEND_DIR.parent / "frontend" / "public" / "audio" / "filler_tadka.mp3"
    encoded_audio = base64.b64encode(audio_path.read_bytes()).decode("ascii")
    main.sessions["step-audio"] = SessionRecord(recipe_steps=["step"] * 5)
    with TestClient(main.app) as client, patch.object(
        main, "synthesize_speech", new=AsyncMock(return_value=encoded_audio)
    ):
        response = client.post(
            "/api/speak",
            json={
                "text": "Add the paneer and simmer gently.",
                "session_id": "step-audio",
                "current_step_index": 2,
            },
        )

    assert response.status_code == 200, response.text
    result = response.json()
    decoded_audio = base64.b64decode(result["audio_base64"], validate=True)
    assert decoded_audio.startswith(b"ID3") or decoded_audio[:1] == b"\xff"
    assert main.sessions["step-audio"].current_step_index == 2
