"""
FastAPI backend for AI Imposter Game Simulation.
Provides REST API, Server-Sent Events (SSE) streaming, SQLite persistence,
Google Gemini Decisions API (System 1) telemetry, and Nano Banana 3 artwork serving.
"""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import json
import logging
import os
from pathlib import Path
import sqlite3
import time
from typing import Dict, List, Literal, Optional
import uuid

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from ..ai.decisions import GeminiDecisionsClient
from ..ai.nano_banana import NanoBananaArtist, SAFE_ART_FILENAME_RE, get_art_dir
from ..ai.openrouter_sdk import (
    AVAILABLE_MODELS,
    OpenRouterSDKClient,
    get_available_models_for_provider,
    is_valid_model_key,
)
from ..game_engine.engine import GameConfig, GameEngine
from ..game_engine.history import GameHistory, init_database
from ..game_engine.roster import ARCHETYPES, ROSTER_PLAYERS, VALID_ARCHETYPES, pick_mystery_word
from .security import (
    UsageGuard,
    attach_visitor_cookie,
    check_honeypot,
    get_client_ip,
    get_existing_visitor_id,
    get_or_create_visitor_id,
    get_turnstile_site_key,
    validate_safe_label,
    verify_turnstile_token,
)

load_dotenv()

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

# Security & resource limits (configurable via environment)
MAX_CONCURRENT_GAMES = int(os.getenv("MAX_CONCURRENT_GAMES", "5"))
MAX_GAMES_PER_IP_PER_HOUR = int(os.getenv("MAX_GAMES_PER_IP_PER_HOUR", "10"))
MAX_GAMES_PER_PERSON_PER_DAY = int(os.getenv("MAX_GAMES_PER_PERSON_PER_DAY", "10"))
MAX_GAMES_PER_DAY = int(os.getenv("MAX_GAMES_PER_DAY", "60"))
MAX_IMAGES_PER_DAY = int(os.getenv("MAX_IMAGES_PER_DAY", "150"))
MAX_POSTERS_PER_IP_PER_HOUR = int(os.getenv("MAX_POSTERS_PER_IP_PER_HOUR", "10"))
MAX_LIFETIME_USD = float(os.getenv("MAX_LIFETIME_USD", "0"))
ESTIMATED_GAME_USD = float(os.getenv("ESTIMATED_GAME_USD", "0.02"))
ESTIMATED_IMAGE_USD = float(os.getenv("ESTIMATED_IMAGE_USD", "0.01"))
SESSION_TTL_SECONDS = int(os.getenv("SESSION_TTL_SECONDS", "900"))


@dataclass
class ManagedGameSession:
    """In-memory lifecycle wrapper for an active game session."""
    game_id: str
    engine: GameEngine
    history: GameHistory
    visitor_id: Optional[str] = None
    status: Literal["created", "running", "completed", "error"] = "created"
    created_at: float = field(default_factory=time.monotonic)


game_sessions: Dict[str, ManagedGameSession] = {}
active_running_games: int = 0
_poster_locks: Dict[str, asyncio.Lock] = {}


def _get_poster_lock(game_id: str) -> asyncio.Lock:
    lock = _poster_locks.get(game_id)
    if lock is None:
        lock = asyncio.Lock()
        _poster_locks[game_id] = lock
    return lock


def _get_usage_guard(request: Request) -> UsageGuard:
    guard: Optional[UsageGuard] = getattr(request.app.state, "usage_guard", None)
    if guard is None:
        guard = UsageGuard()
        request.app.state.usage_guard = guard
    return guard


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


