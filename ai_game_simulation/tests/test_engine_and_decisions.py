"""High-signal unit and integration tests for GameEngine, validation, and Gemini Decisions (System 1)."""

import random
from types import SimpleNamespace
import pytest

from src.ai.decisions import GeminiDecisionsClient, System1ClueEvaluation
from src.ai.nano_banana import GeneratedArtwork, NanoBananaArtist
from src.ai.openrouter_sdk import AVAILABLE_MODELS, extract_json_object, is_valid_model_key
from src.ai.schemas import (
    ClueResponse,
    CrossExamDefenseResponse,
    CrossExamQuestionResponse,
    PlayerRole,
    PostGameReaction,
    SingleVoteResponse,
)
from src.game_engine.engine import GameConfig, GameEngine
from src.game_engine.history import GameHistory, init_database
from src.game_engine.player import AIPlayer, GameContext
from src.game_engine.roster import get_default_archetypes
from src.game_engine.validation import validate_clue


class FakeOpenRouterClient:
    """Deterministic fake System 2 client for fast offline tests."""

    def __init__(self, clue_script=None, vote_script=None):
        self.clue_script = list(clue_script or [])
        self.vote_script = list(vote_script or [])
        self.calls = []
        self._counter = 0

    async def aclose(self):
        return None

    async def call_with_fallback(
        self,
        messages,
        model,
        response_format=None,
        temperature=0.7,
        max_tokens=5000,
        max_retries=2,
        fallback_models=None,
    ):
        self.calls.append({"messages": messages, "model": model, "format": response_format})
        self._counter += 1

        if response_format is ClueResponse:
            clue = self.clue_script.pop(0) if self.clue_script else f"clue{self._counter}"
            return (
                ClueResponse(
                    thinking="Analyzing the board carefully to pick a subtle, unique association.",
                    clue=clue,
                    confidence=80,
                    word_hypothesis="ocean",
                ),
                "gemini-3",
                1400,
            )

        if response_format is SingleVoteResponse:
            # Parse eligible players from prompt when no explicit vote script supplied
            target = self.vote_script.pop(0) if self.vote_script else None
            if target is None:
                user_prompt = messages[-1]["content"]
                marker = "Remaining players you can vote for: "
                idx = user_prompt.find(marker)
                if idx != -1:
                    line = user_prompt[idx + len(marker) :].splitlines()[0]
                    target = line.split(",")[0].strip()
                else:
                    target = "Player_1"
            return (
                SingleVoteResponse(
                    thinking="Comparing every clue against the word to pinpoint the outlier.",
                    vote=target,
                    reasoning="Their clue felt vague compared to the rest of the board.",
                    confidence=85,
                ),
                "haiku",
                1900,
            )

        if response_format is CrossExamQuestionResponse:
            return (
                CrossExamQuestionResponse(
                    thinking="Probing whether their vague clue actually connects to the secret word.",
                    question="Why did you give such a broad clue when everyone else got specific?",
                ),
                "gemini-3",
                1100,
            )

        if response_format is CrossExamDefenseResponse:
            return (
                CrossExamDefenseResponse(
                    thinking="Defending calmly and pointing attention elsewhere.",
                    reply="I did not want to hand the word to the imposter on turn one.",
                    word_hypothesis="ocean",
                ),
                "haiku",
                1200,
            )

        if response_format is PostGameReaction:
            return (
                PostGameReaction(
                    message="I cannot believe you fell for my clue in Round 1!",
                    tone="playful",
                    reply_to="Player_1",
                ),
                "gpt4o-mini",
                900,
            )

        raise AssertionError(f"Unexpected response_format: {response_format}")


class FakeNanoBananaArtist:
    """Deterministic fake Nano Banana 3 visual artist."""

    enabled = True
    active_model = "gemini-nano-banana-3"
    active_backend = "google-genai"

    def __init__(self):
        self.calls = []

    async def aclose(self):
        return None

    async def generate_minds_eye(self, *, game_id, round_num, category, clues):
        self.calls.append(("minds_eye", round_num, clues))
        return GeneratedArtwork(
            kind="minds_eye",
            round_num=round_num,
            model=self.active_model,
            backend=self.active_backend,
            filename=f"{game_id}_round{round_num}.png",
            image_url=f"/api/art/{game_id}_round{round_num}.png",
            caption=f"Round {round_num} Mind's Eye",
            clues_used=list(clues),
            latency_ms=420,
        )

    async def generate_case_file_poster(
        self, *, game_id, word, category, actual_imposters, eliminated_players, clues, winner
    ):
        self.calls.append(("case_poster", word))
        return GeneratedArtwork(
            kind="case_poster",
            round_num=None,
            model=self.active_model,
            backend=self.active_backend,
            filename=f"{game_id}_poster.png",
            image_url=f"/api/art/{game_id}_poster.png",
            caption=f'Case File Poster: "{word}"',
            clues_used=list(clues),
            latency_ms=510,
        )


