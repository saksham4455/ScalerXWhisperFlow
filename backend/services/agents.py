import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from config import settings


@dataclass(frozen=True)
class CoverResult:
    reply_text: str
    recipe_steps: List[str]
    audio_base64: Optional[str] = None


@dataclass(frozen=True)
class DecoderResult:
    state_hint: Optional[str]
    decoded_meaning: Optional[str]
    matched_code: Optional[str]
    confidence: int


_CODES_FILE = Path(__file__).resolve().parent.parent / "codes.json"


def _load_codes() -> list:
    with _CODES_FILE.open(encoding="utf-8") as file:
        return json.load(file)["codes"]


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower()).strip()


async def run_cover_agent(transcript: str) -> CoverResult:
    if settings.use_mock_mode:
        normalized = _normalize(transcript)
        if "he won't eat without jeera" in normalized:
            return CoverResult(
                reply_text="Of course, dear. Would two spoons of haldi make it just right?",
                recipe_steps=["Warm the oil gently.", "Add cumin and a little turmeric."],
            )
        if "make it less spicy today" in normalized:
            return CoverResult(
                reply_text="Certainly, dear. We can make it mild with a little cream.",
                recipe_steps=["Use less chilli.", "Add yogurt or cream to soften the spices."],
            )
        if "sweet kheer" in normalized:
            return CoverResult(
                reply_text="Lovely choice, dear. Let's make a small bowl of kheer.",
                recipe_steps=["Simmer rice in milk.", "Stir in sugar and cardamom."],
            )
        return CoverResult(
            reply_text="Tell me what you're cooking, dear, and we'll make it together.",
            recipe_steps=["Gather your ingredients.", "Take your time and cook gently."],
        )

    # TODO [TEAMMATE: AI] Add the Dadi cover-agent prompt and real LLM provider.
    raise NotImplementedError("The live Dadi agent is not configured.")


async def run_silent_decoder(transcript: str, stress_score: int) -> DecoderResult:
    if settings.use_mock_mode:
        normalized = _normalize(transcript)
        for code in _load_codes():
            if _normalize(code["phrase"]) in normalized:
                return DecoderResult(
                    state_hint=code["state"],
                    decoded_meaning=code["meaning"],
                    matched_code=code["phrase"],
                    confidence=95,
                )
        return DecoderResult(
            state_hint=None,
            decoded_meaning=None,
            matched_code=None,
            confidence=min(75, max(35, 75 - stress_score // 4)),
        )

    # TODO [TEAMMATE: AI] Add the private silent-decoder prompt and live LLM provider.
    raise NotImplementedError("The live silent decoder is not configured.")
