"""
FastAPI backend for AI Imposter Game Simulation.
Provides REST API and Server-Sent Events (SSE) streaming for real-time game
observation, plus System 1 (Google Gemini Decisions API) referee telemetry.
"""

import asyncio
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import json
import logging
import os
from pathlib import Path
import sqlite3
import time
from typing import Deque, Dict, Literal, Optional
import uuid

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from ..ai.decisions import GeminiDecisionsClient
from ..ai.openrouter_sdk import AVAILABLE_MODELS, OpenRouterSDKClient, is_valid_model_key
from ..game_engine.engine import GameConfig, GameEngine
from ..game_engine.history import GameHistory, init_database

load_dotenv()

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

# Security & resource limits (configurable via environment)
MAX_CONCURRENT_GAMES = int(os.getenv("MAX_CONCURRENT_GAMES", "5"))
MAX_GAMES_PER_IP_PER_HOUR = int(os.getenv("MAX_GAMES_PER_IP_PER_HOUR", "20"))
SESSION_TTL_SECONDS = int(os.getenv("SESSION_TTL_SECONDS", "900"))
RATE_LIMIT_WINDOW_SECONDS = 3600


@dataclass
class ManagedGameSession:
    """In-memory lifecycle wrapper for an active game session."""
    game_id: str
    engine: GameEngine
    history: GameHistory
    status: Literal["created", "running", "completed", "error"] = "created"
    created_at: float = field(default_factory=time.monotonic)


# Active game sessions & rate limit state
game_sessions: Dict[str, ManagedGameSession] = {}
ip_request_timestamps: Dict[str, Deque[float]] = {}
active_games_semaphore: Optional[asyncio.Semaphore] = None


def _get_client_ip(request: Request) -> str:
    """Extract client IP, respecting Fly.io / reverse proxy headers."""
    fly_ip = request.headers.get("fly-client-ip")
    if fly_ip:
        return fly_ip.strip()
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _check_rate_limit(client_ip: str) -> None:
    """Enforce sliding-window per-IP game creation limit."""
    now = time.monotonic()
    bucket = ip_request_timestamps.setdefault(client_ip, deque())
    cutoff = now - RATE_LIMIT_WINDOW_SECONDS
    while bucket and bucket[0] < cutoff:
        bucket.popleft()
    if len(bucket) >= MAX_GAMES_PER_IP_PER_HOUR:
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded. Please wait before starting another game.",
        )
    bucket.append(now)


