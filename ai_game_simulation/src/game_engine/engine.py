"""
GameEngine - Orchestrates the imposter game with:
- System 2 AI players (OpenRouter or local Vibe Proxy)
- System 1 referee & live suspicion radar (Google Gemini Decisions API, gemini-decision-1)
- Nano Banana 3 visual artist ("Imposter's Mind's Eye" round boards + Case File Poster)
- Post-game popcorn discussion table talk
"""

import asyncio
from collections import defaultdict
from dataclasses import dataclass
from enum import Enum, auto
import logging
import random
from typing import Any, Awaitable, Callable, Dict, List, Optional
import uuid

from langsmith import traceable

from ..ai.decisions import GeminiDecisionsClient, System1ClueEvaluation
from ..ai.nano_banana import GeneratedArtwork, NanoBananaArtist
from ..ai.openrouter_sdk import (
    AVAILABLE_MODELS,
    OpenRouterSDKClient,
    get_model_id,
    is_valid_model_key,
)
from ..ai.schemas import ClueResponse, PlayerRole, PostGameReaction, SingleVoteResponse
from .history import GameHistory
from .player import AIPlayer, GameContext
from .validation import check_win_condition, resolve_vote_tie, validate_clue

logger = logging.getLogger(__name__)

# Default model distribution across diverse providers
DEFAULT_MODEL_DISTRIBUTION = {
    "gemini-3": 2,      # Fastest - Google
    "gemini-2.5": 2,    # Fast + creative - Google
    "gpt4o-mini": 2,    # Reliable - OpenAI
    "haiku": 1,         # Strategic reasoning - Anthropic
    "qwen-coder": 1,    # Open source - Qwen
}

try:
    from ..utils.cli_display import (
        pause,
        print_clue,
        print_player_circle,
        print_round_header,
        print_voting_header,
    )
    CLI_DISPLAY_AVAILABLE = True
except ImportError:
    CLI_DISPLAY_AVAILABLE = False


class GamePhase(Enum):
    """Game state machine phases."""
    SETUP = auto()
    CLUE_ROUND = auto()
    VOTING = auto()
    POST_DISCUSSION = auto()
    REVEAL = auto()
    COMPLETE = auto()


@dataclass
class GameConfig:
    """Validated configuration for a game instance."""
    word: str
    category: str
    num_players: int = 8
    num_imposters: int = 2
    num_rounds: int = 3
    num_voting_rounds: Optional[int] = None

    model_strategy: str = "mixed"
    default_model: str = "gemini-3"
    model_distribution: Optional[Dict[str, int]] = None

    temperature: float = 0.7
    enable_system1: bool = True
    enable_discussion: bool = True
    enable_visuals: bool = True

    def __post_init__(self) -> None:
        self.word = self.word.strip()
        self.category = self.category.strip()
        if not self.word:
            raise ValueError("word must not be empty")
        if not self.category:
            raise ValueError("category must not be empty")
        if self.num_players < 4 or self.num_players > 18:
            raise ValueError("num_players must be between 4 and 18")
        if self.num_imposters < 1 or self.num_imposters >= self.num_players:
            raise ValueError("num_imposters must be at least 1 and less than num_players")
        if self.num_rounds < 1 or self.num_rounds > 10:
            raise ValueError("num_rounds must be between 1 and 10")

        if self.num_voting_rounds is None:
            self.num_voting_rounds = min(2, self.num_imposters)
        if self.num_voting_rounds < 1:
            self.num_voting_rounds = 1
        if self.num_voting_rounds > self.num_imposters:
            self.num_voting_rounds = self.num_imposters

        if not is_valid_model_key(self.default_model):
            raise ValueError(f"Unknown default_model '{self.default_model}'")

        if self.model_distribution is None:
            self.model_distribution = dict(DEFAULT_MODEL_DISTRIBUTION)
        else:
            for key, count in self.model_distribution.items():
                if not is_valid_model_key(key):
                    raise ValueError(
                        f"Unknown model '{key}'. Allowed: {', '.join(sorted(AVAILABLE_MODELS))}"
                    )
                if count < 0 or count > self.num_players:
                    raise ValueError(f"Invalid model count {count} for '{key}'")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "word": self.word,
            "category": self.category,
            "num_players": self.num_players,
            "num_imposters": self.num_imposters,
            "num_rounds": self.num_rounds,
            "num_voting_rounds": self.num_voting_rounds,
            "model_strategy": self.model_strategy,
            "default_model": self.default_model,
            "model_distribution": self.model_distribution,
            "enable_system1": self.enable_system1,
            "enable_discussion": self.enable_discussion,
            "enable_visuals": self.enable_visuals,
        }