def _build_llm_client() -> Optional[OpenRouterSDKClient]:
    """Initialize OpenRouter or Vibe Proxy LLM client from environment."""
    provider_env = os.getenv("LLM_PROVIDER", "").lower().strip()
    if provider_env == "vibeproxy" or (
        provider_env != "openrouter"
        and not os.getenv("OPENROUTER_API_KEY")
        and os.getenv("VIBE_PROXY_URL")
    ):
        return OpenRouterSDKClient(provider="vibeproxy", base_url=os.getenv("VIBE_PROXY_URL"))
    api_key = os.getenv("OPENROUTER_API_KEY")
    if api_key:
        return OpenRouterSDKClient(provider="openrouter", api_key=api_key)
    return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize SQLite schema and shared AI clients on startup; close on shutdown."""
    init_database()
    get_art_dir()

    app.state.openrouter_client = _build_llm_client()
    app.state.decisions_client = GeminiDecisionsClient()
    app.state.artist = NanoBananaArtist()
    app.state.usage_guard = UsageGuard()

    yield

    if app.state.openrouter_client is not None:
        await app.state.openrouter_client.aclose()
    if app.state.decisions_client is not None:
        await app.state.decisions_client.aclose()
    if app.state.artist is not None:
        await app.state.artist.aclose()


_disable_api_docs = os.getenv("DISABLE_API_DOCS", "").lower() in ("1", "true", "yes") or (
    os.getenv("TRUST_PROXY_HEADERS", "false").lower() in ("1", "true", "yes")
    and os.getenv("DISABLE_API_DOCS", "").lower() != "false"
)

app = FastAPI(
    title="Imposter Mystery - AI Game API",
    description="Observable AI imposter game with System 2 players, System 1 Gemini Decisions radar, and Nano Banana 3 visuals",
    version="3.1.0",
    lifespan=lifespan,
    docs_url=None if _disable_api_docs else "/docs",
    redoc_url=None if _disable_api_docs else "/redoc",
    openapi_url=None if _disable_api_docs else "/openapi.json",
)

# CORS: never combine wildcard origins with allow_credentials=True
_cors_env = os.getenv(
    "CORS_ORIGINS",
    "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://localhost:8080",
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

class SeatOverride(BaseModel):
    """Optional per-seat customization from the Customize Table panel."""
    name: Optional[str] = Field(default=None, max_length=24)
    model: Optional[str] = None
    archetype: Optional[str] = None


class CreateGameRequest(BaseModel):
    """Strictly validated request to create a new game."""
    word: str = Field(default="", max_length=40)
    category: str = Field(default="", max_length=40)
    mystery_word: bool = False
    num_players: int = Field(default=6, ge=4, le=12)
    num_imposters: int = Field(default=2, ge=1, le=4)
    num_rounds: int = Field(default=2, ge=1, le=5)
    num_voting_rounds: Optional[int] = Field(default=None, ge=1, le=4)
    model_strategy: Literal["mixed", "single", "role-based"] = "mixed"
    default_model: str = "gemini-3"
    model_distribution: Optional[Dict[str, int]] = None
    enable_system1: bool = True
    enable_cross_exam: bool = True
    enable_discussion: bool = True
    enable_visuals: bool = True
    seat_overrides: Optional[List[SeatOverride]] = None
    turnstile_token: Optional[str] = Field(default=None, max_length=2048)
    website_url: Optional[str] = Field(default=None, max_length=200)  # Invisible honeypot

    @model_validator(mode="after")
    def validate_game_rules(self) -> "CreateGameRequest":
        if self.mystery_word:
            picked_word, picked_category = pick_mystery_word()
            self.word = picked_word
            self.category = picked_category
        else:
            self.word = validate_safe_label(self.word, "word", max_len=40)
            self.category = validate_safe_label(self.category, "category", max_len=40)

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

        if self.seat_overrides is not None:
            if len(self.seat_overrides) > self.num_players:
                raise ValueError("seat_overrides cannot exceed num_players")
            for idx, seat in enumerate(self.seat_overrides):
                if seat.name is not None and seat.name.strip():
                    seat.name = validate_safe_label(seat.name, f"seat {idx + 1} name", max_len=24)
                if seat.model and not is_valid_model_key(seat.model):
                    raise ValueError(f"Invalid seat {idx + 1} model '{seat.model}'")
                if seat.archetype and seat.archetype not in VALID_ARCHETYPES:
                    raise ValueError(
                        f"Invalid seat {idx + 1} archetype '{seat.archetype}'. "
                        f"Allowed: {', '.join(sorted(VALID_ARCHETYPES))}"
                    )

        return self


class GameSession(BaseModel):
    """Response with game session info."""
    game_id: str
    status: str
    stream_url: str
    system1_enabled: bool
    visuals_enabled: bool
    mystery_word: bool = False
    category: str = ""


# ============================================
# ENDPOINTS
# ============================================

@app.get("/health")
async def health_check():
    """Health check endpoint."""
    return {"status": "healthy"}


@app.get("/api/status")
async def api_status(request: Request, response: Response):
    """API status, LLM provider, System 1, and Nano Banana 3 availability."""
    visitor_id, is_new_visitor = get_or_create_visitor_id(request)
    if is_new_visitor:
        attach_visitor_cookie(response, visitor_id, request)

    llm_client: Optional[OpenRouterSDKClient] = getattr(request.app.state, "openrouter_client", None)
    decisions_client: Optional[GeminiDecisionsClient] = getattr(
        request.app.state, "decisions_client", None
    )
    artist: Optional[NanoBananaArtist] = getattr(request.app.state, "artist", None)
    usage_guard = _get_usage_guard(request)
    try:
        remaining_daily = await asyncio.to_thread(
            usage_guard.get_remaining_daily_games,
            MAX_GAMES_PER_DAY,
            max_lifetime_usd=MAX_LIFETIME_USD,
            estimated_game_usd=ESTIMATED_GAME_USD,
        )
        lifetime_remaining = await asyncio.to_thread(
            usage_guard.get_lifetime_remaining_usd, MAX_LIFETIME_USD
        )
    except sqlite3.Error as exc:
        logger.warning("Failed to read remaining game budget: %s", exc)
        remaining_daily = MAX_GAMES_PER_DAY
        lifetime_remaining = None
    return {
        "app": "Imposter Mystery AI Game",
        "version": "3.1.0",
        "status": "running",
        "llm_provider": getattr(llm_client, "provider", None),
        "system1_enabled": bool(decisions_client and decisions_client.enabled),
        "system1_model": decisions_client.model if decisions_client and decisions_client.enabled else None,
        "visuals_enabled": bool(artist and artist.enabled),
        "visuals_model": artist.active_model if artist and artist.enabled else None,
        "visuals_backend": artist.active_backend if artist and artist.enabled else None,
        "available_models": get_available_models_for_provider(getattr(llm_client, "provider", None)),
        "roster": ROSTER_PLAYERS,
        "archetypes": {
            key: {"id": val["id"], "label": val["label"], "short_desc": val["short_desc"]}
            for key, val in ARCHETYPES.items()
        },
        "turnstile_site_key": get_turnstile_site_key(),
        "daily_games_remaining": remaining_daily,
        "per_person_daily_limit": MAX_GAMES_PER_PERSON_PER_DAY,
        "lifetime_budget_remaining_usd": lifetime_remaining,
    }


@app.post("/api/game/create", response_model=GameSession)
async def create_game(payload: CreateGameRequest, request: Request, response: Response):
    """Create a new game instance and return its SSE stream URL."""
    _evict_expired_sessions()
    client_ip = get_client_ip(request)
    visitor_id, is_new_visitor = get_or_create_visitor_id(request)
    if is_new_visitor:
        attach_visitor_cookie(response, visitor_id, request)

    check_honeypot(payload.website_url, client_ip)
    await verify_turnstile_token(payload.turnstile_token, client_ip)

    openrouter_client: Optional[OpenRouterSDKClient] = getattr(
        request.app.state, "openrouter_client", None
    )
    if openrouter_client is None:
        openrouter_client = _build_llm_client()
        if openrouter_client is None:
            logger.error("No LLM backend configured (set OPENROUTER_API_KEY or VIBE_PROXY_URL)")
            raise HTTPException(
                status_code=503,
                detail="AI service is not configured. Set OPENROUTER_API_KEY or VIBE_PROXY_URL.",
            )
        request.app.state.openrouter_client = openrouter_client

    usage_guard = _get_usage_guard(request)
    try:
        await asyncio.to_thread(
            usage_guard.check_and_record_game,
            client_ip,
            visitor_id=visitor_id,
            max_per_ip_per_hour=MAX_GAMES_PER_IP_PER_HOUR,
            max_per_person_per_day=MAX_GAMES_PER_PERSON_PER_DAY,
            max_global_per_day=MAX_GAMES_PER_DAY,
            max_lifetime_usd=MAX_LIFETIME_USD,
            estimated_game_usd=ESTIMATED_GAME_USD,
        )
    except sqlite3.Error as exc:
        logger.error("Usage database error during game creation: %s", exc)
        raise HTTPException(
            status_code=503,
            detail="Usage tracking database is temporarily unavailable. Please try again later.",
        )

    decisions_client: Optional[GeminiDecisionsClient] = getattr(
        request.app.state, "decisions_client", None
    )
    artist: Optional[NanoBananaArtist] = getattr(request.app.state, "artist", None)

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
            enable_cross_exam=payload.enable_cross_exam,
            enable_discussion=payload.enable_discussion,
            enable_visuals=payload.enable_visuals,
            seat_overrides=(
                [s.model_dump(exclude_none=True) for s in payload.seat_overrides]
                if payload.seat_overrides
                else None
            ),
        )

        history = GameHistory(game_id, visitor_id=visitor_id)
        engine = GameEngine(
            config=config,
            openrouter_client=openrouter_client,
            decisions_client=decisions_client,
            artist=artist,
            history=history,
            game_id=game_id,
            image_budget_check=lambda: usage_guard.try_consume_image(
                client_ip,
                visitor_id=visitor_id,
                max_per_ip_per_hour=max(MAX_POSTERS_PER_IP_PER_HOUR, 12),
                max_global_per_day=MAX_IMAGES_PER_DAY,
                max_lifetime_usd=MAX_LIFETIME_USD,
                estimated_image_usd=ESTIMATED_IMAGE_USD,
                raise_on_limit=False,
            ),
        )

        game_sessions[game_id] = ManagedGameSession(
            game_id=game_id,
            engine=engine,
            history=history,
            visitor_id=visitor_id,
        )

        return GameSession(
            game_id=game_id,
            status="created",
            stream_url=f"/api/game/{game_id}/stream",
            system1_enabled=engine.system1_active,
            visuals_enabled=engine.visuals_active,
            mystery_word=payload.mystery_word,
            category=config.category,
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
async def stream_game(game_id: str, request: Request):
    """Server-Sent Events stream of game progression driven by GameEngine.run_game()."""
    global active_running_games
    _evict_expired_sessions()

    session = game_sessions.get(game_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Game not found")

    caller_visitor = get_existing_visitor_id(request)
    if session.visitor_id and caller_visitor != session.visitor_id:
        raise HTTPException(status_code=404, detail="Game not found")

    if session.status != "created":
        raise HTTPException(
            status_code=409,
            detail=f"Game stream already {session.status}. Start a new game to play again.",
        )

    if active_running_games >= MAX_CONCURRENT_GAMES:
        raise HTTPException(
            status_code=503,
            detail="Server is currently running the maximum number of concurrent games. Please try again shortly.",
        )

    # Reserve both the session and concurrency slot synchronously before any await
    session.status = "running"
    active_running_games += 1
    event_queue: asyncio.Queue = asyncio.Queue()

    async def emit_event(event: dict) -> None:
        await event_queue.put(event)

    async def run_game_task() -> None:
        global active_running_games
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
            active_running_games = max(0, active_running_games - 1)
            await event_queue.put(None)
            game_sessions.pop(game_id, None)

    game_task = asyncio.create_task(run_game_task())

    async def event_generator():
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
async def get_game_history(game_id: str, request: Request):
    """Retrieve complete persisted game history scoped strictly to the owning browser session."""
    visitor_id = get_existing_visitor_id(request)
    if not visitor_id:
        raise HTTPException(status_code=404, detail="Game not found")

    try:
        history = await asyncio.to_thread(GameHistory.load_game, game_id, None, visitor_id)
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
async def list_games(request: Request, response: Response, limit: int = Query(default=10, ge=1, le=100)):
    """List recent completed games belonging only to the caller's browser session."""
    visitor_id, is_new_visitor = get_or_create_visitor_id(request)
    if is_new_visitor:
        attach_visitor_cookie(response, visitor_id, request)
        return {"games": []}

    try:
        games = await asyncio.to_thread(GameHistory.list_games, limit, None, False, visitor_id)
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