def _evict_expired_sessions() -> None:
    """Remove stale sessions that were created but never streamed or already ended."""
    now = time.monotonic()
    expired = [
        gid
        for gid, sess in game_sessions.items()
        if (sess.status == "created" and now - sess.created_at > SESSION_TTL_SECONDS)
        or (sess.status in ("completed", "error") and now - sess.created_at > 60)
    ]
    for gid in expired:
        game_sessions.pop(gid, None)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize SQLite schema and shared LLM clients on startup; close on shutdown."""
    global active_games_semaphore
    init_database()
    active_games_semaphore = asyncio.Semaphore(MAX_CONCURRENT_GAMES)

    openrouter_key = os.getenv("OPENROUTER_API_KEY")
    app.state.openrouter_client = (
        OpenRouterSDKClient(api_key=openrouter_key) if openrouter_key else None
    )
    app.state.decisions_client = GeminiDecisionsClient()

    yield

    if app.state.openrouter_client is not None:
        await app.state.openrouter_client.aclose()
    if app.state.decisions_client is not None:
        await app.state.decisions_client.aclose()


app = FastAPI(
    title="Imposter Mystery - AI Game API",
    description="Observable AI imposter game with System 2 LLM players and System 1 Gemini Decisions referee",
    version="3.0.0",
    lifespan=lifespan,
)

# CORS: never combine wildcard origins with allow_credentials=True
_cors_env = os.getenv(
    "CORS_ORIGINS",
    "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000",
)
_allowed_origins = [origin.strip() for origin in _cors_env.split(",") if origin.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
)


# ============================================
# API MODELS
# ============================================

class CreateGameRequest(BaseModel):
    """Strictly validated request to create a new game."""
    word: str = Field(min_length=1, max_length=40)
    category: str = Field(min_length=1, max_length=40)
    num_players: int = Field(default=6, ge=4, le=12)
    num_imposters: int = Field(default=2, ge=1, le=4)
    num_rounds: int = Field(default=2, ge=1, le=5)
    num_voting_rounds: Optional[int] = Field(default=None, ge=1, le=4)
    model_strategy: Literal["mixed", "single", "role-based"] = "mixed"
    default_model: str = "gemini-3"
    model_distribution: Optional[Dict[str, int]] = None
    enable_system1: bool = True

    @model_validator(mode="after")
    def validate_game_rules(self) -> "CreateGameRequest":
        self.word = self.word.strip()
        self.category = self.category.strip()
        if not self.word or not self.category:
            raise ValueError("word and category must not be blank")

        if self.num_imposters >= self.num_players - 1:
            raise ValueError(
                "num_imposters must leave at least 2 more civilians than imposters (imposters < players - 1)"
            )

        if self.num_voting_rounds is not None and self.num_voting_rounds > self.num_imposters:
            raise ValueError("num_voting_rounds cannot exceed num_imposters")

        if not is_valid_model_key(self.default_model):
            raise ValueError(
                f"Unknown default_model '{self.default_model}'. "
                f"Allowed: {', '.join(sorted(AVAILABLE_MODELS))}"
            )

        if self.model_distribution is not None:
            total = 0
            for key, count in self.model_distribution.items():
                if not is_valid_model_key(key):
                    raise ValueError(
                        f"Unknown model '{key}'. Allowed: {', '.join(sorted(AVAILABLE_MODELS))}"
                    )
                if count < 0 or count > self.num_players:
                    raise ValueError(f"Invalid count {count} for model '{key}'")
                total += count
            if total == 0 or total > self.num_players:
                raise ValueError(
                    f"Sum of model_distribution counts ({total}) must be between 1 and {self.num_players}"
                )

        return self


class GameSession(BaseModel):
    """Response with game session info."""
    game_id: str
    status: str
    stream_url: str
    system1_enabled: bool


# ============================================
# ENDPOINTS
# ============================================

@app.get("/health")
async def health_check():
    """Health check endpoint for Fly.io."""
    return {"status": "healthy"}


@app.get("/api/status")
async def api_status(request: Request):
    """API status and System 1 availability metadata."""
    decisions_client: Optional[GeminiDecisionsClient] = getattr(
        request.app.state, "decisions_client", None
    )
    return {
        "app": "Imposter Mystery AI Game",
        "version": "3.0.0",
        "status": "running",
        "system1_enabled": bool(decisions_client and decisions_client.enabled),
        "system1_model": decisions_client.model if decisions_client and decisions_client.enabled else None,
        "available_models": {
            key: {"name": info["name"], "provider": info["provider"]}
            for key, info in AVAILABLE_MODELS.items()
        },
    }


@app.post("/api/game/create", response_model=GameSession)
async def create_game(payload: CreateGameRequest, request: Request):
    """Create a new game instance and return its SSE stream URL."""
    _evict_expired_sessions()
    _check_rate_limit(_get_client_ip(request))

    openrouter_client: Optional[OpenRouterSDKClient] = getattr(
        request.app.state, "openrouter_client", None
    )
    if openrouter_client is None:
        api_key = os.getenv("OPENROUTER_API_KEY")
        if not api_key:
            logger.error("OPENROUTER_API_KEY not configured")
            raise HTTPException(
                status_code=503,
                detail="AI service is not configured. Please set OPENROUTER_API_KEY.",
            )
        openrouter_client = OpenRouterSDKClient(api_key=api_key)
        request.app.state.openrouter_client = openrouter_client

    decisions_client: Optional[GeminiDecisionsClient] = getattr(
        request.app.state, "decisions_client", None
    )

    try:
        game_id = str(uuid.uuid4())
        config = GameConfig(
            word=payload.word,
            category=payload.category,
            num_players=payload.num_players,
            num_imposters=payload.num_imposters,
            num_rounds=payload.num_rounds,
            num_voting_rounds=payload.num_voting_rounds,
            model_strategy=payload.model_strategy,
            default_model=payload.default_model,
            model_distribution=payload.model_distribution,
            enable_system1=payload.enable_system1,
        )

        history = GameHistory(game_id)
        engine = GameEngine(
            config=config,
            openrouter_client=openrouter_client,
            decisions_client=decisions_client,
            history=history,
        )

        game_sessions[game_id] = ManagedGameSession(
            game_id=game_id,
            engine=engine,
            history=history,
        )

        return GameSession(
            game_id=game_id,
            status="created",
            stream_url=f"/api/game/{game_id}/stream",
            system1_enabled=engine.system1_active,
        )

    except ValueError as exc:
        logger.error("Invalid game configuration: %s", exc)
        raise HTTPException(status_code=400, detail=f"Invalid game configuration: {exc}")
    except sqlite3.Error as exc:
        logger.error("Database error creating game history: %s", exc)
        raise HTTPException(
            status_code=503,
            detail="Game history database is unavailable. Please try again later.",
        )
    except Exception:
        logger.exception("Unexpected error creating game")
        raise HTTPException(status_code=500, detail="Failed to create game. Please try again.")


@app.get("/api/game/{game_id}/stream")
async def stream_game(game_id: str):
    """
    Server-Sent Events stream of game progression driven by GameEngine.run_game().
    Rejects duplicate/reconnected streams for the same game_id to prevent state
    corruption and duplicate LLM spend.
    """
    session = game_sessions.get(game_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Game not found")

    if session.status != "created":
        raise HTTPException(
            status_code=409,
            detail=f"Game stream already {session.status}. Start a new game to play again.",
        )

    sem = active_games_semaphore or asyncio.Semaphore(MAX_CONCURRENT_GAMES)
    if sem.locked():
        raise HTTPException(
            status_code=503,
            detail="Server is currently running the maximum number of concurrent games. Please try again shortly.",
        )

    # Mark running immediately before yielding to prevent concurrent reconnect races
    session.status = "running"
    event_queue: asyncio.Queue = asyncio.Queue()

    async def emit_event(event: dict) -> None:
        await event_queue.put(event)

    async def run_game_task() -> None:
        async with sem:
            try:
                session.engine.set_event_callback(emit_event)
                await session.engine.run_game()
                session.status = "completed"
            except asyncio.CancelledError:
                session.status = "error"
                raise
            except Exception:
                session.status = "error"
                logger.exception("Error during game execution for game_id=%s", game_id)
                await event_queue.put(
                    {
                        "type": "error",
                        "message": "An internal error occurred while running the game. Please try starting a new game.",
                    }
                )
            finally:
                await event_queue.put(None)
                game_sessions.pop(game_id, None)

    async def event_generator():
        game_task = asyncio.create_task(run_game_task())
        try:
            while True:
                try:
                    event = await asyncio.wait_for(event_queue.get(), timeout=15.0)
                    if event is None:
                        break
                    yield f"data: {json.dumps(event)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            game_task.cancel()
            raise
        except Exception:
            logger.exception("Error in SSE event generator for game_id=%s", game_id)
            yield f"data: {json.dumps({'type': 'error', 'message': 'Stream interrupted unexpectedly.'})}\n\n"
        finally:
            if not game_task.done():
                game_task.cancel()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/game/{game_id}/history")
async def get_game_history(game_id: str):
    """Retrieve complete persisted game history."""
    try:
        history = await asyncio.to_thread(GameHistory.load_game, game_id)
    except sqlite3.OperationalError as exc:
        logger.error("Database connection failed loading game %s: %s", game_id, exc)
        raise HTTPException(
            status_code=503,
            detail="Game history database is temporarily unavailable.",
        )

    if not history:
        raise HTTPException(status_code=404, detail="Game not found")
    return history


@app.get("/api/games/list")
async def list_games(limit: int = Query(default=10, ge=1, le=100)):
    """List recent persisted games."""
    try:
        games = await asyncio.to_thread(GameHistory.list_games, limit)
        return {"games": games}
    except sqlite3.OperationalError as exc:
        logger.error("Database connection failed: %s", exc)
        raise HTTPException(
            status_code=503,
            detail="Game history database is temporarily unavailable. Please try again later.",
        )
    except sqlite3.Error as exc:
        logger.error("Database query failed: %s", exc)
        raise HTTPException(
            status_code=500,
            detail="Failed to retrieve game history.",
        )


# ============================================
# STATIC FILE SERVING
# ============================================

frontend_dist = (Path(__file__).parent.parent.parent / "frontend" / "dist").resolve()

if frontend_dist.exists():
    assets_dir = frontend_dist / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/")
    async def serve_spa():
        """Serve the React SPA."""
        index_file = frontend_dist / "index.html"
        if not index_file.is_file():
            logger.error("Frontend index.html not found at %s", index_file)
            raise HTTPException(status_code=503, detail="Application frontend is not available.")
        return FileResponse(index_file, media_type="text/html")

    @app.get("/simulator")
    async def serve_simulator():
        """Serve statistical probability simulator."""
        simulator_file = frontend_dist / "simulator.html"
        if not simulator_file.is_file():
            logger.warning("Simulator file not found at %s", simulator_file)
            raise HTTPException(status_code=404, detail="Simulator not found")
        return FileResponse(simulator_file, media_type="text/html")

    @app.get("/{full_path:path}")
    async def serve_spa_fallback(full_path: str):
        """Serve static assets safely or fall back to index.html for client-side routing."""
        if full_path.startswith("api/") or full_path == "health":
            raise HTTPException(status_code=404)

        try:
            file_path = (frontend_dist / full_path).resolve()
            if not file_path.is_relative_to(frontend_dist):
                logger.warning("Path traversal attempt detected: %s", full_path)
                raise HTTPException(status_code=403, detail="Access denied")

            if file_path.is_file():
                return FileResponse(file_path)
        except HTTPException:
            raise
        except (ValueError, OSError) as exc:
            logger.warning("Invalid path requested: %s - %s", full_path, exc)

        index_file = frontend_dist / "index.html"
        if not index_file.is_file():
            raise HTTPException(status_code=503, detail="Application cannot be loaded.")
        return FileResponse(index_file, media_type="text/html")
else:
    @app.get("/")
    async def root():
        """Development mode placeholder when frontend dist is not built."""
        return {
            "app": "Imposter Mystery AI Game",
            "version": "3.0.0",
            "status": "running",
            "mode": "development",
            "note": "Frontend not built. Run 'npm run build' in frontend/ directory.",
        }
