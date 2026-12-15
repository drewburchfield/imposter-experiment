# CLAUDE.md

Guidance for coding agents working in this repository.

## Project Overview

**The Imposter Experiment** combines two educational tools in one FastAPI + React deployment:

- **AI Game Simulation** (`/`):
  - **System 2 Players**: Generative LLM agents (OpenRouter in production, or zero-key local Vibe Proxy at `http://localhost:8317/v1`) playing social deduction with visible inner monologue and post-game popcorn table talk.
  - **System 1 Referee & Live Suspicion Radar**: Google's **Gemini Decisions API** (`gemini-decision-1`, ~200ms latency, 0 output tokens) evaluating `noul`, `choice`, and `score` questions in parallel after every clue.
  - **Nano Banana 3 Visual Storytelling**: Google's `gemini-nano-banana-3` (with automatic Vibe Proxy `gemini-3.1-flash-image` fallback) painting "The Imposter's Mind's Eye" from public clues alone after each round plus a Tech-Noir Case File Reveal Poster.
- **Statistical Modeling Simulator** (`/simulator`, built from `ai_game_simulation/frontend/public/simulator.html`): Standalone Monte Carlo simulator demonstrating the Law of Large Numbers on Jen's 3-round sequence (`(3/17) * (14/17) * (2/18) = 1.61%`, vs `6.00%` for any 2 of 3).

## Architecture

1. **Backend (`ai_game_simulation/src/`)**
   - `game_engine/engine.py` — Unified state machine (`GameEngine.run_game()`) used by both FastAPI SSE and CLI.
   - `game_engine/player.py` — `AIPlayer` builds strict `[system, user]` prompts for clues, sequential voting, and post-game table talk.
   - `game_engine/validation.py` — Deterministic clue validation, win conditions, and tie-breaking.
   - `game_engine/history.py` — SQLite persistence (`games`, `actions`, `analytics`) using `DATABASE_PATH`.
   - `ai/openrouter_sdk.py` — Async OpenAI SDK client supporting OpenRouter and local Vibe Proxy (`LLM_PROVIDER=vibeproxy` + `VIBE_PROXY_URL`) with fenced-JSON recovery and honest fallback attribution.
   - `ai/decisions.py` — Async `GeminiDecisionsClient` (`gemini-decision-1` via `google-genai` `v1beta`).
   - `ai/nano_banana.py` — Async `NanoBananaArtist` (`gemini-nano-banana-3` via `google-genai`, or `gemini-3.1-flash-image` via Vibe Proxy) writing validated artwork files into `ART_DIR`.
   - `api/main.py` — FastAPI server with `lifespan` shared clients, strict `CreateGameRequest` bounds, per-IP rate limiting, global concurrent game cap, SSE streaming, SQLite history/replay endpoints, `/api/art/{filename}`, `/api/game/{id}/poster`, and safe static SPA/simulator serving.

2. **Frontend (`ai_game_simulation/frontend/`)**
   - React 19 + TypeScript + Vite.
   - `hooks/useGameStream.ts` — SSE stream buffer scoped to `gameId` so new games reset cleanly.
   - `components/TheaterStage.tsx` — Active speaker spotlight, unified clue/vote history inspection, live System 1 Suspicion Radar, Nano Banana 3 Mind's Eye gallery, post-game discussion feed, and player status gallery.
   - `components/ImposterReveal.tsx` — Post-game reveal modal with System 1 vs System 2 showdown metrics and downloadable Noir Case File Poster.

## Development & Security Commands

```bash
# Backend setup & server (run from ai_game_simulation/)
cd ai_game_simulation
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env

# Run API server (OpenRouter or local Vibe Proxy)
LLM_PROVIDER=vibeproxy VIBE_PROXY_URL=http://localhost:8317/v1 uvicorn src.api.main:app --reload --port 8000

# Backend tests & lint
PYTHONPATH=. pytest tests/ -v
ruff check src cli_game.py tests

# Frontend lint, audit & build
cd ai_game_simulation/frontend
npm ci
npm audit --audit-level=high
npm run lint
npm run build

# Repo-wide security scans
gitleaks detect --source . --config .gitleaks.toml
semgrep scan --config auto ai_game_simulation/src ai_game_simulation/frontend/src ai_game_simulation/frontend/public ai_game_simulation/Dockerfile docker-compose.yml
```

## Deployment (Bigbot / Docker)

Deployed as a single non-root Docker container via `docker-compose.yml` + `ai_game_simulation/Dockerfile` (e.g., on Bigbot, persisting `/app/data` in a Docker volume and optionally reaching Bigbot's Vibe Proxy via `http://host.docker.internal:8317/v1`). No Fly.io configuration is used.
