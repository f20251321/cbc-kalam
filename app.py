"""
Flask API for Indian welfare scheme eligibility engine.

Endpoints:
  POST /parse   — parse user text, merge into profile, detect contradictions
  POST /match   — match a complete profile against all schemes
  POST /explain — explain a single scheme match with full rule breakdown

Gemini API key loaded from .env (never exposed to frontend).
"""

import os
from dataclasses import asdict, fields as dc_fields
from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS
from dotenv import load_dotenv

# Load .env before importing engine modules (they read GEMINI_API_KEY)
load_dotenv()

import engine.nlp_parser as nlp
import engine.matcher as matcher

# Inject the Gemini key into the parser module
nlp.GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

app = Flask(__name__)
CORS(app)

# Path to schemes data (relative to where the server is started)
SCHEMES_PATH = os.path.join(os.path.dirname(__file__), "data", "schemes.json")

# All valid fields on UserProfile
PROFILE_FIELDS = {f.name for f in dc_fields(matcher.UserProfile)}


# ── Helpers ──────────────────────────────────────────────────────────────

def build_profile(d: dict) -> matcher.UserProfile:
    """Create a UserProfile from a dict, ignoring unknown keys."""
    clean = {k: v for k, v in d.items() if k in PROFILE_FIELDS}
    return matcher.UserProfile(**clean)


def get_missing_fields(profile_dict: dict) -> list[str]:
    """Return profile fields that are still None / missing."""
    return [f for f in PROFILE_FIELDS if profile_dict.get(f) is None]


def detect_contradictions(old_profile: dict, new_fields: dict) -> list[dict]:
    """Compare newly extracted fields against the existing profile.

    Returns a list like [{"field": "age", "old": 25, "new": 35}] for any
    field that already had a value and the new extraction disagrees.
    """
    contradictions = []
    for key, new_val in new_fields.items():
        if key not in PROFILE_FIELDS:
            continue
        old_val = old_profile.get(key)
        if old_val is not None and new_val is not None and old_val != new_val:
            contradictions.append({
                "field": key,
                "old": old_val,
                "new": new_val,
            })
    return contradictions


def scheme_result_to_dict(r: matcher.SchemeResult) -> dict:
    """Serialize a SchemeResult to a JSON-friendly dict."""
    return {
        "scheme_id": r.scheme_id,
        "scheme_name": r.scheme_name,
        "match_level": r.match_level.value,
        "confidence_score": r.confidence_score,
        "gaps": r.gaps,
        "ambiguity_warnings": r.ambiguity_warnings,
        "documents_needed": r.documents_needed,
        "prerequisites": r.prerequisites,
        "prerequisite_suggestions": r.prerequisite_suggestions,
        "status": r.status,
    }


def scheme_result_to_dict_full(r: matcher.SchemeResult) -> dict:
    """Like scheme_result_to_dict but includes rules_evaluated."""
    d = scheme_result_to_dict(r)
    d["rules_evaluated"] = [
        {
            "rule_field": rr.rule_field,
            "passed": rr.passed,
            "confidence": rr.confidence,
            "source": rr.source,
            "reason": rr.reason,
        }
        for rr in r.rules_evaluated
    ]
    return d


# ── Endpoints ────────────────────────────────────────────────────────────

@app.route("/parse", methods=["POST"])
def parse():
    """Parse user text, merge into existing profile, flag contradictions.

    Request JSON:
      { "text": "Mai 35 saal ka kisan hoon",
        "profile": { ...existing profile dict... } }

    Response JSON:
      { "extracted": { new fields },
        "profile":   { merged profile },
        "contradictions": [ {"field", "old", "new"} ... ],
        "next_question": "..." or null,
        "missing_fields": [ ... ] }
    """
    data = request.get_json(force=True)
    text = data.get("text", "")
    existing = data.get("profile", {}) or {}

    if not text.strip():
        return jsonify({"error": "No text provided"}), 400

    # 1. Extract fields from user text
    extracted = nlp.parse_user_input(text)

    # 2. Detect contradictions between old profile and new extraction
    contradictions = detect_contradictions(existing, extracted)

    # 3. Merge — new values overwrite old (latest info wins)
    merged = {**existing}
    for k, v in extracted.items():
        if k in PROFILE_FIELDS and v is not None:
            merged[k] = v

    # 4. Figure out what's still missing
    missing = get_missing_fields(merged)

    # 5. Get next follow-up question (Gemini generates it with full profile context)
    next_q = nlp.get_next_question(missing, merged)

    return jsonify({
        "extracted": extracted,
        "profile": merged,
        "contradictions": contradictions,
        "next_question": next_q,
        "missing_fields": missing,
    })


@app.route("/match", methods=["POST"])
def match():
    """Match a profile against all active schemes.

    Request JSON:
      { "profile": { ...profile dict... } }

    Response JSON:
      { "results": [ { scheme_id, scheme_name, match_level, ... } ] }
    """
    data = request.get_json(force=True)
    profile_dict = data.get("profile", {}) or {}

    profile = build_profile(profile_dict)
    results = matcher.match_all(profile, schemes_path=SCHEMES_PATH)

    return jsonify({
        "results": [scheme_result_to_dict(r) for r in results],
    })


@app.route("/explain", methods=["POST"])
def explain():
    """Explain a single scheme match with full rule breakdown.

    Request JSON:
      { "profile": { ... }, "scheme_id": "pm_kisan" }

    Response JSON:
      { "scheme_id": "pm_kisan",
        "explanation": "human-readable text",
        "result": { ...full result with rules_evaluated... } }
    """
    data = request.get_json(force=True)
    profile_dict = data.get("profile", {}) or {}
    scheme_id = data.get("scheme_id", "")

    if not scheme_id:
        return jsonify({"error": "scheme_id is required"}), 400

    profile = build_profile(profile_dict)

    # Load schemes and find the requested one
    schemes = matcher.load_schemes(SCHEMES_PATH)
    target = None
    for s in schemes:
        if s["id"] == scheme_id:
            target = s
            break

    if target is None:
        return jsonify({"error": f"Scheme '{scheme_id}' not found"}), 404

    result = matcher.match_scheme(target, profile)
    explanation = matcher.explain_result(result)

    return jsonify({
        "scheme_id": scheme_id,
        "explanation": explanation,
        "result": scheme_result_to_dict_full(result),
    })


# ── Frontend ─────────────────────────────────────────────────────────────

FRONTEND_DIR = os.path.dirname(os.path.abspath(__file__))


@app.route("/")
def index():
    return send_from_directory(FRONTEND_DIR, "index.html")


# ── Run ──────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)