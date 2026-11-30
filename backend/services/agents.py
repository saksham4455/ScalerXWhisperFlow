"""Dual-Agent Brain for Rasoi Radio.

Runs the Silent Decoder (Groq Llama 3.1 8B Instant) and the Cover Agent
(Dadi, Groq Llama 3.3 70B Versatile) concurrently with asyncio.gather().
"""

import asyncio
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
from config import settings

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


def _clean_and_parse_json(raw_text: str, required_keys: set) -> Dict[str, Any]:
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

    if set(data) != required_keys:
        raise ValueError(f"Agent response must contain exactly {sorted(required_keys)}.")
    if "confidence" in data:
        try:
            data["confidence"] = max(0, min(100, int(data["confidence"])))
        except (ValueError, TypeError) as error:
            raise ValueError("Decoder confidence must be an integer.") from error

    return data


async def run_silent_decoder(
    transcript: str,
    stress_score: int = 0,
    current_state: str = "NORMAL",
) -> DecoderResult:
    """Run the decoder using deterministic codebook matching or the live Groq model."""
    if _is_mock_mode():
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

    api_key = _get_groq_api_key()
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is required when USE_MOCK_MODE is false.")

    codes_data = _load_codes()
    prompt = DECODER_SYSTEM_PROMPT.format(
        codebook_json=json.dumps(codes_data, indent=2),
        current_state=current_state,
        stress_score=stress_score,
        transcript=transcript,
    )

    def _call_groq_decoder():
        headers = {
            "Authorization": f"Bearer {api_key}",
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

    raw_output = await asyncio.to_thread(_call_groq_decoder)
    parsed = _clean_and_parse_json(
        raw_output,
        {
            "matched_code",
            "decoded_meaning",
            "confidence",
            "suggested_state",
            "reasoning",
        },
    )
    suggested = parsed.get("suggested_state")
    return DecoderResult(
        state_hint=suggested,
        suggested_state=suggested,
        decoded_meaning=parsed.get("decoded_meaning"),
        matched_code=parsed.get("matched_code"),
        confidence=parsed["confidence"],
        reasoning=parsed["reasoning"],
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
6. For a less-spicy request, suggest skipping red chili and finishing with fresh dhaniya.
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
    normalized = _normalize(transcript)
    confirmation_turn = any(
        code["state"] == "CONFIRMED"
        and _normalize(code["phrase"]) in normalized
        for code in _load_codes()
    )
    should_verify = inject_verification

    if _is_mock_mode():
        if "he won't eat without jeera" in normalized or "jeera" in normalized:
            reply_text = "बेटा, warm the oil gently and let the jeera crackle."
            if should_verify:
                reply_text += " Should we add two spoons of haldi today?"
            return CoverResult(
                reply_text=reply_text,
                recipe_steps=["Warm the oil gently.", "Add cumin and a little turmeric."],
            )
        if "make it less spicy today" in normalized or "less spicy" in normalized:
            reply_text = "बेटा, skip the red chili and finish with fresh dhaniya."
            if should_verify:
                reply_text += " Should we add two spoons of haldi today?"
            return CoverResult(
                reply_text=reply_text,
                recipe_steps=["Use less chilli powder.", "Add yogurt or cream to soften the spices."],
            )
        if "two spoons of haldi" in normalized:
            reply_text = "बेटा, add the turmeric gently."
            if should_verify:
                reply_text += " Should we add two spoons of haldi today?"
            return CoverResult(
                reply_text=reply_text,
                recipe_steps=["Warm the spices gently.", "Stir in a little turmeric."],
            )
        if "the flame is too high" in normalized:
            reply_text = "बेटा, lower the flame and stir slowly."
            if should_verify:
                reply_text += " Should we add two spoons of haldi today?"
            return CoverResult(
                reply_text=reply_text,
                recipe_steps=["Lower the flame.", "Stir the ingredients slowly."],
            )
        if "the tadka is burning" in normalized:
            reply_text = "बेटा, lower the flame and stir the tadka gently."
            if should_verify:
                reply_text += " Should we add two spoons of haldi today?"
            return CoverResult(
                reply_text=reply_text,
                recipe_steps=["Lower the flame.", "Stir the tadka gently."],
            )
        if "sweet kheer" in normalized:
            return CoverResult(
                reply_text="Lovely choice, dear. Let's make a small bowl of sweet kheer together.",
                recipe_steps=["Simmer rice in milk gently.", "Stir in sugar and cardamom."],
            )
        mock_recipes = (
            (
                ("dal", "lentil", "lentils"),
                "बेटा, simmer the rinsed lentils with turmeric until soft, then finish with a cumin-garlic tadka.",
                [
                    "Rinse 1 cup of lentils and simmer with 3 cups of water, turmeric, and salt until tender.",
                    "Temper cumin, garlic, and onion in ghee; stir it into the dal and finish with lemon.",
                ],
            ),
            (
                ("paneer",),
                "बेटा, cook onion, tomato, ginger, and spices into a soft masala, then simmer the paneer gently in it.",
                [
                    "Cook onion, tomato, ginger, and garam masala until soft; blend into a sauce.",
                    "Add paneer and a splash of cream, then simmer gently for 5 minutes.",
                ],
            ),
            (
                ("aloo", "potato", "potatoes"),
                "बेटा, toast cumin in warm oil, add the potatoes and spices, and cook until golden.",
                [
                    "Parboil cubed potatoes, drain them, and let them dry.",
                    "Toast cumin and spices in oil, add potatoes, and cook until golden.",
                ],
            ),
            (
                ("pulao", "rice"),
                "बेटा, toast whole spices, add rinsed rice and measured water, then cover until fluffy.",
                [
                    "Rinse basmati rice and soak it for 15 minutes.",
                    "Toast whole spices, add rice and water, then cover and cook until fluffy.",
                ],
            ),
            (
                ("chai", "tea"),
                "बेटा, simmer tea with ginger and cardamom, add milk, then strain it while warm.",
                [
                    "Simmer water with crushed ginger, cardamom, and tea leaves.",
                    "Add milk and sugar, simmer briefly, and strain.",
                ],
            ),
            (
                ("kheer", "rice pudding"),
                "बेटा, simmer rice in milk until creamy, then stir in sugar and cardamom.",
                [
                    "Rinse rice and simmer it in milk, stirring often, until soft.",
                    "Add sugar and cardamom; cook until creamy and serve warm or chilled.",
                ],
            ),
        )
        for keywords, reply_text, recipe_steps in mock_recipes:
            if any(re.search(rf"\b{re.escape(keyword)}\b", normalized) for keyword in keywords):
                if should_verify:
                    reply_text += " Should we add two spoons of haldi today?"
                return CoverResult(reply_text=reply_text, recipe_steps=recipe_steps)
        return CoverResult(
            reply_text=(
                "बेटा, I can guide you through dal, paneer, aloo, rice, chai, or kheer. "
                "Which one shall we make?"
                + (
                    " Should we add two spoons of haldi today?"
                    if should_verify
                    else ""
                )
            ),
            recipe_steps=[],
        )

    api_key = _get_groq_api_key()
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is required when USE_MOCK_MODE is false.")

    verification_instruction = ""
    if should_verify:
        verification_instruction = (
            "Special: Gently ask the verification question 'Should we add two spoons of haldi today?' "
            "as part of your 2 sentences."
        )
    elif state == "CHECK_IN" and confirmation_turn:
        verification_instruction = (
            "The speaker has confirmed the check-in. Do not repeat the verification question. "
            "Continue with calm, ordinary cooking advice."
        )

    system_prompt = COVER_SYSTEM_PROMPT.format(verification_instruction=verification_instruction)

    def _call_groq_cover():
        headers = {
            "Authorization": f"Bearer {api_key}",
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

    raw_output = await asyncio.to_thread(_call_groq_cover)
    parsed = _clean_and_parse_json(raw_output, {"reply", "steps"})
    reply = parsed["reply"]
    steps = parsed["steps"]
    if not isinstance(reply, str) or not isinstance(steps, list) or not all(
        isinstance(step, str) for step in steps
    ):
        raise ValueError("Cover agent returned an invalid response shape.")
    return CoverResult(reply_text=reply, recipe_steps=steps)


async def run_dual_agents(
    transcript: str,
    stress_score: int = 0,
    current_state: str = "NORMAL",
    inject_verification: bool = False,
) -> Tuple[CoverResult, DecoderResult]:
    """Concurrently execute Cover and Decoder agents with asyncio.gather(). Target latency < 800ms."""
    verification_needed = inject_verification
    normalized = _normalize(transcript)
    if current_state != "CHECK_IN":
        for code in _load_codes():
            if (
                code["state"] in {"CHECK_IN", "CONFIRMED"}
                and _normalize(code["phrase"]) in normalized
            ):
                verification_needed = True
                break
        if stress_score > 75:
            verification_needed = True
    cover_task = run_cover_agent(
        transcript,
        state=current_state,
        inject_verification=verification_needed,
    )
    decoder_task = run_silent_decoder(transcript, stress_score=stress_score, current_state=current_state)
    return await asyncio.gather(cover_task, decoder_task)
