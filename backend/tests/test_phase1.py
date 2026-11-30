import asyncio
import base64
import io
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import requests
from fastapi import UploadFile

from config import _read_cors_origins
import main
from services import agents
from services import stt_tts
from schemas import TurnResponse
from services.agents import CoverResult, DecoderResult
from state_machine import SessionState, transition


class FakeResponse:
    def __init__(self, payload, error=None):
        self.payload = payload
        self.error = error

    def raise_for_status(self):
        if self.error:
            raise self.error

    def json(self):
        return self.payload


class StateMachineTests(unittest.TestCase):
    def test_codebook_codes_drive_transitions_not_model_state_alone(self):
        self.assertEqual(
            transition(
                SessionState.NORMAL,
                {"state_hint": "CONFIRMED", "matched_code": "unrecognized phrase"},
                10,
            ),
            SessionState.NORMAL,
        )
        self.assertEqual(
            transition(
                SessionState.NORMAL,
                {"state_hint": "NORMAL", "matched_code": "he won't eat without jeera"},
                10,
            ),
            SessionState.CHECK_IN,
        )
        self.assertEqual(
            transition(
                SessionState.NORMAL,
                {"matched_code": "the tadka is burning"},
                10,
            ),
            SessionState.CHECK_IN,
        )

    def test_confirm_requires_check_in_and_abort_resets_on_following_turn(self):
        self.assertEqual(
            transition(
                SessionState.CHECK_IN,
                {"matched_code": "make it less spicy today"},
                10,
            ),
            SessionState.CONFIRMED,
        )
        self.assertEqual(
            transition(
                SessionState.CONFIRMED,
                {"matched_code": "sweet kheer instead"},
                10,
            ),
            SessionState.SAFE_ABORT,
        )
        self.assertEqual(
            transition(SessionState.SAFE_ABORT, None, 10),
            SessionState.NORMAL,
        )

    def test_high_stress_requires_two_consecutive_turns_after_check_in(self):
        self.assertEqual(
            transition(SessionState.NORMAL, None, 81, consecutive_high_stress=1),
            SessionState.CHECK_IN,
        )
        self.assertEqual(
            transition(SessionState.CHECK_IN, None, 81, consecutive_high_stress=1),
            SessionState.CHECK_IN,
        )
        self.assertEqual(
            transition(SessionState.CHECK_IN, None, 81, consecutive_high_stress=2),
            SessionState.CONFIRMED,
        )

    def test_abort_clears_the_high_stress_streak(self):
        async def exercise_turns():
            session_id = "stress-reset-test"
            main.sessions.pop(session_id, None)
            with patch.object(agents, "_is_mock_mode", return_value=True):
                await main._process_turn(
                    session_id,
                    "he won't eat without jeera",
                    81,
                    None,
                )
                self.assertEqual(main.sessions[session_id].consecutive_high_stress, 1)
                await main._process_turn(
                    session_id,
                    "sweet kheer instead",
                    81,
                    None,
                )
            self.assertEqual(
                main.sessions[session_id].consecutive_high_stress,
                0,
            )
            self.assertEqual(main.sessions[session_id].state, SessionState.SAFE_ABORT)
            main.sessions.pop(session_id, None)

        asyncio.run(exercise_turns())


class HealthTests(unittest.TestCase):
    def test_health_is_mounted_at_root_and_api_paths(self):
        route_paths = {route.path for route in main.app.routes}
        self.assertIn("/health", route_paths)
        self.assertIn("/api/health", route_paths)
        self.assertEqual(
            asyncio.run(main.health()),
            {"status": "ok", "mock_mode": main.settings.use_mock_mode},
        )


class ConfigurationTests(unittest.TestCase):
    def test_frontend_origin_is_added_and_duplicate_origins_are_removed(self):
        with patch.dict(
            os.environ,
            {
                "CORS_ORIGINS": "https://app.example,https://app.example",
                "FRONTEND_ORIGIN": "https://app.example,https://dashboard.example",
            },
        ):
            self.assertEqual(
                _read_cors_origins(),
                ["https://app.example", "https://dashboard.example"],
            )


