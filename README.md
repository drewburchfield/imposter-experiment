# The Imposter Experiment v2

Watch frontier LLMs bluff, interrogate, and vote out a hidden imposter while a zero-token System 1 model scores every clue live. What started as a breakfast table probability question became a Monte Carlo lab and a multi-model social deduction arena.

**Try it live:**
[AI Game Simulation](https://imposter.drewburchfield.com/) |
[Probability Lab](https://imposter.drewburchfield.com/simulator)

<p align="center">
  <img src="ai_game_simulation/frontend/public/og-image.png" alt="The Imposter Experiment v2" width="100%">
</p>

---

## Featured

> **[Presented at AI Tinkerers Nashville](https://nashville.aitinkerers.org/talks/rsvp_5m6nlurQ1fo)** (Jan 29, 2026) | 4.5/5 audience rating
>
> Featured in [AI Tinkerers Community Spotlights #15](https://post-training.aitinkerers.org/p/community-spotlights-issue-15), distributed to the national builder community across 20+ cities.
>
> *"Loved the human side of this as well as the implementation. It sparked so many ideas."*

---

## The Story Behind This Project

I was sitting at the breakfast table the morning after an evening of family games, including Imposter (also known as The Chameleon, Spyfall, or Insider). My niece Leah was scribbling calculations on paper, trying to figure out why her Aunt Jen had been selected as the imposter *twice* across three games.

We worked through the math together by hand (mostly her):
- Round 1: 3 imposters out of 17 players, Jen selected
- Round 2: 3 imposters out of 17 players, Jen not selected
- Round 3: 2 imposters out of 18 players, Jen selected

**The answer:** **1.61% probability** (about 1 in 62) for that exact sequence, or **6.00%** (about 1 in 17) for any 2 of 3 rounds.

We built a Monte Carlo simulator to watch thousands of runs converge to 1.61%. Once that worked, the next question followed: what happens if frontier AI models actually play the game against each other, bluffing, cross-examining, and voting in real time?

---

## What's New in v2

- **Broadcast Round Table UI** (`TableSetupLobby`, `BroadcastTable`): Named seats around a live table with three viewer lenses:
  - **Play Along**: Secret word and thoughts stay hidden so you can guess the imposter before the reveal and compare your pick against Instant Read and the AI table.
  - **X-Ray**: Watch every player's inner commentary, live suspicion bars, and what the imposter is picturing.
  - **Under the Hood**: Inspect exact model IDs, turn latencies, token counts, and System 1 vs System 2 comparison metrics.
- **Hot Seat Cross-Examination**: Before ballots drop, the top suspects face direct 1-on-1 questions from the table and defend their clues under pressure.
- **System 1 Referee & Live Suspicion Radar (`gemini-decision-2`)**: Powered by Google's Gemini Decisions API. After every clue, a single ~200ms forward pass scores clue craft (`score`), giveaway risk (`noul`), and calibrated per-player imposter probabilities (`noul` + `choice`) with **0 output tokens**.
- **Nano Banana 3 Visual Storytelling (`gemini-nano-banana-3`)**: Paints "What the Imposter Pictures" after each clue round using only the category and public clues (never the secret word), plus a downloadable Tech-Noir Case File Poster at reveal. Falls back cleanly to Vibe Proxy (`gemini-3.1-flash-image`) for local testing.
- **Player-Count-Scaled Skill Disparity**: 4 to 5 player tables play balanced (`sharp`), 6 to 7 player tables introduce subtle style variation (`sharp` + `casual`), and 8 to 12 player party tables unlock the full `sharp` / `casual` / `wildcard` / `rookie` spread, with per-seat overrides in the customizer.
- **Post-Game Table Talk & SQLite Replays**: Revealed imposters and civilians react after the vote, and every completed match saves to SQLite for instant replay.
- **Public Deploy Hardening**: SQLite-backed per-IP hourly and global daily game/image budgets (`BEGIN IMMEDIATE`), proxy-safe client IP extraction (`TRUST_PROXY_HEADERS`), invisible honeypot trap, strict prompt-label validation, and optional Cloudflare Turnstile verification.

<table>
  <tr>
    <td width="50%"><strong>Probability Lab</strong><br><img src="docs/screenshots/stats-simulation.png" alt="Statistical Modeling Page"></td>
    <td width="50%"><strong>Broadcast Round Table (v2)</strong><br><img src="docs/screenshots/ai-game-playing.png" alt="The Imposter Experiment v2 Broadcast Round Table"></td>
  </tr>
</table>

---

## Quick Start

### Probability Lab

The Monte Carlo simulator is served directly by the FastAPI app at `/simulator`, or you can open the standalone HTML file locally:

```bash
open ai_game_simulation/frontend/public/simulator.html
```

### AI Game Simulation

**Backend Setup:**
```bash
cd ai_game_simulation
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Add OPENROUTER_API_KEY (or VIBE_PROXY_URL for local testing)
# Optional: add GEMINI_API_KEY for System 1 (gemini-decision-2) and Nano Banana 3
```

**Run Locally (Single Server):**
```bash
cd ai_game_simulation/frontend
npm ci && npm run build

cd ..
uvicorn src.api.main:app --reload --port 8080
```

Visit `http://localhost:8080/` for the game or `http://localhost:8080/simulator` for the Probability Lab.

**Run CLI Demo:**
```bash
cd ai_game_simulation
python cli_game.py --word piano --category music --players 6 --imposters 1 --rounds 2
```

**Run Test Suite & Checks:**
```bash
cd ai_game_simulation
ruff check src cli_game.py tests
PYTHONPATH=. pytest tests/ -v

cd frontend
npm run lint && npm run build && npm audit --audit-level=high
```

---

## Architecture

### System 1 + System 2 Design

- **System 2 Players (`OpenRouterSDKClient`)**: Each seat is an independent generative LLM returning structured Pydantic JSON (`ClueResponse`, `CrossExamQuestionResponse`, `CrossExamDefenseResponse`, `SingleVoteResponse`, `DiscussionMessageResponse`) with per-action token limits and automatic model fallback. Supports both **OpenRouter** in production and zero-key local **Vibe Proxy** for development.
- **System 1 Referee (`GeminiDecisionsClient`)**: Evaluates every clue against the current board via Google's `gemini-decision-2` Decisions API in a single forward pass with zero output tokens.
- **Visual Engine (`NanoBananaArtist`)**: Runs asynchronous round sketches (`minds_eye`) while gameplay continues and generates idempotent, rate-limited Case File Posters (`POST /api/game/{id}/poster`).

### Project Layout

**Backend (`ai_game_simulation/src/`):**
- `game_engine/`: `engine.py` (unified async loop), `player.py` (strict role isolation), `roster.py` (named seats, archetypes, mystery word bank), `validation.py` (clue and win rules), `history.py` (SQLite persistence and replays)
- `ai/`: `openrouter_sdk.py` (OpenRouter + Vibe Proxy client), `decisions.py` (Gemini Decisions System 1), `nano_banana.py` (Nano Banana 3 image engine), `prompts.py`, `schemas.py`
- `api/`: `main.py` (FastAPI REST + SSE streaming + SPA static serving), `security.py` (rate limits, daily caps, honeypot, Turnstile, input validation)

**Frontend (`ai_game_simulation/frontend/src/`):**
- `App.tsx`: SSE live stream and SQLite replay orchestration
- `hooks/useGameStream.ts`: Speed-controlled SSE playback with clean session isolation
- `components/TableSetupLobby.tsx`: Presets, customizer, Recent Games, honeypot, and auto-mounted Turnstile widget
- `components/BroadcastTable.tsx`: Round table stage, Hot Seat center spotlight, human guess bar, and tabbed Player Notes / Instant Read / Table Log inspector

```text
GameEngine -> Events -> SSE Stream -> useGameStream -> Derived State -> BroadcastTable
                |
                +-> SQLite (games, actions, usage_events) + Nano Banana 3 art/
```

---

## Environment Variables

See `ai_game_simulation/.env.example` and `ai_game_simulation/.env.op` for templates:

```env
# System 2 LLM backend (OpenRouter for production, or Vibe Proxy locally)
OPENROUTER_API_KEY=sk-or-v1-...
# LLM_PROVIDER=vibeproxy
# VIBE_PROXY_URL=http://localhost:8317/v1

# Google AI Studio key -> enables System 1 (gemini-decision-2) + Nano Banana 3
GEMINI_API_KEY=...

# Storage & logging
DATABASE_PATH=./data/games.db
ART_DIR=./data/art
LOG_LEVEL=INFO

# Public deploy hardening (set behind Cloudflare / reverse proxy)
TRUST_PROXY_HEADERS=true
ECONOMY_MODELS_ONLY=true
MAX_CONCURRENT_GAMES=5
MAX_GAMES_PER_IP_PER_HOUR=10
MAX_GAMES_PER_PERSON_PER_DAY=10
MAX_GAMES_PER_DAY=60
MAX_IMAGES_PER_DAY=150
MAX_POSTERS_PER_IP_PER_HOUR=10
MAX_LIFETIME_USD=20
# TURNSTILE_SITE_KEY=...
# TURNSTILE_SECRET_KEY=...
```

---

## The Mathematics (Probability Lab)

Round selection probabilities for Jen's scenario:
- `p1 = 3/17 = 0.1765`
- `p2 = 3/17 = 0.1765` (`1 - p2 = 14/17 = 0.8235`)
- `p3 = 2/18 = 0.1111`

Exact ordered sequence (Selected, Not Selected, Selected):

```text
P(Yes, No, Yes) = (3/17) * (14/17) * (2/18) = 0.01615 (1.61%, about 1 in 62)
```

Any 2 of 3 rounds:

```text
P(X=2) = P(Yes, Yes, No) + P(Yes, No, Yes) + P(No, Yes, Yes) = 0.05998 (6.00%, about 1 in 17)
```

---

## Credits & License

**Co-created by:**
- **Leah Alisago**: Original question and statistical curiosity
- **Drew Burchfield**: Architecture, development, and AI integration

Licensed under the [GNU General Public License v3.0](LICENSE). Attribution to Drew Burchfield and Leah Alisago is required for derivative distributions.