@dataclass
class ClueRecord:
    """Record of a single clue."""
    round: int
    player_id: str
    player_model: str
    role: PlayerRole
    clue: str
    thinking: str
    confidence: int
    word_hypothesis: Optional[str] = None
    latency_ms: int = 0


@dataclass
class SingleVoteRecord:
    """Record of a single vote in sequential voting."""
    voting_round: int
    player_id: str
    player_model: str
    voted_for: str
    reasoning: str
    thinking: str
    confidence: int
    latency_ms: int = 0


@dataclass
class DiscussionRecord:
    """Record of a post-game table talk reaction."""
    player_id: str
    player_model: str
    role: PlayerRole
    was_eliminated: bool
    message: str
    tone: str
    reply_to: Optional[str] = None


@dataclass
class GameResult:
    """Final game results including System 1 showdown, discussion, and visual artifacts."""
    word: str
    category: str
    actual_imposters: List[str]
    eliminated_players: List[str]
    detection_accuracy: float
    total_rounds: int
    all_clues: List[ClueRecord]
    sequential_votes: List[SingleVoteRecord]
    winner: Optional[str] = None
    early_end_reason: Optional[str] = None
    system1_summary: Optional[Dict[str, Any]] = None
    visual_artifacts: Optional[List[Dict[str, Any]]] = None

    def to_event_dict(self) -> Dict[str, Any]:
        return {
            "word": self.word,
            "category": self.category,
            "actual_imposters": self.actual_imposters,
            "eliminated_players": self.eliminated_players,
            "detection_accuracy": self.detection_accuracy,
            "total_rounds": self.total_rounds,
            "winner": self.winner,
            "early_end_reason": self.early_end_reason,
            "system1_summary": self.system1_summary,
            "visual_artifacts": self.visual_artifacts or [],
        }


EventCallback = Callable[[Dict[str, Any]], Awaitable[None]]