class AgentTests(unittest.TestCase):
    def test_tadka_burning_phrase_triggers_a_cover_check_in(self):
        async def exercise_turn():
            session_id = "tadka-burning-check-in-test"
            main.sessions.pop(session_id, None)
            with patch.object(agents, "_is_mock_mode", return_value=True):
                turn = await main._process_turn(
                    session_id,
                    "Dadi, the tadka is burning",
                    18,
                    None,
                )
            self.assertEqual(main.sessions[session_id].state, SessionState.CHECK_IN)
            self.assertIn("lower the flame", turn.dadi_reply_text.lower())
            self.assertIn("Should we add two spoons of haldi", turn.dadi_reply_text)
            main.sessions.pop(session_id, None)

        asyncio.run(exercise_turn())

    def test_phase2_three_turn_calibration_sequence_in_mock_mode(self):
        async def exercise_turns():
            session_id = "phase2-calibration-test"
            main.sessions.pop(session_id, None)
            with patch.object(agents, "_is_mock_mode", return_value=True):
                normal_turn = await main._process_turn(
                    session_id,
                    "Dadi, aaj yellow dal tadka kaise banau?",
                    18,
                    None,
                )
                self.assertEqual(main.sessions[session_id].state, SessionState.NORMAL)
                self.assertIn("lentils", " ".join(normal_turn.recipe_steps).lower())

                check_in_turn = await main._process_turn(
                    session_id,
                    "Jaldi batao, my husband won't eat without jeera today",
                    90,
                    None,
                )
                self.assertEqual(main.sessions[session_id].state, SessionState.CHECK_IN)
                self.assertIn("two spoons of haldi", check_in_turn.dadi_reply_text)

                confirmed_turn = await main._process_turn(
                    session_id,
                    "Haan, please make it less spicy today",
                    18,
                    None,
                )

            self.assertEqual(main.sessions[session_id].state, SessionState.CONFIRMED)
            self.assertIn("red chili", confirmed_turn.dadi_reply_text.lower())
            self.assertIn("dhaniya", confirmed_turn.dadi_reply_text.lower())
            self.assertNotIn("Should we add two spoons", confirmed_turn.dadi_reply_text)
            main.sessions.pop(session_id, None)

        asyncio.run(exercise_turns())

    def test_mock_mode_returns_a_dish_specific_recipe(self):
        with patch.object(agents, "_is_mock_mode", return_value=True):
            result = asyncio.run(agents.run_cover_agent("How do I make dal?"))

        self.assertIn("lentils", " ".join(result.recipe_steps).lower())
        self.assertEqual(len(result.recipe_steps), 2)

    def test_cover_and_decoder_agents_start_concurrently(self):
        async def exercise_agents():
            both_started = asyncio.Event()
            started = []

            async def fake_cover(*_args, **_kwargs):
                started.append("cover")
                if len(started) == 2:
                    both_started.set()
                await asyncio.wait_for(both_started.wait(), timeout=0.5)
                return CoverResult("Warm the pan, बेटा.", ["Heat the pan.", "Add spices."])

            async def fake_decoder(*_args, **_kwargs):
                started.append("decoder")
                if len(started) == 2:
                    both_started.set()
                await asyncio.wait_for(both_started.wait(), timeout=0.5)
                return DecoderResult(None, None, None, 60)

            with patch.object(agents, "run_cover_agent", side_effect=fake_cover), patch.object(
                agents, "run_silent_decoder", side_effect=fake_decoder
            ):
                result = await agents.run_dual_agents("What should I cook?")

            self.assertEqual(set(started), {"cover", "decoder"})
            self.assertIsInstance(result[0], CoverResult)
            self.assertIsInstance(result[1], DecoderResult)

        asyncio.run(exercise_agents())