@app.post("/api/game/{game_id}/poster")
async def generate_game_poster(game_id: str, request: Request):
    """Generate a Nano Banana 3 Case File Poster (session-scoped, serialized, idempotent, rate-limited)."""
    visitor_id = get_existing_visitor_id(request)
    if not visitor_id:
        raise HTTPException(status_code=404, detail="Game not found")

    lock = _get_poster_lock(game_id)
    async with lock:
        record = await asyncio.to_thread(GameHistory.load_game, game_id, None, visitor_id)
        if not record:
            raise HTTPException(status_code=404, detail="Game not found")

        # Idempotency: return existing poster even if image backend is currently disabled
        art_dir = get_art_dir().resolve()
        for action in reversed(record["actions"]):
            if action.get("action_type") == "visual_artifact" and isinstance(action.get("data"), dict):
                data = action["data"]
                filename = str(data.get("filename", ""))
                if data.get("kind") == "case_poster" and SAFE_ART_FILENAME_RE.match(filename):
                    existing_file = (art_dir / filename).resolve()
                    if existing_file.is_relative_to(art_dir) and existing_file.is_file():
                        return data

        game = record["game"]
        result = game.get("result")
        if not isinstance(result, dict):
            raise HTTPException(
                status_code=409,
                detail="Case file poster can only be generated after the game finishes.",
            )

        artist: Optional[NanoBananaArtist] = getattr(request.app.state, "artist", None)
        if artist is None or not artist.enabled:
            raise HTTPException(
                status_code=503,
                detail="Nano Banana 3 image generation is not configured (set GEMINI_API_KEY or VIBE_PROXY_URL).",
            )

        client_ip = get_client_ip(request)
        visitor_id, _ = get_or_create_visitor_id(request)
        usage_guard = _get_usage_guard(request)
        try:
            await asyncio.to_thread(
                usage_guard.try_consume_image,
                client_ip,
                visitor_id=visitor_id,
                max_per_ip_per_hour=MAX_POSTERS_PER_IP_PER_HOUR,
                max_global_per_day=MAX_IMAGES_PER_DAY,
                max_lifetime_usd=MAX_LIFETIME_USD,
                estimated_image_usd=ESTIMATED_IMAGE_USD,
                raise_on_limit=True,
            )
        except sqlite3.Error as exc:
            logger.error("Usage database error during poster generation: %s", exc)
            raise HTTPException(
                status_code=503,
                detail="Usage tracking database is temporarily unavailable.",
            )

        clues = [
            a["data"]["clue"]
            for a in record["actions"]
            if a.get("action_type") == "clue" and isinstance(a.get("data"), dict) and "clue" in a["data"]
        ]
        artwork = await artist.generate_case_file_poster(
            game_id=game_id,
            word=game["word"],
            category=game["category"],
            actual_imposters=result.get("actual_imposters", []),
            eliminated_players=result.get("eliminated_players", []),
            clues=clues,
            winner=result.get("winner"),
        )
        if artwork is None:
            raise HTTPException(status_code=502, detail="Failed to generate case file poster.")

        payload = artwork.to_event_dict()
        history = GameHistory(game_id)
        await asyncio.to_thread(history.save_visual_artifact, payload)
        return payload


