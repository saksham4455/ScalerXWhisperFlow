import asyncio
import json
from uuid import uuid4

import requests
import websockets


HTTP_BASE = "http://127.0.0.1:8000"
WS_URL = "ws://127.0.0.1:8000/ws/ngo"
TURN_RESPONSE_KEYS = {
    "session_id",
    "dadi_reply_text",
    "audio_base64",
    "recipe_title",
    "recipe_steps",
    "is_noisy_reprompt",
    "is_new_recipe",
}


async def run_smoke_check() -> None:
    session_id = f"phase0-smoke-{uuid4()}"
    async with websockets.connect(WS_URL) as websocket:
        root = requests.get(HTTP_BASE, timeout=5)
        root.raise_for_status()
        assert root.json()["status"] == "ok"

        health = requests.get(f"{HTTP_BASE}/api/health", timeout=5)
        health.raise_for_status()
        assert health.json()["status"] == "ok"
        assert isinstance(health.json()["active_ram_sessions"], int)

        fillers = requests.get(f"{HTTP_BASE}/api/cached-fillers", timeout=5)
        fillers.raise_for_status()
        assert set(fillers.json()) == {"filler_tadka", "noisy_cooker"}

        openapi = requests.get(f"{HTTP_BASE}/openapi.json", timeout=5)
        openapi.raise_for_status()
        audio_turn_schema = openapi.json()["paths"]["/api/audio-turn"]["post"]
        assert "multipart/form-data" in audio_turn_schema["requestBody"]["content"]
        assert "/api/speak" in openapi.json()["paths"]

        expected_states = (
            ("he won't eat without jeera", "CHECK_IN"),
            ("make it less spicy today", "CONFIRMED"),
            ("sweet kheer instead", "SAFE_ABORT"),
            ("What should I cook today?", "NORMAL"),
        )
        for transcript, expected_state in expected_states:
            response = requests.post(
                f"{HTTP_BASE}/api/turn",
                json={
                    "session_id": session_id,
                    "transcript": transcript,
                    "stress_score": 18,
                    "location_consented": False,
                },
                timeout=5,
            )
            response.raise_for_status()
            assert set(response.json()) == TURN_RESPONSE_KEYS
            event = json.loads(await asyncio.wait_for(websocket.recv(), timeout=5))
            assert event["session_id"] == session_id
            assert event["state"] == expected_state, event

        wipe_response = requests.post(
            f"{HTTP_BASE}/api/wipe/{session_id}",
            timeout=5,
        )
        wipe_response.raise_for_status()
        assert wipe_response.json()["status"] == "wiped"
        wipe_event = json.loads(await asyncio.wait_for(websocket.recv(), timeout=5))
        assert wipe_event["event"] == "SESSION_WIPED"
        assert wipe_event["event_type"] == "SESSION_WIPED"
        assert wipe_event["session_id"] == session_id

    print("Smoke check passed: API root, health, multipart contract, four states, response contract, and wipe.")


if __name__ == "__main__":
    asyncio.run(run_smoke_check())
