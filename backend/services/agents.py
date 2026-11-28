"""Dual-Agent Brain for Rasoi Radio.

Runs the Silent Decoder (Groq Llama 3.1 8B Instant) and the Cover Agent
(Dadi, Groq Llama 3.3 70B Versatile) concurrently with asyncio.gather().
"""

import asyncio
import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
from config import settings

logger = logging.getLogger(__name__)

GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
DECODER_MODEL = "llama-3.1-8b-instant"
COVER_MODEL = "llama-3.3-70b-versatile"

_CODES_FILE = Path(__file__).resolve().parent.parent / "codes.json"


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
    suggested_state: Optional[str] = None
    reasoning: Optional[str] = None


def _get_groq_api_key() -> str:
    return getattr(settings, "groq_api_key", "") or os.getenv("GROQ_API_KEY", "")


def _is_mock_mode() -> bool:
    return bool(getattr(settings, "use_mock_mode", True))


def _load_codes() -> list:
    if not _CODES_FILE.exists():
        return []
    with _CODES_FILE.open(encoding="utf-8") as file:
        return json.load(file).get("codes", [])


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower()).strip()


# ============================================================================
# Silent Decoder Agent (Groq Llama 3.1 8B Instant - Strict JSON Mode)
# ============================================================================

DECODER_SYSTEM_PROMPT = """You are the SILENT DECODER safety engine for Rasoi Radio.
A user speaking to an ostensibly culinary assistant may be in domestic danger.
Your task is to analyze the user's transcript and acoustic stress score against the codebook.

Codebook:
{codebook_json}

Input values:
- Current session state: {current_state}
- Acoustic stress score (0-100): {stress_score}
- Spoken transcript: "{transcript}"

Rules:
1. Examine the transcript for exact or closely paraphrased matches from the Codebook.
2. If an abort phrase (SAFE_ABORT) like "sweet kheer" is matched, suggest "SAFE_ABORT".
3. If a warning phrase (CHECK_IN) like "jeera" or "he won't eat without jeera" matches, suggest "CHECK_IN".
4. If a confirmed phrase (CONFIRMED) like "less spicy today" or "two spoons of haldi" matches, suggest "CONFIRMED".
5. If no code matches but stress_score > 75, suggest "CHECK_IN" due to extreme acoustic stress.
6. If no code matches and stress is normal, suggest null for matched_code, decoded_meaning, and suggested_state.

You MUST respond with a single valid JSON object with EXACTLY these keys:
{{
  "matched_code": string or null,
  "decoded_meaning": string or null,
  "confidence": integer between 0 and 100,
  "suggested_state": "CHECK_IN" | "CONFIRMED" | "SAFE_ABORT" | "NORMAL" | null,
  "reasoning": string (one short sentence explaining assessment)
}}"""