class GameEngine:
    """
    Main game engine orchestrating System 2 players, System 1 Decisions referee,
    Nano Banana 3 visual storytelling, and post-game table talk.
    """

    def __init__(
        self,
        config: GameConfig,
        openrouter_client: OpenRouterSDKClient,
        visual_mode: bool = False,
        decisions_client: Optional[GeminiDecisionsClient] = None,
        artist: Optional[NanoBananaArtist] = None,
        history: Optional[GameHistory] = None,
        game_id: Optional[str] = None,
    ):
        self.game_id = game_id or (history.game_id if history else str(uuid.uuid4()))
        self.config = config
        self.openrouter = openrouter_client
        self.decisions = decisions_client
        self.artist = artist
        self.history = history
        self.phase = GamePhase.SETUP
        self.visual_mode = visual_mode

        self.players: List[AIPlayer] = []
        self.current_round = 0

        self.all_clues: List[ClueRecord] = []
        self.sequential_votes: List[SingleVoteRecord] = []
        self.eliminated_players: List[str] = []
        self.discussion_records: List[DiscussionRecord] = []
        self.system1_evaluations: List[System1ClueEvaluation] = []
        self.visual_artifacts: List[GeneratedArtwork] = []
        self.system2_latencies_ms: List[int] = []
        self._art_tasks: List[asyncio.Task] = []

        self.event_callback: Optional[EventCallback] = None
        self.game_ended_early = False
        self.early_end_reason: Optional[str] = None
        self._initialized = False

    @property
    def system1_active(self) -> bool:
        return bool(
            self.config.enable_system1
            and self.decisions is not None
            and self.decisions.enabled
        )

    @property
    def visuals_active(self) -> bool:
        return bool(
            self.config.enable_visuals
            and self.artist is not None
            and self.artist.enabled
        )

    def set_event_callback(self, callback: EventCallback) -> None:
        self.event_callback = callback

    async def _emit(self, event: Dict[str, Any]) -> None:
        if self.event_callback is not None:
            await self.event_callback(event)

    @traceable(name="game_initialize")
    async def initialize_game(self) -> None:
        """Setup phase: create AI players and randomly assign roles (idempotent)."""
        if self._initialized:
            logger.warning("initialize_game() called on already-initialized engine; ignoring")
            return

        self.phase = GamePhase.SETUP
        self.players = []

        player_ids = [f"Player_{i + 1}" for i in range(self.config.num_players)]
        imposter_ids = random.sample(player_ids, self.config.num_imposters)
        model_assignments = self._assign_models(player_ids, imposter_ids)

        for player_id in player_ids:
            is_imposter = player_id in imposter_ids
            role = PlayerRole.IMPOSTER if is_imposter else PlayerRole.NON_IMPOSTER
            word = None if is_imposter else self.config.word
            model = model_assignments[player_id]

            self.players.append(
                AIPlayer(
                    player_id=player_id,
                    role=role,
                    secret_word=word,
                    category=self.config.category,
                    total_players=self.config.num_players,
                    num_imposters=self.config.num_imposters,
                    model_name=model,
                )
            )

        self._initialized = True
        logger.info("Game initialized with %d players; imposters=%s", len(self.players), imposter_ids)

        players_payload = [{"id": p.player_id, "model": p.model_name} for p in self.players]
        if self.history is not None:
            try:
                self.history.save_game_start(self.config.to_dict(), players_payload)
            except Exception as exc:
                logger.error("Failed to persist game_start: %s", exc)

        await self._emit(
            {
                "type": "game_start",
                "game_id": self.game_id,
                "players": players_payload,
                "system1_enabled": self.system1_active,
                "system1_model": self.decisions.model if self.system1_active and self.decisions else None,
                "visuals_enabled": self.visuals_active,
                "visuals_model": self.artist.active_model if self.visuals_active and self.artist else None,
            }
        )

    def _assign_models(
        self,
        player_ids: List[str],
        imposter_ids: List[str],
    ) -> Dict[str, str]:
        """Assign models to players based on strategy."""
        if self.config.model_strategy == "single":
            return {pid: self.config.default_model for pid in player_ids}

        if self.config.model_strategy == "mixed":
            distribution = self.config.model_distribution or DEFAULT_MODEL_DISTRIBUTION
            model_pool: List[str] = []
            for model_key, count in distribution.items():
                model_pool.extend([model_key] * count)

            if not model_pool:
                model_pool = [self.config.default_model] * len(player_ids)

            while len(model_pool) < len(player_ids):
                model_pool.append(self.config.default_model)

            # Shuffle BEFORE slicing so smaller games still span all configured providers
            random.shuffle(model_pool)
            selected_pool = model_pool[: len(player_ids)]
            return dict(zip(player_ids, selected_pool))

        if self.config.model_strategy == "role-based":
            return {
                pid: ("haiku" if pid in imposter_ids else "gpt4o-mini")
                for pid in player_ids
            }

        return {pid: self.config.default_model for pid in player_ids}

    def _schedule_minds_eye(self, round_num: int) -> None:
        """Spawn non-blocking Nano Banana 3 generation for the round's clue board."""
        if not self.visuals_active or self.artist is None:
            return

        clues_so_far = [c.clue for c in self.all_clues]
        if not clues_so_far:
            return

        async def _run() -> None:
            assert self.artist is not None
            artwork = await self.artist.generate_minds_eye(
                game_id=self.game_id,
                round_num=round_num,
                category=self.config.category,
                clues=clues_so_far,
            )
            if artwork is not None:
                self.visual_artifacts.append(artwork)
                payload = artwork.to_event_dict()
                if self.history is not None:
                    try:
                        self.history.save_visual_artifact(payload)
                    except Exception as exc:
                        logger.error("Failed to persist visual_artifact: %s", exc)
                await self._emit(payload)

        self._art_tasks.append(asyncio.create_task(_run()))

    @traceable(name="game_run")
    async def run_game(self) -> GameResult:
        """Single unified game loop used by both FastAPI SSE streaming and CLI."""
        await self.initialize_game()

        for round_num in range(1, self.config.num_rounds + 1):
            self.current_round = round_num
            self.phase = GamePhase.CLUE_ROUND

            await self._emit(
                {
                    "type": "round_start",
                    "round": round_num,
                    "total_rounds": self.config.num_rounds,
                }
            )

            await self._execute_clue_round()
            await self._emit({"type": "round_end", "round": round_num})

            if self.game_ended_early:
                break

            # Launch Nano Banana 3 "Imposter's Mind's Eye" in background while next phase runs
            self._schedule_minds_eye(round_num)

            if self._check_win_condition().game_over:
                break

        if not self.game_ended_early and not self._check_win_condition().game_over:
            self.phase = GamePhase.VOTING
            await self._emit({"type": "voting_start"})
            await self._execute_voting()

        # Post-game popcorn discussion table talk
        if self.config.enable_discussion and not self.game_ended_early:
            self.phase = GamePhase.POST_DISCUSSION
            await self._execute_post_game_discussion()

        # Kick off Case File Poster and wait briefly for in-flight Nano Banana tasks
        if self.visuals_active and self.artist is not None:
            actual_imposters = [p.player_id for p in self.players if p.role == PlayerRole.IMPOSTER]
            win_check = self._check_win_condition()

            async def _run_poster() -> None:
                assert self.artist is not None
                poster = await self.artist.generate_case_file_poster(
                    game_id=self.game_id,
                    word=self.config.word,
                    category=self.config.category,
                    actual_imposters=actual_imposters,
                    eliminated_players=self.eliminated_players,
                    clues=[c.clue for c in self.all_clues],
                    winner=win_check.winner,
                )
                if poster is not None:
                    self.visual_artifacts.append(poster)
                    payload = poster.to_event_dict()
                    if self.history is not None:
                        try:
                            self.history.save_visual_artifact(payload)
                        except Exception as exc:
                            logger.error("Failed to persist poster artifact: %s", exc)
                    await self._emit(payload)

            self._art_tasks.append(asyncio.create_task(_run_poster()))

        if self._art_tasks:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*self._art_tasks, return_exceptions=True),
                    timeout=35.0,
                )
            except asyncio.TimeoutError:
                logger.warning("Timed out waiting for background artwork tasks")
                for task in self._art_tasks:
                    if not task.done():
                        task.cancel()

        self.phase = GamePhase.REVEAL
        result = self._calculate_results()
        self.phase = GamePhase.COMPLETE

        result_payload = result.to_event_dict()
        if self.history is not None:
            try:
                self.history.save_game_result(result_payload)
            except Exception as exc:
                logger.error("Failed to persist game_result: %s", exc)

        await self._emit({"type": "game_complete", "result": result_payload})
        return result

    @traceable(name="clue_round")
    async def _execute_clue_round(self) -> None:
        """Execute one round where players give clues sequentially."""
        if self.visual_mode and CLI_DISPLAY_AVAILABLE:
            print_round_header(self.current_round, self.config.num_rounds)
            print_player_circle(self.players, current_speaker=None)

        active_players = [p for p in self.players if p.player_id not in self.eliminated_players]

        for idx, player in enumerate(active_players):
            context = GameContext(
                current_round=self.current_round,
                clues_so_far=self._get_clue_dicts(),
            )

            await self._emit(
                {
                    "type": "player_thinking",
                    "player_id": player.player_id,
                    "player_model": player.model_name,
                    "action": "clue",
                    "player_index": idx + 1,
                    "total_players": len(active_players),
                }
            )

            if self.visual_mode and CLI_DISPLAY_AVAILABLE:
                pause(0.5, f"{player.player_id} is thinking...")

            messages = player.build_clue_messages(context)
            response, actual_model, latency_ms = await self._call_player_llm(
                player=player,
                messages=messages,
                response_format=ClueResponse,
                temperature=self.config.temperature,
                action="clue",
            )
            self.system2_latencies_ms.append(latency_ms)

            previous_clue_words = [c.clue for c in self.all_clues]
            validation = validate_clue(
                clue=response.clue,
                secret_word=self.config.word,
                player_id=player.player_id,
                role=player.role,
                previous_clues=previous_clue_words,
            )

            if not validation.valid and not validation.game_over:
                logger.warning(
                    "%s invalid clue '%s' (%s); retrying once",
                    player.player_id,
                    response.clue,
                    validation.reason,
                )
                correction_messages = messages + [
                    {"role": "assistant", "content": f'{{"clue": "{response.clue}"}}'},
                    {
                        "role": "user",
                        "content": (
                            f"Invalid clue: {validation.message} "
                            f"Give a different, unique one-word clue that has not been used yet."
                        ),
                    },
                ]
                try:
                    response, actual_model, retry_ms = await self._call_player_llm(
                        player=player,
                        messages=correction_messages,
                        response_format=ClueResponse,
                        temperature=self.config.temperature,
                        action="clue",
                    )
                    self.system2_latencies_ms.append(retry_ms)
                    latency_ms += retry_ms
                    validation = validate_clue(
                        clue=response.clue,
                        secret_word=self.config.word,
                        player_id=player.player_id,
                        role=player.role,
                        previous_clues=previous_clue_words,
                    )
                except Exception as exc:
                    logger.warning("Clue retry failed for %s: %s", player.player_id, exc)

            if not validation.valid:
                await self._emit(
                    {
                        "type": "validation_error",
                        "player_id": player.player_id,
                        "clue": response.clue,
                        "reason": validation.reason,
                        "message": validation.message,
                    }
                )
                if validation.game_over:
                    self.game_ended_early = True
                    self.early_end_reason = validation.message
                    return
                continue

            clue_record = ClueRecord(
                round=self.current_round,
                player_id=player.player_id,
                player_model=actual_model,
                role=player.role,
                clue=response.clue,
                thinking=response.thinking,
                confidence=response.confidence,
                word_hypothesis=response.word_hypothesis,
                latency_ms=latency_ms,
            )
            self.all_clues.append(clue_record)
            player.record_clue(response)

            if self.history is not None:
                try:
                    self.history.save_clue(
                        round_num=self.current_round,
                        player_id=player.player_id,
                        player_model=actual_model,
                        role=player.role.value,
                        clue=response.clue,
                        thinking=response.thinking,
                        confidence=response.confidence,
                        word_hypothesis=response.word_hypothesis,
                    )
                except Exception as exc:
                    logger.error("Failed to persist clue: %s", exc)

            await self._emit(
                {
                    "type": "clue",
                    "round": self.current_round,
                    "player_id": player.player_id,
                    "player_model": actual_model,
                    "role": player.role.value,
                    "clue": response.clue,
                    "thinking": response.thinking,
                    "confidence": response.confidence,
                    "word_hypothesis": response.word_hypothesis,
                    "latency_ms": latency_ms,
                }
            )

            # System 1 Gemini Decisions API referee + live suspicion radar (~200ms, 0 output tokens)
            if self.system1_active and self.decisions is not None:
                evaluation = await self.decisions.evaluate_clue_and_board(
                    secret_word=self.config.word,
                    category=self.config.category,
                    num_imposters=self.config.num_imposters,
                    round_num=self.current_round,
                    player_id=player.player_id,
                    clue=response.clue,
                    all_clues=self._get_clue_dicts(),
                    active_players=[p.player_id for p in active_players],
                )
                if evaluation is not None:
                    self.system1_evaluations.append(evaluation)
                    event_payload = evaluation.to_event_dict()
                    if self.history is not None:
                        try:
                            self.history.save_system1_analysis(event_payload)
                        except Exception as exc:
                            logger.error("Failed to persist system1_analysis: %s", exc)
                    await self._emit(event_payload)

            if self.visual_mode and CLI_DISPLAY_AVAILABLE:
                print_player_circle(self.players, current_speaker=player.player_id)
                print_clue(
                    player_id=player.player_id,
                    role=player.role,
                    model=actual_model,
                    clue=response.clue,
                    thinking=response.thinking,
                    word_hypothesis=response.word_hypothesis,
                    pause_time=4.0,
                )

    @traceable(name="voting_phase")
    async def _execute_voting(self) -> None:
        """Sequential voting: one elimination per voting round."""
        if self.visual_mode and CLI_DISPLAY_AVAILABLE:
            print_voting_header()

        total_voting_rounds = self.config.num_voting_rounds or 1

        for voting_round in range(1, total_voting_rounds + 1):
            await self._emit(
                {
                    "type": "voting_round_start",
                    "voting_round": voting_round,
                    "total_voting_rounds": total_voting_rounds,
                    "eliminated_so_far": self.eliminated_players.copy(),
                }
            )

            active_players = [
                p for p in self.players if p.player_id not in self.eliminated_players
            ]
            active_player_ids = [p.player_id for p in active_players]
            if len(active_players) < 2:
                break

            votes_this_round: List[Dict[str, Any]] = []
            vote_counts: Dict[str, int] = defaultdict(int)

            for idx, player in enumerate(active_players):
                await self._emit(
                    {
                        "type": "player_thinking",
                        "player_id": player.player_id,
                        "player_model": player.model_name,
                        "action": "vote",
                        "player_index": idx + 1,
                        "total_players": len(active_players),
                        "voting_round": voting_round,
                    }
                )

                messages = player.build_single_vote_messages(
                    all_clues=self._get_clue_dicts(),
                    voting_round=voting_round,
                    total_voting_rounds=total_voting_rounds,
                    eliminated_players=self.eliminated_players,
                    previous_votes_this_round=votes_this_round,
                    word=self.config.word,
                    active_players=active_player_ids,
                )

                if self.visual_mode and CLI_DISPLAY_AVAILABLE:
                    pause(0.5, f"{player.player_id} is deliberating...")

                response, actual_model, latency_ms = await self._call_player_llm(
                    player=player,
                    messages=messages,
                    response_format=SingleVoteResponse,
                    temperature=0.5,
                    action="vote",
                )
                self.system2_latencies_ms.append(latency_ms)

                vote_target = response.vote.strip()
                valid_targets = [pid for pid in active_player_ids if pid != player.player_id]

                if vote_target not in valid_targets:
                    correction_messages = messages + [
                        {"role": "assistant", "content": f'{{"vote": "{vote_target}"}}'},
                        {
                            "role": "user",
                            "content": (
                                f"Invalid vote! '{vote_target}' is not an eligible player. "
                                f"You MUST vote for one of: {', '.join(valid_targets)}. Try again."
                            ),
                        },
                    ]
                    try:
                        response, actual_model, retry_ms = await self._call_player_llm(
                            player=player,
                            messages=correction_messages,
                            response_format=SingleVoteResponse,
                            temperature=0.5,
                            action="vote",
                        )
                        self.system2_latencies_ms.append(retry_ms)
                        latency_ms += retry_ms
                        vote_target = response.vote.strip()
                    except Exception as exc:
                        logger.error("%s vote correction failed: %s", player.player_id, exc)

                    if vote_target not in valid_targets:
                        raise RuntimeError(
                            f"{player.player_id} repeatedly voted for invalid target '{vote_target}'"
                        )

                vote_record = SingleVoteRecord(
                    voting_round=voting_round,
                    player_id=player.player_id,
                    player_model=actual_model,
                    voted_for=vote_target,
                    reasoning=response.reasoning,
                    thinking=response.thinking,
                    confidence=response.confidence,
                    latency_ms=latency_ms,
                )
                self.sequential_votes.append(vote_record)

                if self.history is not None:
                    try:
                        self.history.save_vote(
                            voting_round=voting_round,
                            player_id=player.player_id,
                            player_model=actual_model,
                            role=player.role.value,
                            vote=vote_target,
                            thinking=response.thinking,
                            reasoning=response.reasoning,
                            confidence=response.confidence,
                        )
                    except Exception as exc:
                        logger.error("Failed to persist vote: %s", exc)

                votes_this_round.append(
                    {
                        "player_id": player.player_id,
                        "vote": vote_target,
                        "reasoning": response.reasoning,
                    }
                )
                vote_counts[vote_target] += 1

                await self._emit(
                    {
                        "type": "vote",
                        "voting_round": voting_round,
                        "player_id": player.player_id,
                        "player_model": actual_model,
                        "vote": vote_target,
                        "thinking": response.thinking,
                        "reasoning": response.reasoning,
                        "confidence": response.confidence,
                        "votes_so_far": dict(vote_counts),
                        "total_votes_cast": len(votes_this_round),
                        "total_active_players": len(active_players),
                        "latency_ms": latency_ms,
                    }
                )

                if self.visual_mode and CLI_DISPLAY_AVAILABLE:
                    print(f"{player.player_id} votes for {vote_target}: {response.reasoning}")
                    pause(1.0)

            if vote_counts:
                max_votes = max(vote_counts.values())
                tied_players = [p for p, v in vote_counts.items() if v == max_votes]
                eliminated = (
                    resolve_vote_tie(tied_players)
                    if len(tied_players) > 1
                    else tied_players[0]
                )
                self.eliminated_players.append(eliminated)

                eliminated_player = next(
                    (p for p in self.players if p.player_id == eliminated), None
                )
                was_imposter = bool(
                    eliminated_player and eliminated_player.role == PlayerRole.IMPOSTER
                )

                await self._emit(
                    {
                        "type": "elimination",
                        "voting_round": voting_round,
                        "eliminated_player": eliminated,
                        "was_imposter": was_imposter,
                        "vote_counts": dict(vote_counts),
                        "remaining_imposters": self._count_remaining_imposters(),
                    }
                )

                if self.visual_mode and CLI_DISPLAY_AVAILABLE:
                    role_reveal = "🎭 IMPOSTER!" if was_imposter else "✓ Innocent"
                    print(f"\nELIMINATED: {eliminated} - {role_reveal} (Votes: {dict(vote_counts)})")
                    pause(2.0)

                if self._check_win_condition().game_over:
                    break

    @traceable(name="post_game_discussion")
    async def _execute_post_game_discussion(self) -> None:
        """Run a snappy post-game popcorn table-talk round after roles & word are revealed."""
        actual_imposters = [p.player_id for p in self.players if p.role == PlayerRole.IMPOSTER]

        # Prioritize eliminated players, surviving imposters, and 2 civilians (max 5 speakers)
        ordered_speakers: List[AIPlayer] = []
        seen_ids = set()
        for predicate in (
            lambda p: p.player_id in self.eliminated_players,
            lambda p: p.role == PlayerRole.IMPOSTER,
            lambda p: p.role == PlayerRole.NON_IMPOSTER,
        ):
            for p in self.players:
                if p.player_id not in seen_ids and predicate(p):
                    ordered_speakers.append(p)
                    seen_ids.add(p.player_id)
                if len(ordered_speakers) >= 5:
                    break
            if len(ordered_speakers) >= 5:
                break

        await self._emit({"type": "discussion_start", "total_speakers": len(ordered_speakers)})
        talk_so_far: List[Dict[str, Any]] = []

        for idx, player in enumerate(ordered_speakers):
            await self._emit(
                {
                    "type": "player_thinking",
                    "player_id": player.player_id,
                    "player_model": player.model_name,
                    "action": "discussion",
                    "player_index": idx + 1,
                    "total_players": len(ordered_speakers),
                }
            )

            messages = player.build_post_game_discussion_messages(
                word=self.config.word,
                actual_imposters=actual_imposters,
                eliminated_players=self.eliminated_players,
                all_clues=self._get_clue_dicts(),
                discussion_so_far=talk_so_far,
            )

            try:
                reaction, actual_model, latency_ms = await self._call_player_llm(
                    player=player,
                    messages=messages,
                    response_format=PostGameReaction,
                    temperature=0.85,
                    action="discussion",
                )
            except Exception as exc:
                logger.warning("Skipping discussion turn for %s: %s", player.player_id, exc)
                continue

            self.system2_latencies_ms.append(latency_ms)
            record = DiscussionRecord(
                player_id=player.player_id,
                player_model=actual_model,
                role=player.role,
                was_eliminated=player.player_id in self.eliminated_players,
                message=reaction.message,
                tone=reaction.tone,
                reply_to=reaction.reply_to,
            )
            self.discussion_records.append(record)

            event_payload = {
                "type": "discussion",
                "player_id": player.player_id,
                "player_model": actual_model,
                "role": player.role.value,
                "was_eliminated": record.was_eliminated,
                "message": reaction.message,
                "tone": reaction.tone,
                "reply_to": reaction.reply_to,
                "latency_ms": latency_ms,
            }
            talk_so_far.append(event_payload)

            if self.history is not None:
                try:
                    self.history.save_discussion(event_payload)
                except Exception as exc:
                    logger.error("Failed to persist discussion: %s", exc)

            await self._emit(event_payload)

        await self._emit({"type": "discussion_end"})

    async def _call_player_llm(
        self,
        *,
        player: AIPlayer,
        messages: List[Dict[str, str]],
        response_format: Any,
        temperature: float,
        action: str,
    ):
        try:
            return await self.openrouter.call_with_fallback(
                messages=messages,
                model=get_model_id(player.model_name),
                response_format=response_format,
                temperature=temperature,
                max_tokens=5000,
            )
        except Exception as exc:
            logger.error("%s all LLM attempts failed during %s: %s", player.player_id, action, exc)
            raise RuntimeError(f"All LLM models failed for {player.player_id} ({action})") from exc

    def _count_remaining_imposters(self) -> int:
        all_imposters = [p.player_id for p in self.players if p.role == PlayerRole.IMPOSTER]
        return len([i for i in all_imposters if i not in self.eliminated_players])

    def _check_win_condition(self):
        all_imposters = [p.player_id for p in self.players if p.role == PlayerRole.IMPOSTER]
        remaining_players = [
            p.player_id for p in self.players if p.player_id not in self.eliminated_players
        ]
        num_civilians = len([p for p in self.players if p.role == PlayerRole.NON_IMPOSTER])
        return check_win_condition(
            eliminated_players=self.eliminated_players,
            all_imposters=all_imposters,
            remaining_players=remaining_players,
            num_civilians=num_civilians,
        )

    def _get_clue_dicts(self) -> List[Dict[str, Any]]:
        return [
            {"round": c.round, "player_id": c.player_id, "clue": c.clue}
            for c in self.all_clues
        ]

    def _build_system1_summary(self, actual_imposters: List[str]) -> Optional[Dict[str, Any]]:
        if not self.system1_evaluations:
            return None

        last_eval = self.system1_evaluations[-1]
        ranked_suspects = sorted(
            last_eval.suspicion_scores.items(),
            key=lambda kv: kv[1],
            reverse=True,
        )
        top_k = [pid for pid, _ in ranked_suspects[: self.config.num_imposters]]
        caught_by_s1 = set(top_k) & set(actual_imposters)
        s1_accuracy = len(caught_by_s1) / len(actual_imposters) if actual_imposters else 0.0

        avg_s1_latency = round(
            sum(e.latency_ms for e in self.system1_evaluations) / len(self.system1_evaluations)
        )
        avg_s2_latency = (
            round(sum(self.system2_latencies_ms) / len(self.system2_latencies_ms))
            if self.system2_latencies_ms
            else 0
        )
        avg_quality = round(
            sum(e.clue_quality_score for e in self.system1_evaluations)
            / len(self.system1_evaluations),
            2,
        )

        return {
            "model": last_eval.model,
            "total_calls": len(self.system1_evaluations),
            "total_questions_evaluated": sum(e.questions_evaluated for e in self.system1_evaluations),
            "total_input_tokens": sum(e.input_tokens for e in self.system1_evaluations),
            "total_output_tokens": sum(e.output_tokens for e in self.system1_evaluations),
            "avg_latency_ms": avg_s1_latency,
            "system2_avg_latency_ms": avg_s2_latency,
            "speedup_factor": round(avg_s2_latency / avg_s1_latency, 1) if avg_s1_latency > 0 else None,
            "avg_clue_quality": avg_quality,
            "final_suspicion_scores": {
                pid: round(prob, 3) for pid, prob in ranked_suspects
            },
            "top_suspects": top_k,
            "detection_accuracy": round(s1_accuracy, 3),
        }

    @traceable(name="calculate_results")
    def _calculate_results(self) -> GameResult:
        actual_imposters = [
            p.player_id for p in self.players if p.role == PlayerRole.IMPOSTER
        ]
        all_eliminated = list(dict.fromkeys(self.eliminated_players))

        correctly_identified = set(all_eliminated) & set(actual_imposters)
        accuracy = (
            len(correctly_identified) / len(actual_imposters) if actual_imposters else 0.0
        )

        win_check = self._check_win_condition()
        winner = win_check.winner
        if winner is None:
            winner = "civilians" if accuracy == 1.0 else "imposters"

        return GameResult(
            word=self.config.word,
            category=self.config.category,
            actual_imposters=actual_imposters,
            eliminated_players=all_eliminated,
            detection_accuracy=accuracy,
            total_rounds=self.current_round,
            all_clues=self.all_clues,
            sequential_votes=self.sequential_votes,
            winner=winner,
            early_end_reason=self.early_end_reason,
            system1_summary=self._build_system1_summary(actual_imposters),
            visual_artifacts=[a.to_event_dict() for a in self.visual_artifacts],
        )
