# CLAUDE.md

Guidance for coding agents working in this repository.

## Project Overview

**The Imposter Experiment** combines two educational tools in one FastAPI + React deployment:

- **AI Game Simulation** (`/`): System 2 LLM agents (via OpenRouter) play social deduction with visible inner monologue, paired with a **System 1 Referee & Live Suspicion Radar** powered by Google's **Gemini Decisions API** (`gemini-decision-1`, ~200ms latency, 0 output tokens, calibrated probabilities).
- **Statistical Modeling Simulator** (`/simulator`, built from `ai_game_simulation/frontend/public/simulator.html`): Standalone Monte Carlo simulator demonstrating the Law of Large Numbers on Jen's 3-round sequence (`(3/17) * (14/17) * (2/18) = 1.61%`, vs `6.00%` for any 2 of 3).

## Architecture

1. **Backend (`ai_game_simulation/src/`)**
   - `game_engine/engine.py` — Unified state machine (`GameEngine.run_game()`) used by both FastAPI SSE and CLI. Emits `game_start`, `round_start`, `player_thinking`, `clue`, `system1_analysis`, `validation_error`, `round_end`, `voting_start`, `voting_round_start`, `vote`, `elimination`, and `game_complete`.
   - `game_engine/player.py` — `AIPlayer` builds clean `[system, user]` prompts per turn.
   - `game_engine/validation.py` — Deterministic clue validation, win conditions, and tie-breaking.
   - `game_engine/history.py` — SQLite persistence (`games`, `actions`, `analytics`) using `DATABASE_PATH`.
   - `ai/openrouter_sdk.py` — Async OpenAI SDK client pointing at OpenRouter with validated `AVAILABLE_MODELS` allowlist, structured Pydantic outputs, and fallback attribution.
   - `ai/decisions.py` — Async `GeminiDecisionsClient` calling Google's Gemini Decisions API (`gemini-decision-1` via `google-genai` `v1beta`) for parallel `noul`, `choice`, and `score` evaluation with zero output tokens. Gracefully disables when `GEMINI_API_KEY` is unset.
   - `api/main.py` — FastAPI server with `lifespan` shared clients, strict `CreateGameRequest` bounds, per-IP rate limiting, global concurrent game cap, SSE streaming, SQLite history endpoints, and safe static SPA/simulator serving.

2. **Frontend (`ai_game_simulation/frontend/`)**
   - React 19 + TypeScript + Vite.
   - `hooks/useGameStream.ts` — SSE stream buffer with speed-controlled playback and clean state resets on new games.
   - `components/TheaterStage.tsx` — Active speaker spotlight, unified clue/vote history inspection, live System 1 Suspicion Radar, and player status gallery.
   - `components/GameControls.tsx` — Play/pause, speed controls, results, and new game actions.
   - `components/ImposterReveal.tsx` — Post-game reveal modal with System 1 vs System 2 showdown metrics.

## Development Commands

```bash
# Backend setup & server (run from ai_game_simulation/)
cd ai_game_simulation
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # Add OPENROUTER_API_KEY and optional GEMINI_API_KEY

# Run API server
uvicorn src.api.main:app --reload --port 8000

# Run CLI game
python cli_game.py --word beach --category nature --players 6 --imposters 2 --rounds 2

# Run backend tests
pytest tests/ -v

# Frontend dev & build
cd ai_game_simulation/frontend
npm ci
npm run dev
npm run lint
npm run build
```

## Deployment

Single consolidated Docker deployment via `ai_game_simulation/Dockerfile` and `ai_game_simulation/fly.toml` (with persistent `/app/data` Fly volume mount for SQLite). Local container testing via root `docker-compose.yml`.