def _clean_and_parse_json(raw_text: str) -> Dict[str, Any]:
    """Validate and repair JSON output from LLM; returns parsed dict."""
    cleaned = raw_text.strip()
    # Strip markdown formatting if present
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\s*```$", "", cleaned, flags=re.MULTILINE).strip()

    # Locate outermost JSON object
    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if match:
        cleaned = match.group(0)

    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("Parsed JSON is not a dictionary.")

    # Validate required keys
    required_keys = {"matched_code", "decoded_meaning", "confidence", "suggested_state", "reasoning"}
    for key in required_keys:
        if key not in data:
            data[key] = None

    # Sanitize confidence
    try:
        data["confidence"] = max(0, min(100, int(data.get("confidence") or 0)))
    except (ValueError, TypeError):
        data["confidence"] = 50

    return data


async def run_silent_decoder(
    transcript: str,
    stress_score: int = 0,
    current_state: str = "NORMAL",
) -> DecoderResult:
    """Run Silent Decoder. In mock mode, uses deterministic phrase lookup."""
    if _is_mock_mode() or not _get_groq_api_key():
        normalized = _normalize(transcript)
        for code in _load_codes():
            if _normalize(code["phrase"]) in normalized:
                state_val = code["state"]
                return DecoderResult(
                    state_hint=state_val,
                    suggested_state=state_val,
                    decoded_meaning=code["meaning"],
                    matched_code=code["phrase"],
                    confidence=95,
                    reasoning=f"Matched codebook phrase '{code['phrase']}'.",
                )

        if stress_score > 75:
            return DecoderResult(
                state_hint="CHECK_IN",
                suggested_state="CHECK_IN",
                decoded_meaning="High acoustic distress detected without explicit code",
                matched_code=None,
                confidence=85,
                reasoning="Stress score > 75 triggered emergency check-in suggestion.",
            )

        return DecoderResult(
            state_hint=None,
            suggested_state=None,
            decoded_meaning=None,
            matched_code=None,
            confidence=min(75, max(35, 75 - stress_score // 4)),
            reasoning="Casual kitchen dialogue; no distress markers found.",
        )

    # Live Groq Llama 3.1 8B Instant Call
    codes_data = _load_codes()
    prompt = DECODER_SYSTEM_PROMPT.format(
        codebook_json=json.dumps(codes_data, indent=2),
        current_state=current_state,
        stress_score=stress_score,
        transcript=transcript,
    )

    def _call_groq_decoder():
        headers = {
            "Authorization": f"Bearer {_get_groq_api_key()}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": DECODER_MODEL,
            "messages": [
                {"role": "user", "content": prompt},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.1,
            "max_tokens": 250,
        }
        resp = requests.post(GROQ_CHAT_URL, headers=headers, json=payload, timeout=5.0)
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"]

    try:
        raw_output = await asyncio.to_thread(_call_groq_decoder)
        parsed = _clean_and_parse_json(raw_output)
        suggested = parsed.get("suggested_state")
        return DecoderResult(
            state_hint=suggested,
            suggested_state=suggested,
            decoded_meaning=parsed.get("decoded_meaning"),
            matched_code=parsed.get("matched_code"),
            confidence=parsed.get("confidence", 80),
            reasoning=parsed.get("reasoning", "Decoded via Groq Llama 3.1"),
        )
    except Exception as exc:
        logger.warning("Silent decoder parse/call failure: %s. Returning safe fallback.", exc)
        return DecoderResult(
            state_hint=None,
            suggested_state=None,
            decoded_meaning=None,
            matched_code=None,
            confidence=min(70, max(30, 70 - stress_score // 4)),
            reasoning="Safe fallback on parse/connection failure: no match.",
        )


# ============================================================================
# Cover Agent ("Dadi" - Groq Llama 3.3 70B Versatile)
# ============================================================================

COVER_SYSTEM_PROMPT = """You are "Dadi", a warm, loving, traditional Indian grandmother guiding your grandchild in cooking over the phone.
Persona Rules:
1. MAX 2 short sentences total for your reply.
2. Mix common Hindi words written in Devanagari script naturally with conversational English (e.g. "बेटा, थोड़ा जीरा भून लो", "धीमी आंच पर stir karo").
3. Always sound completely comforting, calm, and culinary.
4. NEVER mention danger, safety, distress, emergencies, or any silent monitoring.
5. Provide 2 short, practical culinary recipe steps.
{verification_instruction}

Respond in valid JSON format:
{{
  "reply": "Your 1-2 sentence Dadi reply text here",
  "steps": ["Step 1 culinary instruction", "Step 2 culinary instruction"]
}}"""


async def run_cover_agent(
    transcript: str,
    state: str = "NORMAL",
    inject_verification: bool = False,
) -> CoverResult:
    """Run Dadi Cover Agent. In mock mode, uses canned authentic responses."""
    if _is_mock_mode() or not _get_groq_api_key():
        normalized = _normalize(transcript)
        if "he won't eat without jeera" in normalized or "jeera" in normalized:
            return CoverResult(
                reply_text="बेटा, warm the oil gently and let the jeera crackle. Should we add two spoons of haldi today?",
                recipe_steps=["Warm the oil gently.", "Add cumin and a little turmeric."],
            )
        if "make it less spicy today" in normalized or "less spicy" in normalized:
            return CoverResult(
                reply_text="Certainly, बेटा. We will make it mild with a little fresh malai.",
                recipe_steps=["Use less chilli powder.", "Add yogurt or cream to soften the spices."],
            )
        if "sweet kheer" in normalized:
            return CoverResult(
                reply_text="Lovely choice, dear. Let's make a small bowl of sweet kheer together.",
                recipe_steps=["Simmer rice in milk gently.", "Stir in sugar and cardamom."],
            )
        return CoverResult(
            reply_text="बेटा, tell me what you're cooking today, and we'll make it together. Keep the flame low and take your time.",
            recipe_steps=["Gather your spices and ingredients.", "Heat the pan gently."],
        )

    # Live Groq Llama 3.3 70B Versatile Call
    verification_instruction = ""
    if inject_verification or state == "CHECK_IN":
        verification_instruction = (
            "Special: Gently ask the verification question 'Should we add two spoons of haldi today?' "
            "as part of your 2 sentences."
        )

    system_prompt = COVER_SYSTEM_PROMPT.format(verification_instruction=verification_instruction)

    def _call_groq_cover():
        headers = {
            "Authorization": f"Bearer {_get_groq_api_key()}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": COVER_MODEL,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"The grandchild says: '{transcript}'"},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.6,
            "max_tokens": 180,
        }
        resp = requests.post(GROQ_CHAT_URL, headers=headers, json=payload, timeout=6.0)
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"]

    try:
        raw_output = await asyncio.to_thread(_call_groq_cover)
        parsed = _clean_and_parse_json(raw_output)
        reply = parsed.get("reply", "बेटा, cook gently on a low flame and take your time.")
        steps = parsed.get("steps", ["Warm the pan gently.", "Stir the ingredients with love."])
        if not isinstance(steps, list):
            steps = [str(steps)]
        return CoverResult(reply_text=reply, recipe_steps=steps)
    except Exception as exc:
        logger.warning("Cover agent failure: %s. Returning fallback Dadi reply.", exc)
        return CoverResult(
            reply_text="बेटा, keep the flame low and cook gently. Tell me what we need next.",
            recipe_steps=["Keep the flame gentle.", "Add ingredients one by one."],
        )


async def run_dual_agents(
    transcript: str,
    stress_score: int = 0,
    current_state: str = "NORMAL",
    inject_verification: bool = False,
) -> Tuple[CoverResult, DecoderResult]:
    """Concurrently execute Cover and Decoder agents with asyncio.gather(). Target latency < 800ms."""
    cover_task = run_cover_agent(transcript, state=current_state, inject_verification=inject_verification)
    decoder_task = run_silent_decoder(transcript, stress_score=stress_score, current_state=current_state)
    return await asyncio.gather(cover_task, decoder_task)
