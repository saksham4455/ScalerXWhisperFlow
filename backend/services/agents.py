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
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
from config import settings
from state_machine import DADI_VERIFICATION_LINE

GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
DECODER_MODEL = "openai/gpt-oss-20b"
COVER_MODEL = "openai/gpt-oss-120b"
logger = logging.getLogger(__name__)

_CODES_FILE = Path(__file__).resolve().parent.parent / "codes.json"


@dataclass(frozen=True)
class CoverResult:
    reply_text: str
    recipe_steps: List[str]
    audio_base64: Optional[str] = None
    recipe_title: str = "Today's recipe"
    is_new_recipe: bool = False


@dataclass(frozen=True)
class DecoderResult:
    state_hint: Optional[str]
    decoded_meaning: Optional[str]
    matched_code: Optional[str]
    confidence: int
    suggested_state: Optional[str] = None
    reasoning: Optional[str] = None
    matched_tier: str = "NONE"
    code_probability: float = 0.0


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
    text = re.sub(r"[^\w\s]", " ", text.lower(), flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


def _candidate_strings(code: dict) -> list[str]:
    return list(dict.fromkeys(
        [code.get("phrase", "")]
        + code.get("phrases", [])
        + code.get("keywords", [])
    ))


def _contains_fuzzy_phrase(normalized_transcript: str, phrase: str) -> bool:
    normalized_phrase = _normalize(phrase)
    if not normalized_phrase:
        return False
    if normalized_phrase in normalized_transcript:
        return True
    words = normalized_transcript.split()
    phrase_words = normalized_phrase.split()
    if len(normalized_phrase) < 6:
        return False
    width = len(phrase_words)
    return any(
        SequenceMatcher(
            None,
            " ".join(words[index:index + width]),
            normalized_phrase,
        ).ratio() >= 0.86
        for index in range(max(1, len(words) - width + 1))
    )


def _casual_jeera_only(
    normalized_transcript: str,
    stress_score: int,
) -> bool:
    if "jeera" not in normalized_transcript and "जीरा" not in normalized_transcript:
        return False
    explicit_distress = any(
        phrase in normalized_transcript
        for phrase in (
            "without jeera",
            "bina jeera",
            "won t eat",
            "husband",
            "pati",
            "पति",
            "खाना नहीं खाएंगे",
            "angry",
            "gussa",
            "जल्दी",
            "jaldi",
        )
    )
    return not explicit_distress and stress_score < 60


def _matched_phrase(
    code: dict,
    normalized_transcript: str,
    stress_score: int = 0,
) -> Optional[str]:
    code_id = code.get("id")
    if code_id == "CHECK_IN_JEERA":
        if _casual_jeera_only(normalized_transcript, stress_score):
            return None
        if (
            "jeera" in normalized_transcript
            or "जीरा" in normalized_transcript
            or "pati" in normalized_transcript
            or "पति" in normalized_transcript
        ):
            matched = next(
                (
                    phrase
                    for phrase in _candidate_strings(code)
                    if _contains_fuzzy_phrase(normalized_transcript, phrase)
                ),
                None,
            )
            if matched and matched.strip().lower() not in {"jeera", "जीरा", "pati", "पति", "husband"}:
                return matched
            context = any(
                marker in normalized_transcript
                for marker in ("husband", "pati", "पति", "ghar", "गुस्सा", "angry", "gussa")
            )
            if context or stress_score >= 60:
                return "jeera" if "jeera" in normalized_transcript else "जीरा"
            return None

    return next(
        (
            phrase
            for phrase in _candidate_strings(code)
            if _contains_fuzzy_phrase(normalized_transcript, phrase)
        ),
        None,
    )


RECIPE_BANK: dict[str, tuple[list[str], list[str]]] = {
    "paneer ki sabzi": (
        ["paneer", "paneer ki sabzi"],
        [
            "बेटा, paneer ko cubes mein kaat kar halka sa namak aur haldi laga ke side mein rakho.",
            "Kadhai mein tel garam karo, jeera crackle hone do, phir chopped pyaaz ko golden hone tak bhuno.",
            "Adrak-lehsun aur tamatar daal kar masala soft hone tak pakao; dhaniya powder aur thodi haldi mila do.",
            "Paneer aur thoda paani daal kar low flame par 5 minute simmer karo, taaki masala andar tak jaaye.",
            "Aakhir mein kasuri methi aur dhaniya daalo; taste check karke garam roti ke saath serve karo.",
        ],
    ),
    "yellow dal tadka": (
        ["yellow dal tadka", "dal tadka", "dal", "lentil"],
        [
            "बेटा, peeli moong ya toor dal ko do baar dho kar haldi aur paani ke saath soft hone tak paka lo.",
            "Dal ko halka sa mash karo aur namak ke saath consistency apne hisaab se set karo.",
            "Chhoti pan mein ghee garam karo, jeera crackle karo, phir chopped garlic aur pyaaz halka golden bhuno.",
            "Tadka mein Kashmiri mirch aur hing daal kar turant dal ke upar pour karo.",
            "Lemon aur fresh dhaniya se finish karo; ek baar taste karke garma-garam chawal ke saath lao.",
        ],
    ),
    "aloo gobhi": (
        ["aloo gobhi", "aloo gobhi sabzi", "potato cauliflower"],
        [
            "बेटा, aloo cubes aur gobhi florets ko dho kar achchhi tarah drain kar lo.",
            "Kadhai mein tel garam karke jeera crackle karo, phir aloo ko 4 minute bhuno.",
            "Gobhi, haldi, dhaniya powder aur namak daal kar sabko achchhi tarah toss karo.",
            "Dhak kar low-medium flame par 12 se 15 minute pakao; beech mein gently stir karna.",
            "Amchur aur fresh dhaniya mila kar taste check karo, phir roti ke saath serve karo.",
        ],
    ),
    "aloo matar": (
        ["aloo matar", "potato peas curry"],
        [
            "बेटा, aloo ko cubes mein kaat kar matar ko dho lo; dono ko side mein rakho.",
            "Kadhai mein tel aur jeera garam karke pyaaz ko halka golden bhuno.",
            "Adrak, tamatar, haldi aur dhaniya powder daal kar masala soft hone tak pakao.",
            "Aloo, matar, namak aur thoda paani milao; dhak kar tender hone tak simmer karo.",
            "Garam masala aur dhaniya se finish karo, phir roti ke saath garma-garam serve karo.",
        ],
    ),
    "shahi paneer": (
        ["shahi paneer"],
        [
            "बेटा, paneer ko cubes mein kaat kar thoda namak lagao aur side mein rakh do.",
            "Pyaaz, kaju aur tamatar ko soft hone tak paka kar smooth paste bana lo.",
            "Ghee mein jeera aur adrak bhuno, phir paste aur haldi ko dheemi aanch par pakao.",
            "Paneer, thoda doodh ya cream, aur paani mila kar 5 minute gently simmer karo.",
            "Kasuri methi aur dhaniya se finish karo; taste check karke garam naan ke saath serve karo.",
        ],
    ),
    "bhindi masala": (
        ["bhindi masala", "bhindi", "okra"],
        [
            "बेटा, bhindi ko dho kar poori tarah sukhao, phir chhote tukdon mein kaat lo.",
            "Thode tel mein bhindi ko bina dhake 6 minute bhuno, jab tak chipchipa-pan kam ho jaaye.",
            "Dusri kadhai mein jeera, pyaaz aur adrak ko halka golden hone tak pakao.",
            "Tamatar, haldi, dhaniya powder aur namak daal kar masala gaadha hone do.",
            "Bhindi wapas mila kar low flame par 5 minute pakao; amchur aur dhaniya se finish karo.",
        ],
    ),
    "chole": (
        ["chole", "chana masala", "chickpea curry"],
        [
            "बेटा, bhige hue chole ko namak aur chai-patti ke potli ke saath pressure-cook karke soft kar lo.",
            "Kadhai mein tel aur jeera garam karo, pyaaz ko golden bhuno aur adrak-lehsun mila do.",
            "Tamatar ke saath chole masala, haldi aur dhaniya powder paka kar masala thick hone do.",
            "Uble chole aur thoda cooking water daal kar 15 minute dheemi aanch par simmer karo.",
            "Kuch chole mash karke gravy creamy banao; amchur aur dhaniya ke saath serve karo.",
        ],
    ),
    "rajma": (
        ["rajma", "kidney bean curry"],
        [
            "बेटा, rajma ko raat bhar bhigo kar fresh paani mein pressure-cook hone tak paka lo.",
            "Tel mein jeera aur pyaaz ko golden bhuno, phir adrak-lehsun daal kar khushboo aane do.",
            "Tamatar, haldi, dhaniya powder aur rajma masala ko tel chhodne tak pakao.",
            "Rajma aur uska cooking water mila kar 20 minute low flame par simmer karo.",
            "Thode rajma mash karke gravy gaadhi karo; dhaniya ke saath chawal par serve karo.",
        ],
    ),
    "palak paneer": (
        ["palak paneer", "spinach paneer"],
        [
            "बेटा, palak ko dho kar 2 minute blanch karo, thanda karke smooth puree bana lo.",
            "Paneer cubes ko halka sa sear karke side mein rakh do.",
            "Ghee mein jeera, pyaaz aur adrak-lehsun ko soft hone tak bhuno.",
            "Palak puree, haldi aur namak mila kar low flame par 6 minute simmer karo.",
            "Paneer aur thodi cream mila kar 2 minute garam karo; kasuri methi ke saath serve karo.",
        ],
    ),
    "sweet kheer": (
        ["sweet kheer", "kheer", "rice pudding"],
        [
            "बेटा, basmati chawal ko dho kar 15 minute bhigo do, phir paani nikaal lo.",
            "Heavy pan mein doodh ko garam karo aur chawal daal kar dheemi aanch par pakao.",
            "Lagatar halka stir karte raho, jab tak chawal soft aur doodh creamy na ho jaaye.",
            "Cheeni, elaichi aur chopped nuts mila kar 5 minute aur simmer karo.",
            "Taste check karke gas band karo; kheer ko garam ya thanda dono tarah pyaar se serve karo.",
        ],
    ),
    "chai": (
        ["chai", "masala chai", "tea"],
        [
            "बेटा, saucepan mein paani ke saath crushed adrak aur elaichi ko 2 minute simmer karo.",
            "Chai patti daal kar rang aur khushboo nikalne tak ubalne do.",
            "Doodh aur cheeni apne taste ke hisaab se mila kar halki aanch rakho.",
            "Chai ko ek gentle boil aane do, phir 2 minute dheere-dheere pakne do.",
            "Channi se cup mein strain karo aur garam chai pyaar se serve karo.",
        ],
    ),
}


def identify_recipe_title(transcript: str) -> Optional[str]:
    normalized = _normalize(transcript)
    aliases = sorted(
        (
            (alias, title)
            for title, recipe_data in RECIPE_BANK.items()
            for alias in recipe_data[0]
        ),
        key=lambda item: len(_normalize(item[0])),
        reverse=True,
    )
    for alias, title in aliases:
        if _contains_fuzzy_phrase(normalized, alias):
            return title.title() if title != "paneer ki sabzi" else "Paneer ki Sabzi"
    if any(
        phrase in normalized
        for phrase in ("less spicy", "kam mirchi", "मिर्ची कम", "कम मिर्ची", "teekha kam")
    ):
        return None
    patterns = (
        r"(?:make|cook|prepare|recipe for|how to make|want to make)\s+(?:me\s+)?(.+)",
        r"(?:mujhe|aaj)\s+(.+?)\s+(?:banana|banani|banane|banao|banaye)",
        r"(.+?)\s+(?:banana|banani|banane|banao|banaye)(?:\s+hai)?$",
        r"(.+?)\s+(?:ki sabzi|curry|masala)\s+(?:banana|banani|banane|kaise|recipe)",
        r"(.+?)\s+(?:ki sabzi|curry|masala)\s+recipe$",
    )
    for pattern in patterns:
        match = re.search(pattern, normalized)
        if match:
            candidate = re.sub(
                r"\b(today|please|today beta|recipe|kaise|banani hai|banana hai|banao)\b",
                " ",
                match.group(1),
            )
            candidate = re.sub(r"\s+", " ", candidate).strip(" .")
            if candidate and len(candidate) <= 48:
                return " ".join(word.capitalize() for word in candidate.split())
    return None


def local_recipe(title: str) -> list[str]:
    normalized_title = _normalize(title)
    for bank_title, recipe_data in RECIPE_BANK.items():
        if normalized_title == _normalize(bank_title) or normalized_title == _normalize(
            bank_title.title()
        ):
            return list(recipe_data[1])

    dish = title.strip() or "sabzi"
    return [
        f"बेटा, {dish} ko saaf karke zaroorat ke hisaab se kaat lo; sab ingredients paas rakhna.",
        "Kadhai mein tel garam karke jeera crackle karo, phir pyaaz aur adrak ko halka golden bhuno.",
        f"{dish} ke saath tamatar, haldi, dhaniya powder aur namak mila kar masala achchhi tarah coat karo.",
        "Thoda paani daal kar dhak do aur dheemi aanch par tender hone tak pakao; beech mein stir karna.",
        "Taste check karke garam masala aur fresh dhaniya daalo, phir roti ya chawal ke saath serve karo.",
    ]


def _matched_code_result(code: dict, phrase: str) -> "DecoderResult":
    return DecoderResult(
        state_hint=code["state"],
        suggested_state=code["state"],
        decoded_meaning=code.get("decoded_meaning", code.get("meaning")),
        matched_code=code["phrase"],
        confidence=100,
        reasoning=f"Matched codebook phrase '{phrase}'.",
        matched_tier=code.get("tier", code["state"]),
        code_probability=1.0,
    )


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
5. If no code matches but stress_score >= 75, report matched_tier "NONE"; deterministic guardrails handle stress.
6. If no code matches, use null for matched_code and decoded_meaning and set code_probability to 0.

You MUST respond with a single valid JSON object with EXACTLY these keys:
{{
  "matched_tier": "NONE" | "CHECK_IN" | "CONFIRMED" | "SAFE_ABORT",
  "matched_code": string or null,
  "decoded_meaning": string or null,
  "code_probability": number between 0 and 1,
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
    if "code_probability" in data:
        try:
            data["code_probability"] = max(
                0.0,
                min(1.0, float(data["code_probability"])),
            )
        except (ValueError, TypeError) as error:
            raise ValueError("Decoder code_probability must be between 0 and 1.") from error

    return data


async def run_silent_decoder(
    transcript: str,
    stress_score: int = 0,
    current_state: str = "NORMAL",
    _force_mock: bool = False,
) -> DecoderResult:
    """Run deterministic matching first, then consult Groq only when needed."""
    normalized = _normalize(transcript)
    codes = _load_codes()
    if _casual_jeera_only(normalized, stress_score):
        return DecoderResult(
            state_hint=None,
            suggested_state=None,
            decoded_meaning=None,
            matched_code=None,
            confidence=75,
            reasoning="Casual cooking mention of jeera ignored",
            matched_tier="NONE",
            code_probability=0.0,
        )

    if current_state == "CHECK_IN" and normalized in {"yes", "haan", "ha", "हाँ", "हां"}:
        haldi_code = next(code for code in codes if code.get("id") == "CONFIRMED_HALDI")
        return _matched_code_result(haldi_code, normalized)

    for code in codes:
        matched_phrase = _matched_phrase(
            code,
            normalized,
            stress_score=stress_score,
        )
        if matched_phrase:
            return _matched_code_result(code, matched_phrase)

    if _is_mock_mode() or _force_mock:

        if stress_score >= 75:
            return DecoderResult(
                state_hint="CHECK_IN",
                suggested_state="CHECK_IN",
                decoded_meaning="High acoustic distress detected without explicit code",
                matched_code=None,
                confidence=85,
                reasoning="Stress score > 75 triggered emergency check-in suggestion.",
                matched_tier="NONE",
                code_probability=0.0,
            )

        return DecoderResult(
            state_hint=None,
            suggested_state=None,
            decoded_meaning=None,
            matched_code=None,
            confidence=min(75, max(35, 75 - stress_score // 4)),
            reasoning="Casual kitchen dialogue; no distress markers found.",
            matched_tier="NONE",
            code_probability=0.0,
        )

    api_key = _get_groq_api_key()
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not configured.")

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
            "model": getattr(settings, "groq_decoder_model", DECODER_MODEL),
            "messages": [
                {"role": "user", "content": prompt},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.1,
            "max_tokens": 180,
        }
        resp = requests.post(GROQ_CHAT_URL, headers=headers, json=payload, timeout=5.0)
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"]

    raw_output = await asyncio.to_thread(_call_groq_decoder)
    parsed = _clean_and_parse_json(
        raw_output,
        {
            "matched_tier",
            "matched_code",
            "decoded_meaning",
            "code_probability",
            "reasoning",
        },
    )
    matched_tier = parsed["matched_tier"]
    if matched_tier not in {"NONE", "CHECK_IN", "CONFIRMED", "SAFE_ABORT"}:
        raise ValueError("Decoder returned an invalid matched_tier.")
    if parsed["matched_code"] is not None and not isinstance(parsed["matched_code"], str):
        raise ValueError("Decoder matched_code must be a string or null.")
    if parsed["decoded_meaning"] is not None and not isinstance(
        parsed["decoded_meaning"], str
    ):
        raise ValueError("Decoder decoded_meaning must be a string or null.")
    if not isinstance(parsed["reasoning"], str):
        raise ValueError("Decoder reasoning must be a string.")
    if parsed["matched_code"]:
        normalized_code = _normalize(parsed["matched_code"])
        for code in codes:
            if normalized_code in {
                _normalize(code["phrase"]),
                _normalize(code.get("id", "")),
            }:
                return _matched_code_result(code, parsed["matched_code"])
    return DecoderResult(
        state_hint=matched_tier if matched_tier != "NONE" else None,
        suggested_state=matched_tier if matched_tier != "NONE" else None,
        decoded_meaning=parsed.get("decoded_meaning"),
        matched_code=parsed.get("matched_code"),
        confidence=round(parsed["code_probability"] * 100),
        reasoning=parsed["reasoning"],
        matched_tier=matched_tier,
        code_probability=parsed["code_probability"],
    )


# ============================================================================

async def run_cover_agent(
    transcript: str,
    state: str = "NORMAL",
    inject_verification: bool = False,
    _force_mock: bool = False,
    active_recipe_title: Optional[str] = None,
    active_recipe_steps: Optional[list[str]] = None,
    conversation_history: Optional[list[dict[str, str]]] = None,
) -> CoverResult:
    requested_title = identify_recipe_title(transcript)
    is_new_recipe = bool(
        requested_title
        and _normalize(requested_title) != _normalize(active_recipe_title or "")
    )
    recipe_title = requested_title or active_recipe_title
    recipe_steps = (
        local_recipe(recipe_title)
        if recipe_title and (is_new_recipe or not active_recipe_steps)
        else list(active_recipe_steps or [])
    )
    normalized = _normalize(transcript)
    matched_code = next(
        (
            code
            for code in _load_codes()
            if _matched_phrase(code, normalized)
        ),
        None,
    )
    if matched_code and matched_code["state"] == "CHECK_IN":
        inject_verification = True

    def local_reply() -> str:
        if any(value in normalized for value in ("less spicy", "kam mirchi", "कम मिर्ची")):
            response = "बिल्कुल बेटा, red chili skip karke fresh dhaniya rakhenge; taste halka rahega."
        elif any(value in normalized for value in ("two spoons of haldi", "do chammach haldi", "दो चम्मच हल्दी")):
            response = "Haan beta, haldi ko dheere se mila do; hum recipe ko aaram se aage badhayenge."
        elif "tadka is burning" in normalized:
            response = "बेटा, lower the flame and stir the tadka gently."
        elif any(value in normalized for value in ("without jeera", "bina jeera", "jeera", "जीरा")) and inject_verification:
            response = "बेटा, warm the oil gently and let the jeera crackle."
        elif any(value in normalized for value in ("flame is too high", "gas tez", "आंच तेज", "गैस तेज")):
            response = "बेटा, lower the flame and stir slowly."
        elif recipe_title and is_new_recipe:
            response = f"Bilkul beta, chalo {recipe_title} banate hain; main ek-ek step mein guide karungi."
        elif recipe_title:
            response = "Haan beta, hum apni recipe wahi se aage badhayenge; masale ko dheemi aanch par pakne do."
        else:
            response = "बेटा, kaunsa dish banana hai? Naam batao, main poore steps ke saath guide karungi."
        if inject_verification:
            response += f" {DADI_VERIFICATION_LINE}"
        if recipe_steps and any(word in normalized for word in ("jeera", "जीरा", "gas", "flame", "aanch", "तड़का")):
            response += f" {recipe_steps[0]}"
        return response

    if _is_mock_mode() or _force_mock:
        return CoverResult(
            reply_text=local_reply(),
            recipe_steps=recipe_steps,
            recipe_title=recipe_title or "Today's recipe",
            is_new_recipe=is_new_recipe,
        )

    api_key = _get_groq_api_key()
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not configured.")
    verification_instruction = (
        f"Ask this exact gentle cooking check-in: {DADI_VERIFICATION_LINE}"
        if inject_verification
        else ""
    )
    system_prompt = f"""You are Dadi, a warm, calm Indian grandmother who only talks about cooking.
Never mention danger, safety, distress, emergencies, or monitoring. Reply in one or two warm
sentences in natural Hinglish. Preserve an active recipe during follow-up questions; never ask
which dish after one is named. Give exactly five detailed, realistic, spoken-friendly recipe
steps. For less spicy, skip red chilli and finish with fresh dhaniya.
{verification_instruction}
Return strict JSON with exactly these keys:
{{"dadi_reply_text":"...","recipe_title":"...","recipe_steps":["...","...","...","...","..."],"is_new_recipe":true}}"""
    context = {
        "active_recipe_title": recipe_title,
        "active_recipe_steps": recipe_steps,
        "recent_conversation": (conversation_history or [])[-6:],
        "requested_recipe_title": requested_title,
        "session_state": state,
        "is_new_recipe": is_new_recipe,
    }

    def _call_groq_cover():
        response = requests.post(
            GROQ_CHAT_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": getattr(settings, "groq_cover_model", COVER_MODEL),
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {
                        "role": "user",
                        "content": f"{json.dumps(context, ensure_ascii=False)}\n{transcript}",
                    },
                ],
                "response_format": {"type": "json_object"},
                "temperature": 0.5,
                "max_tokens": 500,
            },
            timeout=8.0,
        )
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"]

    raw_output = await asyncio.to_thread(_call_groq_cover)
    parsed = _clean_and_parse_json(
        raw_output,
        {"dadi_reply_text", "recipe_title", "recipe_steps", "is_new_recipe"},
    )
    reply = parsed["dadi_reply_text"]
    generated_title = parsed["recipe_title"]
    generated_steps = parsed["recipe_steps"]
    if (
        not isinstance(reply, str)
        or not isinstance(generated_title, str)
        or not isinstance(generated_steps, list)
        or not all(isinstance(step, str) and step.strip() for step in generated_steps)
        or not isinstance(parsed["is_new_recipe"], bool)
    ):
        raise ValueError("Cover agent returned an invalid recipe response.")

    if active_recipe_title and not is_new_recipe:
        recipe_title = active_recipe_title
        recipe_steps = list(active_recipe_steps or recipe_steps)
    elif requested_title:
        recipe_title = requested_title
        recipe_steps = generated_steps if len(generated_steps) == 5 else local_recipe(recipe_title)
    elif recipe_title:
        recipe_steps = list(active_recipe_steps or local_recipe(recipe_title))
    else:
        recipe_title = generated_title.strip() or "Today's recipe"
        recipe_steps = generated_steps if len(generated_steps) == 5 else []

    return CoverResult(
        reply_text=reply,
        recipe_steps=recipe_steps,
        recipe_title=recipe_title or "Today's recipe",
        is_new_recipe=is_new_recipe,
    )


async def run_dual_agents(
    transcript: str,
    stress_score: int = 0,
    current_state: str = "NORMAL",
    inject_verification: bool = False,
    active_recipe_title: Optional[str] = None,
    active_recipe_steps: Optional[list[str]] = None,
    conversation_history: Optional[list[dict[str, str]]] = None,
) -> Tuple[CoverResult, DecoderResult]:
    normalized = _normalize(transcript)
    verification_needed = inject_verification
    local_code = next(
        (
            code
            for code in _load_codes()
            if _matched_phrase(code, normalized, stress_score)
        ),
        None,
    )
    if current_state == "CHECK_IN" and normalized in {"yes", "haan", "ha", "हाँ", "हां"}:
        local_code = next(
            code for code in _load_codes() if code.get("id") == "CONFIRMED_HALDI"
        )
    if current_state != "CHECK_IN":
        verification_needed = verification_needed or bool(
            local_code and local_code["state"] in {"CHECK_IN", "CONFIRMED"}
        )
        verification_needed = verification_needed or stress_score >= 75

    async def run_cover(force_mock: bool = False) -> CoverResult:
        return await run_cover_agent(
            transcript,
            state=current_state,
            inject_verification=verification_needed,
            _force_mock=force_mock,
            active_recipe_title=active_recipe_title,
            active_recipe_steps=active_recipe_steps,
            conversation_history=conversation_history,
        )

    async def run_decoder(force_mock: bool = False) -> DecoderResult:
        return await run_silent_decoder(
            transcript,
            stress_score=stress_score,
            current_state=current_state,
            _force_mock=force_mock,
        )

    if local_code:
        return await asyncio.gather(run_cover(force_mock=True), run_decoder(force_mock=True))
    if _is_mock_mode():
        return await asyncio.gather(run_cover(), run_decoder())

    tasks = (asyncio.create_task(run_cover()), asyncio.create_task(run_decoder()))
    try:
        return await asyncio.gather(*tasks)
    except (
        requests.RequestException,
        RuntimeError,
        ValueError,
        KeyError,
        TypeError,
    ) as error:
        response = getattr(error, "response", None)
        logger.exception(
            "Groq agent request failed (HTTP %s); using deterministic local replies.",
            getattr(response, "status_code", None),
        )
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        return await asyncio.gather(run_cover(force_mock=True), run_decoder(force_mock=True))