class FakeDecisionsClient:
    """Deterministic fake System 1 (gemini-decision-1) client."""

    enabled = True
    model = "gemini-decision-1"

    def __init__(self):
        self.calls = []

    async def aclose(self):
        return None

    async def evaluate_clue_and_board(
        self,
        *,
        secret_word,
        category,
        num_imposters,
        round_num,
        player_id,
        clue,
        all_clues,
        active_players,
    ):
        self.calls.append({"player_id": player_id, "clue": clue, "round": round_num})
        spoken = list(dict.fromkeys(c["player_id"] for c in all_clues))
        scores = {pid: (0.82 if pid == spoken[0] else 0.18) for pid in spoken}
        return System1ClueEvaluation(
            model=self.model,
            round_num=round_num,
            player_id=player_id,
            clue=clue,
            giveaway_probability=0.08,
            giveaway_confidence=0.92,
            is_giveaway=False,
            clue_quality_score=3.4,
            clue_quality_label="Solid",
            clue_quality_confidence=0.81,
            suspicion_scores=scores,
            top_suspect=spoken[0],
            top_suspect_probability=0.82,
            top_suspect_distribution={pid: 1.0 / len(spoken) for pid in spoken},
            latency_ms=190,
            input_tokens=160,
            output_tokens=0,
            questions_evaluated=2 + len(spoken) + (1 if len(spoken) >= 2 else 0),
        )


def test_validate_clue_allows_unrelated_short_substrings_and_blocks_stems():
    # Previously broken cases: short valid English words inside secret word
    assert validate_clue("air", "airport", "Player_1", PlayerRole.NON_IMPOSTER).valid is True
    assert validate_clue("ice", "juice", "Player_1", PlayerRole.NON_IMPOSTER).valid is True
    assert validate_clue("sun", "sunset", "Player_1", PlayerRole.NON_IMPOSTER).valid is True

    # Secret word embedded in clue is still blocked for civilians
    res = validate_clue("beaches", "beach", "Player_1", PlayerRole.NON_IMPOSTER)
    assert res.valid is False
    assert res.reason == "partial_word_match"

    # Duplicate clues are blocked
    dup = validate_clue("towel", "beach", "Player_2", PlayerRole.NON_IMPOSTER, ["Towel"])
    assert dup.valid is False
    assert dup.reason == "duplicate_clue"

    # Exact word ends game for civilian, remains valid tell for imposter
    civ = validate_clue("beach", "beach", "Player_1", PlayerRole.NON_IMPOSTER)
    assert civ.valid is False and civ.game_over is True
    imp = validate_clue("beach", "beach", "Player_2", PlayerRole.IMPOSTER)
    assert imp.valid is True and imp.game_over is False


def test_player_messages_maintain_strict_system_user_alternation():
    player = AIPlayer(
        player_id="Player_1",
        role=PlayerRole.NON_IMPOSTER,
        secret_word="beach",
        category="nature",
        total_players=6,
        num_imposters=2,
        model_name="haiku",
    )
    player.record_clue(
        ClueResponse(thinking="Good subtle clue for round one.", clue="parking", confidence=80)
    )
    player.record_clue(
        ClueResponse(thinking="Good subtle clue for round two.", clue="cooler", confidence=85)
    )

    clue_msgs = player.build_clue_messages(
        GameContext(current_round=3, clues_so_far=[{"round": 1, "player_id": "Player_1", "clue": "parking"}])
    )
    assert [m["role"] for m in clue_msgs] == ["system", "user"]

    vote_msgs = player.build_single_vote_messages(
        all_clues=[{"round": 1, "player_id": "Player_1", "clue": "parking"}],
        voting_round=1,
        total_voting_rounds=1,
        eliminated_players=[],
        previous_votes_this_round=[],
        word="beach",
        active_players=["Player_1", "Player_2", "Player_3", "Player_4"],
    )
    assert [m["role"] for m in vote_msgs] == ["system", "user"]
    # Explicit active_players guarantees players without clues still appear as valid targets
    assert "Player_2, Player_3, Player_4" in vote_msgs[-1]["content"]


