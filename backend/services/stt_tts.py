import asyncio
import base64
import json
import logging
import os
from dataclasses import dataclass
from statistics import mean
from typing import Optional

import requests

from config import settings

logger = logging.getLogger(__name__)

SARVAM_STT_URL = "https://api.sarvam.ai/speech-to-text"
SARVAM_TTS_URL = "https://api.sarvam.ai/text-to-speech"
GROQ_STT_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
STT_KEYTERMS = ["jeera", "haldi", "tadka", "kheer", "dhaniya", "mirchi", "less spicy"]
NOISY_KITCHEN_REPROMPT = (
    "The pressure cooker is loud today beta, tell me that ingredient once more."
)


class TranscriptionProviderError(RuntimeError):
    pass


@dataclass(frozen=True)
class TranscriptionResult:
    transcript: str
    provider: str
    confidence: Optional[float]
    needs_reprompt: bool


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
    pace_score = 0.0
    if duration_seconds > 0 and word_count > 0:
        words_per_minute = word_count / duration_seconds * 60.0
        pace_score = _clip(abs(words_per_minute - 125.0) * 0.45)
    if client_stress_score is not None:
        return round(_clip(client_stress_score) * 0.7 + pace_score * 0.3)
    return round(jitter_score * 0.4 + pause_score * 0.3 + pace_score * 0.3)


def _sarvam_transcribe(audio_bytes: bytes, filename: str, content_type: str) -> TranscriptionResult:
    api_key = settings.sarvam_api_key
    if not api_key:
        raise TranscriptionProviderError("SARVAM_API_KEY is not configured.")
    response = requests.post(
        SARVAM_STT_URL,
        headers={"api-subscription-key": api_key},
        files={"file": (filename, audio_bytes, content_type)},
        data={
            "model": "saaras:v4",
            "mode": "codemix",
            "language_code": "unknown",
            "keyterms": json.dumps(STT_KEYTERMS),
        },
        timeout=15.0,
    )
    response.raise_for_status()
    payload = response.json()
    transcript = payload.get("transcript")
    confidence = payload.get("language_probability")
    if not isinstance(transcript, str):
        raise ValueError("Sarvam transcription response did not include a transcript.")
    if confidence is not None:
        confidence = float(confidence)
    return TranscriptionResult(
        transcript=transcript.strip(),
        provider="sarvam",
        confidence=confidence,
        needs_reprompt=not transcript.strip() or (confidence is not None and confidence < 0.5),
    )


def _groq_transcribe(audio_bytes: bytes, filename: str, content_type: str) -> TranscriptionResult:
    api_key = settings.groq_api_key or os.getenv("GROQ_API_KEY", "")
    if not api_key:
        raise TranscriptionProviderError(
            "Groq fallback is unavailable; configure GROQ_API_KEY."
        )
    response = requests.post(
        GROQ_STT_URL,
        headers={"Authorization": f"Bearer {api_key}"},
        files={"file": (filename, audio_bytes, content_type)},
        data={
            "model": "whisper-large-v3-turbo",
            "response_format": "verbose_json",
        },
        timeout=15.0,
    )
    response.raise_for_status()
    payload = response.json()
    transcript = payload.get("text")
    if not isinstance(transcript, str):
        raise ValueError("Groq transcription response did not include text.")
    log_probabilities = [
        float(segment["avg_logprob"])
        for segment in payload.get("segments", [])
        if segment.get("avg_logprob") is not None
    ]
    top_level_log_probability = payload.get("avg_logprob")
    if top_level_log_probability is not None:
        log_probabilities.append(float(top_level_log_probability))
    confidence = mean(log_probabilities) if log_probabilities else None
    return TranscriptionResult(
        transcript=transcript.strip(),
        provider="groq",
        confidence=confidence,
        needs_reprompt=(
            not transcript.strip()
            or (confidence is not None and confidence < -0.5)
        ),
    )


async def transcribe_audio(
    audio_bytes: bytes,
    filename: str = "turn.webm",
    content_type: str = "audio/webm",
) -> TranscriptionResult:
    if not audio_bytes:
        raise ValueError("The uploaded audio file is empty.")

    sarvam_error: Optional[Exception] = None
    if settings.sarvam_api_key:
        try:
            return await asyncio.to_thread(
                _sarvam_transcribe, audio_bytes, filename, content_type
            )
        except (requests.RequestException, ValueError, KeyError, TypeError) as error:
            sarvam_error = error
            logger.warning("Sarvam transcription failed; trying Groq fallback.")

    groq_key = settings.groq_api_key or os.getenv("GROQ_API_KEY", "")
    if not groq_key:
        if sarvam_error is not None:
            raise TranscriptionProviderError(
                "Sarvam transcription failed and GROQ_API_KEY is not configured."
            ) from sarvam_error
        raise TranscriptionProviderError(
            "Configure SARVAM_API_KEY or GROQ_API_KEY to transcribe audio."
        )

    try:
        return await asyncio.to_thread(
            _groq_transcribe, audio_bytes, filename, content_type
        )
    except (requests.RequestException, ValueError, KeyError, TypeError) as error:
        logger.error("Groq transcription failed.")
        raise TranscriptionProviderError(
            "Audio transcription failed with both configured providers."
        ) from error


async def synthesize_speech(text: str) -> str:
    api_key = settings.sarvam_api_key
    if not api_key:
        raise RuntimeError("SARVAM_API_KEY is required for speech synthesis.")

    response = await asyncio.to_thread(
        requests.post,
        SARVAM_TTS_URL,
        headers={
            "api-subscription-key": api_key,
            "Content-Type": "application/json",
        },
        json={
            "text": text,
            "language_code": "hi-IN",
            "model": "bulbul:v4-flash",
            "speaker": os.getenv("SARVAM_TTS_SPEAKER", "aparna_hi_customer"),
            "pace": 0.92,
            "pitch": 0.1,
            "speech_sample_rate": 22050,
            "output_audio_codec": "mp3",
        },
        timeout=15.0,
    )
    response.raise_for_status()
    audio_items = response.json().get("audios")
    if not isinstance(audio_items, list) or not audio_items or not audio_items[0]:
        raise ValueError("Sarvam TTS response did not include audio.")
    # Validate that the response contains valid base64 before returning it.
    base64.b64decode(audio_items[0], validate=True)
    return audio_items[0]
