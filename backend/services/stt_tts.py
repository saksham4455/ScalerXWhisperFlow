import asyncio
import base64
import io
import logging
import os
from dataclasses import dataclass
from statistics import mean
from typing import Any, Optional

import aiohttp
import edge_tts
from groq import APIError, AsyncGroq

from config import settings

logger = logging.getLogger(__name__)

GROQ_STT_MODEL = "whisper-large-v3-turbo"
STT_PROMPT = (
    "Paneer ki sabzi, dal tadka, aloo gobhi, jeera, bina jeera, haldi, "
    "do chammach haldi, kam mirchi, less spicy, sweet kheer, meethi kheer, dadi."
)
NOISY_KITCHEN_REPROMPT = (
    "Beta, the pressure cooker is very loud today, please tell me that ingredient once more."
)
FILLER_TADKA_TEXT = "Ek minute beta, let the tadka splutter properly."
FILLER_VOICE = "hi-IN-SwaraNeural"
STT_CONFIDENCE_THRESHOLD = -1.0
NO_SPEECH_THRESHOLD = 0.65


class TranscriptionProviderError(RuntimeError):
    pass


class SpeechSynthesisError(RuntimeError):
    pass


@dataclass(frozen=True)
class TranscriptionResult:
    transcript: str
    provider: str
    confidence: Optional[float]
    needs_reprompt: bool
    no_speech_probability: Optional[float] = None


def _clip(value: float, lower: float = 0.0, upper: float = 100.0) -> float:
    return max(lower, min(upper, value))


def calculate_stress_score(
    rms_jitter: float,
    pause_ratio: float,
    duration_seconds: float,
    word_count: int,
    client_stress_score: Optional[int] = None,
) -> int:
    jitter_score = _clip(rms_jitter * 500.0)
    pause_score = _clip(pause_ratio * 250.0)
    words_per_sec = word_count / duration_seconds if duration_seconds > 0 else 0.0
    pace_score = _clip(abs(words_per_sec - 2.4) * 30.0) if words_per_sec else 0.0
    acoustic_score = jitter_score * 0.4 + pause_score * 0.3 + pace_score * 0.3
    if words_per_sec:
        return round(acoustic_score)
    if client_stress_score is not None:
        return round(_clip(client_stress_score))
    return round(acoustic_score)


def _get_groq_api_key() -> str:
    return getattr(settings, "groq_api_key", "") or os.getenv("GROQ_API_KEY", "")


def _http_status(error: BaseException) -> Optional[int]:
    current: Optional[BaseException] = error
    while current is not None:
        status = getattr(current, "status_code", None)
        if isinstance(status, int):
            return status
        response = getattr(current, "response", None)
        status = getattr(response, "status_code", None)
        if isinstance(status, int):
            return status
        current = current.__cause__
    return None


def _response_dict(response: Any) -> dict:
    if isinstance(response, dict):
        return response
    if hasattr(response, "model_dump"):
        return response.model_dump()
    raise ValueError("Groq transcription returned an invalid response.")


async def _groq_transcribe(
    audio_bytes: bytes,
    filename: str,
    content_type: str,
) -> TranscriptionResult:
    api_key = _get_groq_api_key()
    if not api_key:
        raise TranscriptionProviderError("GROQ_API_KEY is not configured.")

    client = AsyncGroq(api_key=api_key)
    try:
        response = await client.audio.transcriptions.create(
            file=(filename, audio_bytes, content_type),
            model=GROQ_STT_MODEL,
            prompt=STT_PROMPT,
            response_format="verbose_json",
        )
    except (APIError, aiohttp.ClientError, asyncio.TimeoutError) as error:
        raise TranscriptionProviderError("Groq transcription request failed.") from error
    finally:
        await client.close()

    payload = _response_dict(response)
    transcript = payload.get("text")
    if not isinstance(transcript, str):
        raise ValueError("Groq transcription response did not include text.")
    transcript = transcript.strip()
    segments = payload.get("segments") or []
    log_probabilities = [
        float(segment["avg_logprob"])
        for segment in segments
        if segment.get("avg_logprob") is not None
    ]
    no_speech_probabilities = [
        float(segment["no_speech_prob"])
        for segment in segments
        if segment.get("no_speech_prob") is not None
    ]
    top_level_logprob = payload.get("avg_logprob")
    if top_level_logprob is not None:
        log_probabilities.append(float(top_level_logprob))
    top_level_no_speech = payload.get("no_speech_prob")
    if top_level_no_speech is not None:
        no_speech_probabilities.append(float(top_level_no_speech))

    avg_logprob = mean(log_probabilities) if log_probabilities else None
    no_speech_probability = (
        max(no_speech_probabilities) if no_speech_probabilities else None
    )
    needs_reprompt = (
        not transcript
        or (avg_logprob is not None and avg_logprob < STT_CONFIDENCE_THRESHOLD)
        or (
            no_speech_probability is not None
            and no_speech_probability > NO_SPEECH_THRESHOLD
        )
    )
    return TranscriptionResult(
        transcript=transcript,
        provider="groq",
        confidence=avg_logprob,
        needs_reprompt=needs_reprompt,
        no_speech_probability=no_speech_probability,
    )


async def transcribe_audio(
    audio_bytes: bytes,
    filename: str = "turn.webm",
    content_type: str = "audio/webm",
) -> TranscriptionResult:
    if not audio_bytes:
        raise ValueError("The uploaded audio file is empty.")
    if getattr(settings, "use_mock_mode", False):
        return TranscriptionResult(
            transcript="",
            provider="mock",
            confidence=None,
            needs_reprompt=True,
        )
    try:
        return await _groq_transcribe(audio_bytes, filename, content_type)
    except TranscriptionProviderError as error:
        logger.exception(
            "Groq STT failed (HTTP %s); returning an in-character reprompt.",
            _http_status(error),
        )
        return TranscriptionResult(
            transcript="",
            provider="groq-unavailable",
            confidence=None,
            needs_reprompt=True,
        )
    except (ValueError, KeyError, TypeError) as error:
        logger.exception("Groq returned an invalid transcription response.")
        raise TranscriptionProviderError(
            "Groq transcription returned an invalid response."
        ) from error


async def synthesize_speech(text: str, force: bool = False) -> Optional[str]:
    if getattr(settings, "use_mock_mode", False) and not force:
        return None

    try:
        communicate = edge_tts.Communicate(
            text,
            voice=FILLER_VOICE,
            rate="-8%",
            pitch="-3Hz",
        )
        audio_buffer = io.BytesIO()
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                audio_buffer.write(chunk["data"])
    except (
        aiohttp.ClientError,
        asyncio.TimeoutError,
        edge_tts.exceptions.NoAudioReceived,
        OSError,
    ) as error:
        logger.exception(
            "edge-tts synthesis failed (HTTP %s).",
            _http_status(error),
        )
        raise SpeechSynthesisError("Speech synthesis is temporarily unavailable.") from error

    audio_bytes = audio_buffer.getvalue()
    if not audio_bytes:
        raise SpeechSynthesisError("Speech synthesis returned no audio.")
    return base64.b64encode(audio_bytes).decode("ascii")


async def build_filler_cache() -> dict[str, str]:
    return {
        "filler_tadka": await synthesize_speech(FILLER_TADKA_TEXT) or "",
        "noisy_cooker": await synthesize_speech(NOISY_KITCHEN_REPROMPT) or "",
    }
