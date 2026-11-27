from typing import Optional

from config import settings


async def transcribe_audio(audio_bytes: bytes) -> str:
    if settings.use_mock_mode:
        return ""
    # TODO [TEAMMATE: AUDIO] Connect Groq Whisper and return the recognized text.
    raise NotImplementedError("Groq Whisper transcription is not configured.")


async def synthesize_speech(text: str) -> Optional[str]:
    if settings.use_mock_mode:
        return None
    # TODO [TEAMMATE: AUDIO] Connect Sarvam TTS and return base64-encoded audio.
    raise NotImplementedError("Sarvam TTS is not configured.")
