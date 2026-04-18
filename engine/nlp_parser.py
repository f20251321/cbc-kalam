"""
NLP parser for Indian welfare scheme eligibility engine.

All NLP — extraction, contradiction detection, and follow-up question
generation — is handled by Gemini 2.5 Flash.
Raises RuntimeError if the API key is missing or any call fails.

Usage:
    profile = parse_user_input("Mai 35 saal ka kisan hoon, Bihar se, 2 bigha zameen hai")
    # → {"age": 35, "occupation": "farmer", "state": "Bihar", "land_ownership": True,
    #    "land_area_hectares": 0.5}
"""

import json
import urllib.request
from typing import Optional

# ---------------------------------------------------------------------------
# Gemini API config
# ---------------------------------------------------------------------------

GEMINI_API_KEY = ""  # set via env or config
GEMINI_MODEL = "gemini-2.5-flash"
GEMINI_URL = (
    f"https://generativelanguage.googleapis.com/v1beta/models/"
    f"{GEMINI_MODEL}:generateContent"
)

# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

EXTRACTION_PROMPT = """You are a data extractor for Indian welfare schemes.
The user describes their situation in Hindi, English, or Hinglish.
Extract structured profile data. Return ONLY valid JSON, no markdown, no explanation.

Fields (use null if not mentioned):
{
  "age": int, "gender": "male"/"female"/"transgender",
  "state": "full state name", "caste_category": "general"/"obc"/"sc"/"st",
  "annual_income": float, "land_ownership": bool,
  "land_area_hectares": float, "occupation": string,
  "family_size": int, "bank_account": bool,
  "residence_type": "rural"/"urban", "aadhaar": bool,
  "marital_status": string, "disability": bool,
  "disability_percentage": int,
  "bpl_listed": bool,
  "residency": "resident_indian"/"nri",
  "owns_pucca_house": bool,
  "existing_lpg_connection": bool,
  "pregnancy_or_lactating": bool,
  "willingness_unskilled_manual": bool,
  "statutory_social_security": bool,
  "school_type": string,
  "previous_housing_benefit": bool,
  "previous_credit_scheme": bool,
  "destitute": bool
}

Convert units: bigha→hectares (×0.25), acres→hectares (×0.4047),
lakh→number (×100000), hazar/k→(×1000).
Hinglish cues: "pakka ghar"→owns_pucca_house=true, "kutcha ghar"→false,
"LPG/gas connection hai"→existing_lpg_connection=true,
"pet se/pregnant"→pregnancy_or_lactating=true,
"mazdoori karne ko tayyar"→willingness_unskilled_manual=true,
"sarkari school"→school_type="government_school",
"EPF/ESIC/PF kata hai"→statutory_social_security=true,
"garib/BPL card"→bpl_listed=true, "viklang/divyang"→disability=true.
If contradictory info, add "contradictions": [{"field":"…","values":["…","…"]}].
If user says "pata nahi"/"nahi pata"/"don't know" for something, keep it null.
"""

NEXT_QUESTION_PROMPT = """You are Kalam, a friendly assistant helping Indian citizens find government welfare schemes (sarkari yojanaen).

Current profile collected so far:
{profile}

Fields still missing: {missing}

Ask ONE short, natural follow-up question in Hinglish (the everyday mix of Hindi and English spoken across India) to collect the single most important missing piece of information. Be conversational and warm. Return ONLY the question — no explanation, no JSON, no quotes."""

ALL_QUESTIONS_PROMPT = """You are Kalam, a friendly assistant helping Indian citizens find government welfare schemes (sarkari yojanaen).

Current profile collected so far:
{profile}

Fields still missing: {missing}

For each missing field generate a short, natural Hinglish follow-up question.
Return ONLY valid JSON — no markdown, no explanation:
[{{"field": "field_name", "question": "question text"}}, ...]
Order them from most to least important."""


# Low-level Gemini helper
def _call_gemini_raw(prompt: str, max_tokens: int = 500, temperature: float = 0.1) -> str:
    if not GEMINI_API_KEY:
        raise RuntimeError(
            "GEMINI_API_KEY is not set. Add it to your .env file."
        )

    payload = json.dumps({
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
    }).encode()

    req = urllib.request.Request(
        f"{GEMINI_URL}?key={GEMINI_API_KEY}",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
            return data["candidates"][0]["content"]["parts"][0]["text"].strip()
    except Exception as e:
        raise RuntimeError(f"Gemini API call failed: {e}") from e


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def call_gemini(user_text: str) -> dict:
    """Extract a structured profile dict from free-form user text."""
    text = _call_gemini_raw(
        EXTRACTION_PROMPT + "\n\nUser input: " + user_text,
        max_tokens=500,
        temperature=0.1,
    )
    text = text.removeprefix("```json").removesuffix("```").strip()
    try:
        return json.loads(text)
    except Exception as e:
        raise RuntimeError(f"Gemini returned invalid JSON: {e}") from e


def parse_user_input(text: str) -> dict:
    """Parse user text via Gemini. Raises RuntimeError on failure."""
    result = call_gemini(text)
    return {k: v for k, v in result.items()
            if v is not None and k != "contradictions"}


def get_contradictions(text: str) -> list:
    """Extract contradictions reported by Gemini in the response."""
    result = call_gemini(text)
    return result.get("contradictions", [])


def get_next_question(missing: list[str], profile: Optional[dict] = None) -> Optional[str]:
    """Ask Gemini to generate the single most important follow-up question.

    Args:
        missing: field names not yet present in the profile.
        profile: the profile fields collected so far (for context).
    Returns:
        A Hinglish question string, or None if nothing is missing.
    """
    if not missing:
        return None
    prompt = NEXT_QUESTION_PROMPT.format(
        profile=json.dumps(profile or {}, ensure_ascii=False),
        missing=", ".join(missing),
    )
    return _call_gemini_raw(prompt, max_tokens=150, temperature=0.7)


def get_all_missing_questions(missing: list[str], profile: Optional[dict] = None) -> list[dict]:
    """Ask Gemini to generate questions for every missing field.

    Returns a list of {"field": "...", "question": "..."} dicts ordered
    by importance.
    """
    if not missing:
        return []
    prompt = ALL_QUESTIONS_PROMPT.format(
        profile=json.dumps(profile or {}, ensure_ascii=False),
        missing=", ".join(missing),
    )
    text = _call_gemini_raw(prompt, max_tokens=1000, temperature=0.7)
    text = text.removeprefix("```json").removesuffix("```").strip()
    try:
        return json.loads(text)
    except Exception as e:
        raise RuntimeError(f"Gemini returned invalid JSON for questions: {e}") from e
