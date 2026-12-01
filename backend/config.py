import os
from dataclasses import dataclass
from typing import List

from dotenv import load_dotenv

load_dotenv()


def _read_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _read_cors_origins() -> List[str]:
    configured_origins = (
        os.getenv(
            "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
        )
        + ","
        + os.getenv("FRONTEND_ORIGIN", "")
    )
    return list(dict.fromkeys(
        origin.strip()
        for origin in configured_origins.split(",")
        if origin.strip()
    ))


@dataclass(frozen=True)
class Settings:
    use_mock_mode: bool
    host: str
    port: int
    cors_origins: List[str]
    groq_api_key: str
    sarvam_api_key: str
    groq_decoder_model: str
    groq_cover_model: str
    stress_check_in_threshold: int
    stress_confirmed_threshold: int
    required_high_stress_turns: int


settings = Settings(
    use_mock_mode=_read_bool("USE_MOCK_MODE", True),
    host=os.getenv("HOST", "127.0.0.1"),
    port=int(os.getenv("PORT", "8000")),
    cors_origins=_read_cors_origins(),
    groq_api_key=os.getenv("GROQ_API_KEY", ""),
    sarvam_api_key=os.getenv("SARVAM_API_KEY", ""),
    groq_decoder_model=os.getenv("GROQ_DECODER_MODEL", "openai/gpt-oss-20b"),
    groq_cover_model=os.getenv("GROQ_COVER_MODEL", "openai/gpt-oss-120b"),
    stress_check_in_threshold=int(os.getenv("STRESS_CHECK_IN_THRESHOLD", "75")),
    stress_confirmed_threshold=int(os.getenv("STRESS_CONFIRMED_THRESHOLD", "80")),
    required_high_stress_turns=int(os.getenv("REQUIRED_HIGH_STRESS_TURNS", "2")),
)