def test_assign_models_shuffles_before_slicing_and_uses_valid_keys():
    config = GameConfig(word="beach", category="nature", num_players=6, num_imposters=2, num_rounds=1)
    engine = GameEngine(config, FakeOpenRouterClient())
    player_ids = [f"Player_{i + 1}" for i in range(6)]

    seen_models = set()
    random.seed(42)
    for _ in range(25):
        assignments = engine._assign_models(player_ids, ["Player_1", "Player_2"])
        assert len(assignments) == 6
        seen_models.update(assignments.values())

    # Previously haiku & qwen-coder were always sliced off in 6-player games
    assert "haiku" in seen_models
    assert "qwen-coder" in seen_models

    # role-based strategy must only assign valid AVAILABLE_MODELS keys
    rb_config = GameConfig(
        word="beach", category="nature", num_players=4, num_imposters=1, model_strategy="role-based"
    )
    rb_engine = GameEngine(rb_config, FakeOpenRouterClient())
    rb_assignments = rb_engine._assign_models(player_ids[:4], ["Player_1"])
    assert all(is_valid_model_key(m) for m in rb_assignments.values())
    assert all(m in AVAILABLE_MODELS for m in rb_assignments.values())


@pytest.mark.asyncio
async def test_gemini_decisions_client_sends_all_three_question_types(monkeypatch):
    # Disabled cleanly when no key is set
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    disabled_client = GeminiDecisionsClient(api_key=None)
    assert disabled_client.enabled is False
    assert (
        await disabled_client.evaluate_clue_and_board(
            secret_word="beach",
            category="nature",
            num_imposters=1,
            round_num=1,
            player_id="Player_1",
            clue="parking",
            all_clues=[],
            active_players=["Player_1", "Player_2"],
        )
        is None
    )

    # Active client with mocked google-genai aio.decisions.create
    captured = {}

    async def fake_create(*, model, input, questions, timeout=None):
        captured["model"] = model
        captured["input"] = input
        captured["questions"] = questions
        return SimpleNamespace(
            answers={
                "is_giveaway": SimpleNamespace(noul=0.12, confidence=0.88),
                "clue_quality": SimpleNamespace(score=3.8, confidence=0.79),
                "suspect_Player_1": SimpleNamespace(noul=0.22, confidence=0.78),
                "suspect_Player_2": SimpleNamespace(noul=0.81, confidence=0.81),
                "top_suspect": SimpleNamespace(
                    choice="Player_2",
                    confidence=0.76,
                    probabilities={"Player_1": 0.24, "Player_2": 0.76},
                ),
            },
            usage=SimpleNamespace(total_input_tokens=210, total_output_tokens=0),
        )

    client = GeminiDecisionsClient(api_key="fake-key")
    client._client = SimpleNamespace(aio=SimpleNamespace(decisions=SimpleNamespace(create=fake_create)))

    result = await client.evaluate_clue_and_board(
        secret_word="beach",
        category="nature",
        num_imposters=1,
        round_num=1,
        player_id="Player_2",
        clue="nice",
        all_clues=[
            {"round": 1, "player_id": "Player_1", "clue": "parking"},
            {"round": 1, "player_id": "Player_2", "clue": "nice"},
        ],
        active_players=["Player_1", "Player_2", "Player_3", "Player_4"],
    )

    assert captured["model"] == "gemini-decision-1"
    assert captured["questions"]["is_giveaway"]["type"] == "noul"
    assert captured["questions"]["clue_quality"]["type"] == "score"
    assert captured["questions"]["top_suspect"]["type"] == "choice"
    assert result is not None
    assert result.output_tokens == 0
    assert result.top_suspect == "Player_2"
    assert result.suspicion_scores["Player_2"] == pytest.approx(0.81)
    assert result.is_giveaway is False


@pytest.mark.asyncio
async def test_full_game_with_clue_retry_system1_and_sqlite_persistence(tmp_path):
    db_file = str(tmp_path / "test_games.db")
    init_database(db_file)
    history = GameHistory(game_id="game-test-1", db_path=db_file)

    # Player_2 repeats Player_1's clue first ("parking"), then succeeds on retry ("cooler")
    openrouter = FakeOpenRouterClient(clue_script=["parking", "parking", "cooler", "umbrella", "towel"])
    decisions = FakeDecisionsClient()
    artist = FakeNanoBananaArtist()
    config = GameConfig(
        word="beach",
        category="nature",
        num_players=4,
        num_imposters=1,
        num_rounds=1,
        num_voting_rounds=1,
        enable_system1=True,
        enable_discussion=True,
        enable_visuals=True,
    )

    events = []

    async def collect(ev):
        events.append(ev)

    engine = GameEngine(
        config=config,
        openrouter_client=openrouter,
        decisions_client=decisions,
        artist=artist,
        history=history,
    )
    engine.set_event_callback(collect)

    result = await engine.run_game()

    event_types = [e["type"] for e in events]
    assert event_types[0] == "game_start"
    assert event_types[-1] == "game_complete"
    assert event_types.count("clue") == 4
    assert event_types.count("system1_analysis") == 4
    assert event_types.count("cross_exam") == 2
    assert event_types.count("vote") == 4
    assert event_types.count("elimination") == 1
    assert event_types.count("discussion") == 4
    assert event_types.count("visual_artifact") == 2
    assert result.system1_summary is not None
    assert result.system1_summary["total_output_tokens"] == 0
    assert result.system1_summary["total_calls"] == 4
    assert result.visual_artifacts and len(result.visual_artifacts) == 2

    # Verify SQLite persistence round-trip actually saved game, actions, cross-exam, discussion, visuals, and result
    loaded = GameHistory.load_game("game-test-1", db_path=db_file)
    assert loaded is not None
    assert loaded["game"]["word"] == "beach"
    assert loaded["game"]["result"]["word"] == "beach"
    action_types = [a["action_type"] for a in loaded["actions"]]
    assert action_types.count("clue") == 4
    assert action_types.count("system1_analysis") == 4
    assert action_types.count("cross_exam") == 2
    assert action_types.count("vote") == 4
    assert action_types.count("elimination") == 1
    assert action_types.count("discussion") == 4
    assert action_types.count("visual_artifact") == 2

    listed = GameHistory.list_games(limit=5, db_path=db_file)
    assert len(listed) == 1
    assert listed[0]["id"] == "game-test-1"


