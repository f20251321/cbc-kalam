# Kalam — Architecture Document

## 1. System Diagram

```
┌─────────────────────────────────────────────────────────┐
│                        Browser                          │
│                                                         │
│  ┌──────────────────────────────────────────────────┐   │
│  │   index.html  (React, single-file, Babel CDN)    │   │
│  │                                                  │   │
│  │  ┌─────────────┐      ┌────────────────────────┐ │   │
│  │  │  Chat Panel │      │  Profile / Results     │ │   │
│  │  │  (messages, │      │  Sidebar               │ │   │
│  │  │   input)    │      │  (chips, scheme cards) │ │   │
│  │  └──────┬──────┘      └────────────────────────┘ │   │
│  └─────────┼────────────────────────────────────────┘   │
│            │  fetch POST /parse, /match, /explain       │
└────────────┼────────────────────────────────────────────┘
             │  HTTP (localhost:5000)
             V
┌─────────────────────────────────────────────────────────┐
│                  Flask  (app.py)                        │
│                                                         │
│  POST /parse ─> nlp_parser.call_gemini()                │
│                       │                                 │
│                       V                                 │
│              Google Gemini 2.5 Flash API                │
│         (extracts profile fields from free-form text,   │
│          generates contextual follow-up question)       │
│                       │                                 │
│                  profile merged,                        │
│                  contradictions detected                │
│                                                         │
│  POST /match ─> matcher.match_all()                     │
│                       │                                 │
│                       V                                 │
│              data/schemes.json  -> rule evaluation      │
│              data/ambiguity_map.json                    │
│                                                         │
│  POST /explain ► matcher.match_scheme()                 │
│               + matcher.explain_result()                │
│                                                         │
│  GET  /       -> serves index.html (root dir)           │
└─────────────────────────────────────────────────────────┘
             │
             V
┌─────────────────────────────────────────────────────────┐
│                  engine/                                │
│                                                         │
│  nlp_parser.py   — all NLP via Gemini: extraction,      │
│                    contradiction detection, follow-up Q │
│  matcher.py      — UserProfile dataclass, rule engine,  │
│                    SchemeResult, explain_result()       │
└─────────────────────────────────────────────────────────┘
             │
             V
┌─────────────────────────────────────────────────────────┐
│                   data/                                 │
│                                                         │
│  schemes.json       — scheme definitions + eligibility  │
│                        rules (JSON, ~50 KB)             │
│  ambiguity_map.json — field→ambiguity warning strings   │
│  edge_cases.json    — test fixture inputs               │
└─────────────────────────────────────────────────────────┘
```

**Request flow — single chat turn:**

1. User types in the browser; frontend `POST /parse` with `{text, profile}`.
2. Flask sends the text to Gemini, which extracts profile fields and flags any contradictions. Gemini also generates the next follow-up question given what's already been collected.
3. When ≥ 5 fields are filled, the frontend auto-fires `POST /match`; the matcher evaluates every scheme rule and returns `fully_qualifies / almost_qualifies / does_not_qualify` with a confidence score.
4. Expanding a scheme card triggers `POST /explain`, which returns a rule-by-rule breakdown and document checklist.

---

## 2. Three Key Technical Decisions

### Decision 1 — Everything goes through Gemini, no fallbacks

The entire NLP layer — extracting profile fields, detecting contradictions, and generating follow-up questions is handled by Gemini 2.5 Flash. There is no regex, no keyword matching, no hardcoded question bank. If the API isn't available, the app throws an error rather than quietly continuing with degraded output.

**What we considered instead:**

| Alternative | Why we didn't go with it |
|---|---|
| Keyword + regex extraction | The problem is that it gives a false sense of working — it can silently miss things or get them wrong, and the user would get scheme results based on a half-filled profile with no warning. Also, maintaining 300+ keyword entries across Hindi, Hinglish, and English variants is a losing battle. |
| Local LLM (e.g., llama.cpp) | The hardware requirement doesn't match where this is likely to be deployed. CPU inference latency would make the chat feel broken. |

**The trade-off:** The app now has a hard dependency on Gemini. If the API is down or the key hits quota, nothing works. That's a real production concern, but it's the honest failure mode — better than returning wrong answers confidently.

---

### Decision 2 — Single HTML file, no build step

The entire frontend is one `index.html`. React and Babel are loaded from a CDN, and the JSX is compiled in the browser on page load. No Node, no `npm install`, no build pipeline.

**What we considered instead:**

| Alternative | Why we didn't go with it |
|---|---|
| Vite or Create React App | For a prototype this would mean setting up Node, running a build every time something changes, and serving a `dist/` folder. That's overhead that doesn't buy us anything yet. |
| Plain HTML + vanilla JS | React's component model earns its keep here — the chat history, profile chips, expandable scheme cards, and mobile bottom sheet would be really messy to manage as raw DOM. |
| Server-rendered Jinja2 templates | Every interaction would need a round-trip to the server. The chat needs to feel instant, which means client-side state. |

**The trade-off:** Babel in the browser adds a noticeable load time, especially on low-end Android devices on 4G — which is exactly who this is built for. This is the thing to fix before launch.

---

### Decision 3 — The server remembers nothing; the browser holds the profile

Flask is completely stateless. The browser keeps the user's profile in memory and sends it with every request. The server merges in whatever Gemini extracted, checks for contradictions, and sends the updated profile back.

**What we considered instead:**

| Alternative | Why we didn't go with it |
|---|---|
| Server-side sessions (Flask-Session + Redis) | This adds infrastructure we don't need yet — Redis to run, session expiry to manage, and more complexity if we ever want to scale horizontally. |
| Database-backed history | Even more overhead. Schema, migrations, an ORM. Not worth it when we're still figuring out what the product actually needs. |
| Profile in the URL / query params | The profile dict can get large and it's structured data — query params are the wrong tool for this. |

**The trade-off:** Refresh the page and everything is gone. There's no way to resume a conversation, and we have no server-side record of what users are asking. Both of those will matter eventually.

---

## 3. Two Most Critical Production-Readiness Gaps

### Gap 1 — One API key, no rate limiting, no auth

Right now there's a single Gemini API key in a `.env` file, and any request that hits the server uses it. There's no login, no per-user limits, nothing stopping someone from hammering the endpoint and exhausting the quota in minutes. When the quota runs out, every call fails with an unformatted 500 error — the user just sees something broken.

This is the gap that would end the service fastest. One bad day of traffic, or one person running a script against it, and the app is down for everyone until the quota resets or the bill gets paid.

What needs to happen before this goes live: rate limiting per IP or per user, a human-readable error message when Gemini quota is hit, and the API key moved out of a `.env` file into something like a secrets manager. Some kind of access gate — even just a shared passphrase — before the URL is public.

---

### Gap 2 — The frontend will be too slow for the actual users

The page loads a 2.5 MB Babel library from Cloudflare's CDN and then compiles all the JSX in the browser before anything renders. On a mid-range Android phone on a rural 4G connection — which is the realistic device for someone asking about PM Kisan or PMAY — this is going to feel broken.

On top of the performance issue: if Cloudflare or Google Fonts is unreachable, the app is a white screen. There are no fallbacks, no bundled copies of anything.

The fix is a proper build step — run Vite once, output a pre-compiled JS bundle, serve it directly from Flask. That drops the load to a fraction of the current size, removes the CDN dependencies, and makes the app work offline once loaded. It's not urgent for a demo but it's the first thing to do before putting a real URL in front of users.
