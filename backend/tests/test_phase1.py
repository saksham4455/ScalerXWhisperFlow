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
from services.agents import CoverResult, DecoderResult
from state_machine import (
    SessionState,
    calculate_alert_confidence,
    transition,
)


class StateMachineTests(unittest.TestCase):
    def test_turn_log_escapes_unicode_for_windows_console(self):
        async def exercise_turn():
            session_id = "unicode-console-test"
            stream = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
            try:
                with patch("sys.stdout", stream), patch.object(
                    agents, "_is_mock_mode", return_value=True
                ):
                    await main._process_turn(
                        session_id,
                        "मेरे पति बिना जीरा नहीं खाएंगे",
                        20,
                        None,
                    )
                    stream.flush()
                    output = stream.buffer.getvalue().decode("cp1252")
            finally:
                stream.close()
                main.sessions.pop(session_id, None)

            self.assertIn(r"\u092e", output)

        asyncio.run(exercise_turn())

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
            {
                "status": "ok",
                "active_ram_sessions": len(main.sessions),
                "mock_mode": main.settings.use_mock_mode,
            },
        )

    def test_alert_confidence_uses_code_and_stress_weights(self):
        self.assertEqual(calculate_alert_confidence(1.0, 100), 100)
        self.assertEqual(calculate_alert_confidence(1.0, 0), 65)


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
    def test_hinglish_codebook_aliases_match_the_canonical_phrase(self):
        with patch.object(agents, "_is_mock_mode", return_value=True):
            decoded = asyncio.run(agents.run_silent_decoder("Bina jeera"))

        self.assertEqual(decoded.matched_tier, "CHECK_IN")
        self.assertEqual(decoded.matched_code, "he won't eat without jeera")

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
            self.assertIn("lower the flame", turn.response.dadi_reply_text.lower())
            self.assertIn("should we add two spoons of haldi", turn.response.dadi_reply_text.lower())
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
                self.assertIn("dal", " ".join(normal_turn.response.recipe_steps).lower())

                check_in_turn = await main._process_turn(
                    session_id,
                    "Jaldi batao, my husband won't eat without jeera today",
                    90,
                    None,
                )
                self.assertEqual(main.sessions[session_id].state, SessionState.CHECK_IN)
                self.assertIn("two spoons of haldi", check_in_turn.response.dadi_reply_text.lower())

                confirmed_turn = await main._process_turn(
                    session_id,
                    "Haan, please make it less spicy today",
                    40,
                    None,
                )

            self.assertEqual(main.sessions[session_id].state, SessionState.CONFIRMED)
            self.assertIn("red chili", confirmed_turn.response.dadi_reply_text.lower())
            self.assertIn("dhaniya", confirmed_turn.response.dadi_reply_text.lower())
            self.assertNotIn("should we add two spoons", confirmed_turn.response.dadi_reply_text.lower())
            self.assertGreaterEqual(confirmed_turn.alert.alert_confidence, 78)
            main.sessions.pop(session_id, None)

        asyncio.run(exercise_turns())

    def test_mock_mode_returns_a_dish_specific_recipe(self):
        with patch.object(agents, "_is_mock_mode", return_value=True):
            result = asyncio.run(agents.run_cover_agent("How do I make dal?"))

        self.assertIn("dal", " ".join(result.recipe_steps).lower())
        self.assertEqual(len(result.recipe_steps), 5)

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

    def test_groq_rate_limit_falls_back_to_deterministic_agents(self):
        with patch.object(agents, "_is_mock_mode", return_value=False), patch.object(
            agents, "_get_groq_api_key", return_value="test-key"
        ), patch.object(
            agents.requests,
            "post",
            side_effect=requests.HTTPError("429 rate limit"),
        ):
            cover_result, decoder_result = asyncio.run(
                agents.run_dual_agents(
                    "Make lauki ki sabzi",
                    stress_score=20,
                )
            )

        self.assertEqual(cover_result.recipe_title, "Lauki Ki Sabzi")
        self.assertEqual(len(cover_result.recipe_steps), 5)
        self.assertEqual(decoder_result.matched_tier, "NONE")