@app.get("/api/art/{filename}")
async def serve_art_file(filename: str):
    """Serve generated Nano Banana artwork with strict filename and path-containment checks."""
    if not SAFE_ART_FILENAME_RE.match(filename):
        raise HTTPException(status_code=400, detail="Invalid artwork filename")

    art_dir = get_art_dir().resolve()
    target = (art_dir / filename).resolve()
    if not target.is_relative_to(art_dir) or not target.is_file():
        raise HTTPException(status_code=404, detail="Artwork not found")

    return FileResponse(target)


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
            raise HTTPException(status_code=503, detail="Application frontend is not available.")
        return FileResponse(index_file, media_type="text/html")

    @app.get("/simulator")
    async def serve_simulator():
        """Serve statistical probability simulator."""
        simulator_file = frontend_dist / "simulator.html"
        if not simulator_file.is_file():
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
    frontend_public = (Path(__file__).parent.parent.parent / "frontend" / "public").resolve()

    @app.get("/")
    async def root():
        """Development mode placeholder when frontend dist is not built."""
        return {
            "app": "Imposter Mystery AI Game",
            "version": "3.1.0",
            "status": "running",
            "mode": "development",
            "note": "Frontend not built. Run 'npm run build' in frontend/ directory.",
        }

    @app.get("/simulator")
    async def serve_simulator_dev():
        """Serve standalone probability simulator directly from frontend/public in dev/CI."""
        simulator_file = frontend_public / "simulator.html"
        if not simulator_file.is_file():
            raise HTTPException(status_code=404, detail="Simulator not found")
        return FileResponse(simulator_file, media_type="text/html")