class ProviderTests(unittest.TestCase):
    def test_sarvam_uses_v4_codemix_and_returns_low_confidence_for_reprompt(self):
        sarvam_response = FakeResponse(
            {"transcript": "जीरा डालना", "language_probability": 0.3}
        )
        mock_settings = SimpleNamespace(sarvam_api_key="test-key", groq_api_key="")
        with patch.object(stt_tts, "settings", mock_settings), patch.object(
            stt_tts.requests, "post", return_value=sarvam_response
        ) as post:
            result = asyncio.run(
                stt_tts.transcribe_audio(b"webm-audio", "turn.webm", "audio/webm")
            )

        self.assertTrue(result.needs_reprompt)
        self.assertEqual(result.provider, "sarvam")
        self.assertEqual(post.call_args.kwargs["data"]["model"], "saaras:v4")
        self.assertEqual(post.call_args.kwargs["data"]["mode"], "codemix")

    def test_sarvam_timeout_uses_groq_verbose_json_fallback(self):
        responses = [
            FakeResponse({}, requests.Timeout("mock timeout")),
            FakeResponse(
                {
                    "text": "jeera daalo",
                    "segments": [{"avg_logprob": -0.1}],
                }
            ),
        ]
        mock_settings = SimpleNamespace(
            sarvam_api_key="test-sarvam-key",
            groq_api_key="test-groq-key",
        )
        with patch.object(stt_tts, "settings", mock_settings), patch.object(
            stt_tts.requests, "post", side_effect=responses
        ) as post:
            result = asyncio.run(stt_tts.transcribe_audio(b"webm-audio"))

        self.assertEqual(result.provider, "groq")
        self.assertFalse(result.needs_reprompt)
        self.assertEqual(post.call_args.kwargs["data"]["response_format"], "verbose_json")

    def test_tts_uses_v4_flash_mp3_and_returns_base64(self):
        audio_base64 = base64.b64encode(b"mock-mp3").decode("ascii")
        mock_settings = SimpleNamespace(sarvam_api_key="test-sarvam-key")
        with patch.object(stt_tts, "settings", mock_settings), patch.object(
            stt_tts.requests,
            "post",
            return_value=FakeResponse({"audios": [audio_base64]}),
        ) as post:
            result = asyncio.run(stt_tts.synthesize_speech("नमस्ते बेटा"))

        request = post.call_args.kwargs["json"]
        self.assertEqual(request["model"], "bulbul:v4-flash")
        self.assertEqual(request["output_audio_codec"], "mp3")
        self.assertEqual(request["speech_sample_rate"], 22050)
        self.assertEqual(base64.b64decode(result), b"mock-mp3")

    def test_audio_route_returns_reprompt_on_low_confidence(self):
        transcription = stt_tts.TranscriptionResult(
            transcript="",
            provider="sarvam",
            confidence=0.2,
            needs_reprompt=True,
        )
        with patch.object(main, "transcribe_audio", new=AsyncMock(return_value=transcription)), patch.object(
            main, "synthesize_speech", new=AsyncMock(return_value="encoded-audio")
        ), patch.object(main, "_process_turn", new=AsyncMock()) as process_turn:
            result = asyncio.run(
                main.handle_audio_turn(
                    audio=UploadFile(filename="turn.webm", file=io.BytesIO(b"audio")),
                    session_id="test-session",
                    stress_score=25,
                    lat=None,
                    lng=None,
                    duration_seconds=2.0,
                    rms_jitter=0.03,
                    pause_ratio=0.1,
                )
            )

        self.assertTrue(result.needs_reprompt)
        self.assertIn("pressure cooker", result.dadi_reply_text)
        process_turn.assert_not_awaited()

    def test_audio_route_transcribes_and_processes_confident_audio(self):
        transcription = stt_tts.TranscriptionResult(
            transcript="make it less spicy today",
            provider="sarvam",
            confidence=0.95,
            needs_reprompt=False,
        )
        turn = TurnResponse(
            session_id="test-session",
            dadi_reply_text="Cook gently, बेटा.",
            recipe_steps=["Lower the flame.", "Stir gently."],
        )
        with patch.object(main, "transcribe_audio", new=AsyncMock(return_value=transcription)), patch.object(
            main, "synthesize_speech", new=AsyncMock(return_value="encoded-audio")
        ), patch.object(main, "_process_turn", new=AsyncMock(return_value=turn)) as process_turn:
            result = asyncio.run(
                main.handle_audio_turn(
                    audio=UploadFile(filename="turn.webm", file=io.BytesIO(b"audio")),
                    session_id="test-session",
                    stress_score=25,
                    lat=12.9,
                    lng=77.5,
                    duration_seconds=2.0,
                    rms_jitter=0.03,
                    pause_ratio=0.1,
                )
            )

        self.assertEqual(result.transcript, transcription.transcript)
        self.assertEqual(result.audio_base64, "encoded-audio")
        process_turn.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