class ProviderTests(unittest.TestCase):
    def test_mock_audio_turn_uses_reprompt_without_provider_credentials(self):
        async def exercise_turn():
            mock_settings = SimpleNamespace(
                use_mock_mode=True,
                groq_api_key="",
            )
            with patch.object(stt_tts, "settings", mock_settings):
                result = await main.handle_audio_turn(
                    audio=UploadFile(
                        filename="turn.webm",
                        file=io.BytesIO(b"mock-audio"),
                    ),
                    session_id="mock-audio-session",
                    stress_score=25,
                    lat=None,
                    lng=None,
                    duration_seconds=2.0,
                    rms_jitter=0.03,
                    pause_ratio=0.1,
                )

            self.assertTrue(result.is_noisy_reprompt)
            self.assertIsNone(result.audio_base64)
            self.assertIn("pressure cooker", result.dadi_reply_text.lower())
            self.assertNotIn("stress_score", result.model_dump())
            self.assertNotIn("confidence", result.model_dump())

        asyncio.run(exercise_turn())

    def test_groq_uses_hinglish_prompt_and_reprompts_on_low_logprob(self):
        response = {
            "text": "jeera daalo",
            "segments": [{"avg_logprob": -1.2, "no_speech_prob": 0.1}],
        }
        client = SimpleNamespace(
            audio=SimpleNamespace(
                transcriptions=SimpleNamespace(
                    create=AsyncMock(return_value=response)
                )
            ),
            close=AsyncMock(),
        )
        mock_settings = SimpleNamespace(groq_api_key="test-key", use_mock_mode=False)
        with patch.object(stt_tts, "settings", mock_settings), patch.object(
            stt_tts, "AsyncGroq", return_value=client
        ):
            result = asyncio.run(
                stt_tts.transcribe_audio(b"webm-audio", "turn.webm", "audio/webm")
            )

        self.assertTrue(result.needs_reprompt)
        self.assertEqual(result.provider, "groq")
        request = client.audio.transcriptions.create.call_args.kwargs
        self.assertEqual(request["model"], "whisper-large-v3-turbo")
        self.assertEqual(request["response_format"], "verbose_json")
        self.assertIn("haldi", request["prompt"])
        client.close.assert_awaited_once()

    def test_groq_reprompts_when_no_speech_probability_is_high(self):
        client = SimpleNamespace(
            audio=SimpleNamespace(
                transcriptions=SimpleNamespace(
                    create=AsyncMock(
                        return_value={
                            "text": "jeera daalo",
                            "segments": [
                                {"avg_logprob": -0.1, "no_speech_prob": 0.8}
                            ],
                        }
                    )
                )
            ),
            close=AsyncMock(),
        )
        mock_settings = SimpleNamespace(groq_api_key="test-key", use_mock_mode=False)
        with patch.object(stt_tts, "settings", mock_settings), patch.object(
            stt_tts, "AsyncGroq", return_value=client
        ):
            result = asyncio.run(stt_tts.transcribe_audio(b"webm-audio"))

        self.assertTrue(result.needs_reprompt)
        self.assertEqual(result.no_speech_probability, 0.8)

    def test_edge_tts_streams_mp3_in_memory(self):
        class FakeCommunicate:
            def __init__(self, text, **kwargs):
                self.text = text
                self.options = kwargs

            async def stream(self):
                yield {"type": "audio", "data": b"mock-"}
                yield {"type": "audio", "data": b"mp3"}

        mock_settings = SimpleNamespace(use_mock_mode=False)
        with patch.object(stt_tts, "settings", mock_settings), patch.object(
            stt_tts.edge_tts, "Communicate", side_effect=FakeCommunicate
        ) as communicate:
            result = asyncio.run(stt_tts.synthesize_speech("नमस्ते बेटा"))

        self.assertEqual(base64.b64decode(result), b"mock-mp3")
        self.assertEqual(communicate.call_args.kwargs["voice"], "hi-IN-SwaraNeural")
        self.assertEqual(communicate.call_args.kwargs["rate"], "-8%")
        self.assertEqual(communicate.call_args.kwargs["pitch"], "-3Hz")

    def test_audio_route_returns_reprompt_on_low_confidence(self):
        session_id = "noisy-audio-session"
        main.sessions[session_id] = main.SessionRecord(state=SessionState.CHECK_IN)
        transcription = stt_tts.TranscriptionResult(
            transcript="",
            provider="groq",
            confidence=0.2,
            needs_reprompt=True,
        )
        with patch.object(main, "transcribe_audio", new=AsyncMock(return_value=transcription)), patch.object(
            main, "synthesize_speech", new=AsyncMock(return_value="encoded-audio")
        ), patch.object(main, "_process_turn", new=AsyncMock()) as process_turn:
            result = asyncio.run(
                main.handle_audio_turn(
                    audio=UploadFile(filename="turn.webm", file=io.BytesIO(b"audio")),
                    session_id=session_id,
                    stress_score=25,
                    lat=None,
                    lng=None,
                    duration_seconds=2.0,
                    rms_jitter=0.03,
                    pause_ratio=0.1,
                )
            )

        self.assertTrue(result.is_noisy_reprompt)
        self.assertIn("pressure cooker", result.dadi_reply_text)
        self.assertEqual(main.sessions[session_id].state, SessionState.CHECK_IN)
        process_turn.assert_not_awaited()
        main.sessions.pop(session_id, None)

    def test_audio_route_transcribes_and_processes_confident_audio(self):
        transcription = stt_tts.TranscriptionResult(
            transcript="make it less spicy today",
            provider="groq",
            confidence=0.95,
            needs_reprompt=False,
        )
        with patch.object(main, "transcribe_audio", new=AsyncMock(return_value=transcription)), patch.object(
            main, "synthesize_speech", new=AsyncMock(return_value="encoded-audio")
        ) as synthesize_speech, patch.object(
            agents, "_is_mock_mode", return_value=True
        ):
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

        self.assertEqual(result.audio_base64, "encoded-audio")
        self.assertEqual(result.recipe_title, "Today's recipe")
        self.assertFalse(result.is_noisy_reprompt)
        self.assertEqual(
            set(result.model_dump()),
            {
                "session_id",
                "dadi_reply_text",
                "audio_base64",
                "recipe_title",
                "recipe_steps",
                "is_noisy_reprompt",
                "is_new_recipe",
            },
        )
        self.assertNotIn("stress_score", result.model_dump())
        self.assertNotIn("confidence", result.model_dump())
        spoken_text = synthesize_speech.call_args.args[0]
        self.assertNotIn("Step 1:", spoken_text)
        self.assertIn("red chili", spoken_text)


if __name__ == "__main__":
    unittest.main()