def test_extract_json_object_recovers_markdown_fenced_responses():
    fenced = 'Sure! Here you go:\n```json\n{"clue": "towel", "confidence": 85}\n```'
    assert extract_json_object(fenced) == '{"clue": "towel", "confidence": 85}'


def test_nano_banana_artist_disables_cleanly_without_keys(tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("VIBE_PROXY_URL", raising=False)
    artist = NanoBananaArtist(art_dir=str(tmp_path))
    assert artist.enabled is False


@pytest.mark.asyncio
async def test_game_stops_before_voting_when_civilian_reveals_secret_word():
    # Every player says "beach" -> first civilian immediately triggers early game over
    openrouter = FakeOpenRouterClient(clue_script=["beach", "beach", "beach", "beach"])
    config = GameConfig(word="beach", category="nature", num_players=4, num_imposters=1, num_rounds=2)
    events = []

    async def collect(ev):
        events.append(ev)

    engine = GameEngine(config=config, openrouter_client=openrouter)
    engine.set_event_callback(collect)
    result = await engine.run_game()

    event_types = [e["type"] for e in events]
    assert "voting_start" not in event_types
    assert "vote" not in event_types
    assert event_types[-1] == "game_complete"
    assert result.early_end_reason is not None


def test_skill_disparity_scales_only_as_player_count_increases():
    # 4-5 players: strictly balanced (all sharp, zero disparity)
    assert get_default_archetypes(4) == ["sharp", "sharp", "sharp", "sharp"]
    assert get_default_archetypes(5) == ["sharp", "sharp", "sharp", "sharp", "sharp"]

    # 6-7 players: subtle mix (only sharp + casual)
    six = get_default_archetypes(6)
    assert len(six) == 6
    assert set(six) == {"sharp", "casual"}

    # 8-12 players: full party-table spread including wildcard and rookie
    eight = get_default_archetypes(8)
    assert len(eight) == 8
    assert {"sharp", "casual", "wildcard", "rookie"}.issubset(set(eight))


def test_secret_word_leak_beats_duplicate_check_and_win_conditions():
    from src.ai.openrouter_sdk import OpenRouterSDKClient
    from src.game_engine.validation import check_win_condition

    # Civilian saying the secret word ends the game even if an imposter guessed it earlier
    leak = validate_clue(
        clue="beach",
        secret_word="beach",
        player_id="Player_2",
        role=PlayerRole.NON_IMPOSTER,
        previous_clues=["beach"],
    )
    assert leak.valid is False
    assert leak.game_over is True
    assert leak.reason == "word_match"

    # Win condition parity and victory boundaries
    imposters = ["P1", "P2"]
    in_progress = check_win_condition([], imposters, ["P1", "P2", "P3", "P4", "P5"], num_civilians=3)
    assert in_progress.game_over is False
    assert in_progress.winner is None

    parity = check_win_condition(["P3"], imposters, ["P1", "P2", "P4", "P5"], num_civilians=3)
    assert parity.game_over is True
    assert parity.winner == "imposters"

    civ_win = check_win_condition(["P1", "P2"], imposters, ["P3", "P4", "P5"], num_civilians=3)
    assert civ_win.game_over is True
    assert civ_win.winner == "civilians"

    # Vibe Proxy client must never forward an OpenRouter API key
    vp_client = OpenRouterSDKClient(
        provider="vibeproxy",
        api_key="sk-or-secret-should-not-leak",
        base_url="http://localhost:8317/v1",
    )
    assert vp_client.provider == "vibeproxy"
    assert vp_client.api_key == "vibe-proxy"
