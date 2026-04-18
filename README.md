# Kalam

A conversational assistant that helps Indian citizens find government welfare schemes (sarkari yojanaen) they're eligible for. Users describe their situation in Hindi, English, or Hinglish — Kalam extracts their profile and matches it against scheme eligibility rules.

## How it works

1. User types their situation in the chat ("Mai 35 saal ka kisan hoon, Bihar se")
2. Gemini 2.5 Flash extracts structured profile fields from the free-form text
3. Kalam asks follow-up questions in Hinglish until enough fields are collected
4. The rule engine matches the profile against all active schemes and ranks results
5. Expanding a scheme card shows a rule-by-rule eligibility breakdown and document checklist

## Setup

**Prerequisites:** Python 3.11+, a [Gemini API key](https://aistudio.google.com/app/apikey)

```bash
git clone <repo-url>
cd kalam
pip install flask flask-cors python-dotenv
echo "GEMINI_API_KEY=your_key_here" > .env
python app.py
```

Open [http://localhost:5000](http://localhost:5000).

## Schemes covered

The engine matches against schemes including PM Kisan, PMAY (Urban & Rural), PM Ujjwala Yojana, MGNREGS, PM Mudra Yojana, PM SVANidhi, and others defined in `data/schemes.json`.

## Tech stack

- **Backend:** Python / Flask (stateless API)
- **NLP:** Google Gemini 2.5 Flash (extraction + follow-up question generation)
- **Frontend:** Single-file React + Babel (no build step)
- **Rule engine:** Pure Python, JSON-defined eligibility rules with AND/OR condition trees
