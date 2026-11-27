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


@dataclass(frozen=True)
class Settings:
    use_mock_mode: bool
    host: str
    port: int
    cors_origins: List[str]
    groq_api_key: str
    sarvam_api_key: str


settings = Settings(
    use_mock_mode=_read_bool("USE_MOCK_MODE", True),
    host=os.getenv("HOST", "127.0.0.1"),
    port=int(os.getenv("PORT", "8000")),
    cors_origins=[
        origin.strip()
        for origin in os.getenv(
            "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
        ).split(",")
        if origin.strip()
    ],
    groq_api_key=os.getenv("GROQ_API_KEY", ""),
    sarvam_api_key=os.getenv("SARVAM_API_KEY", ""),
)
