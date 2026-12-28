"""
GameHistory - Complete audit trail of game events for analysis and replay.
Stores game setup, clues, sequential votes, System 1 evaluations, and final
outcomes in SQLite.
"""

from contextlib import closing
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional
import uuid

logger = logging.getLogger(__name__)


def get_database_path(db_path: Optional[str] = None) -> str:
    """Resolve the SQLite database path from argument or DATABASE_PATH env var."""
    return db_path or os.getenv("DATABASE_PATH", "./data/games.db")


def init_database(db_path: Optional[str] = None) -> str:
    """Initialize SQLite database with schema."""
    resolved = get_database_path(db_path)
    Path(resolved).parent.mkdir(parents=True, exist_ok=True)

    with closing(sqlite3.connect(resolved)) as conn:
        with conn:
            cursor = conn.cursor()

            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS games (
                    id TEXT PRIMARY KEY,
                    word TEXT NOT NULL,
                    category TEXT NOT NULL,
                    num_players INTEGER NOT NULL,
                    num_imposters INTEGER NOT NULL,
                    model_config TEXT NOT NULL,
                    result TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    visitor_id TEXT
                )
                """
            )
            game_cols = {row[1] for row in cursor.execute("PRAGMA table_info(games)").fetchall()}
            if "visitor_id" not in game_cols:
                cursor.execute("ALTER TABLE games ADD COLUMN visitor_id TEXT")
            cursor.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_games_visitor_created
                ON games (visitor_id, created_at DESC)
                """
            )

            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS actions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    game_id TEXT NOT NULL,
                    round INTEGER,
                    player_id TEXT NOT NULL,
                    player_model TEXT NOT NULL,
                    role TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    data TEXT NOT NULL,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (game_id) REFERENCES games(id)
                )
                """
            )

            cursor.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_actions_game_id
                ON actions (game_id, id)
                """
            )

            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS analytics (
                    game_id TEXT PRIMARY KEY,
                    deception_rate REAL,
                    detection_accuracy REAL,
                    avg_clue_quality REAL,
                    voting_consensus REAL,
                    metrics TEXT,
                    FOREIGN KEY (game_id) REFERENCES games(id)
                )
                """
            )

    return resolved


class GameHistory:
    """
    Manages complete game history and SQLite persistence.
    """

    def __init__(
        self,
        game_id: Optional[str] = None,
        db_path: Optional[str] = None,
        visitor_id: Optional[str] = None,
    ):
        self.game_id = game_id or str(uuid.uuid4())
        self.db_path = get_database_path(db_path)
        self.visitor_id = visitor_id
        self.events: List[Dict[str, Any]] = []
        self._game_started_saved = False

    def add_event(
        self,
        event_type: str,
        data: Dict[str, Any],
        player_id: Optional[str] = None,
        round_num: Optional[int] = None,
    ) -> None:
        """Append an event to the in-memory log."""
        self.events.append(
            {
                "type": event_type,
                "timestamp": datetime.now().isoformat(),
                "game_id": self.game_id,
                "player_id": player_id,
                "round": round_num,
                "data": data,
            }
        )

    def save_game_start(self, config: Dict[str, Any], players: List[Dict[str, Any]]) -> None:
        """Insert the parent game row when a game starts."""
        self.add_event("game_start", {"config": config, "players": players})

        with closing(sqlite3.connect(self.db_path)) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO games (id, word, category, num_players, num_imposters, model_config, visitor_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self.game_id,
                        config.get("word", ""),
                        config.get("category", ""),
                        config.get("num_players", 0),
                        config.get("num_imposters", 0),
                        json.dumps({"config": config, "players": players}),
                        self.visitor_id,
                    ),
                )
        self._game_started_saved = True

    def save_clue(
        self,
        round_num: int,
        player_id: str,
        player_model: str,
        role: str,
        clue: str,
        thinking: str,
        confidence: int,
        word_hypothesis: Optional[str] = None,
    ) -> None:
        """Record a clue action."""
        data = {
            "clue": clue,
            "thinking": thinking,
            "confidence": confidence,
            "word_hypothesis": word_hypothesis,
        }
        self.add_event("clue", data, player_id, round_num)

        with closing(sqlite3.connect(self.db_path)) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO actions (game_id, round, player_id, player_model, role, action_type, data)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self.game_id,
                        round_num,
                        player_id,
                        player_model,
                        role,
                        "clue",
                        json.dumps(data),
                    ),
                )

    def save_vote(
        self,
        voting_round: int,
        player_id: str,
        player_model: str,
        role: str,
        vote: str,
        thinking: str,
        reasoning: str,
        confidence: int,
    ) -> None:
        """Record a sequential vote action."""
        data = {
            "voting_round": voting_round,
            "vote": vote,
            "thinking": thinking,
            "reasoning": reasoning,
            "confidence": confidence,
        }
        self.add_event("vote", data, player_id, voting_round)

        with closing(sqlite3.connect(self.db_path)) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO actions (game_id, round, player_id, player_model, role, action_type, data)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self.game_id,
                        voting_round,
                        player_id,
                        player_model,
                        role,
                        "vote",
                        json.dumps(data),
                    ),
                )

    def save_elimination(
        self,
        voting_round: int,
        eliminated_player: str,
        was_imposter: bool,
        vote_counts: Dict[str, int],
        was_tie: bool,
    ) -> None:
        """Record a voting-round elimination so replays reconstruct vote outcomes accurately."""
        data = {
            "voting_round": voting_round,
            "eliminated_player": eliminated_player,
            "was_imposter": was_imposter,
            "vote_counts": dict(vote_counts),
            "was_tie": was_tie,
        }
        self.add_event("elimination", data, eliminated_player, voting_round)

        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute("PRAGMA foreign_keys = ON")
            with conn:
                conn.execute(
                    """
                    INSERT INTO actions (game_id, round, player_id, player_model, role, action_type, data)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self.game_id,
                        voting_round,
                        eliminated_player,
                        "table_vote",
                        "imposter" if was_imposter else "non_imposter",
                        "elimination",
                        json.dumps(data),
                    ),
                )

    def save_system1_analysis(self, evaluation_event: Dict[str, Any]) -> None:
        """Record a System 1 (gemini-decision-2) clue evaluation."""
        self.add_event(
            "system1_analysis",
            evaluation_event,
            evaluation_event.get("player_id"),
            evaluation_event.get("round"),
        )

        with closing(sqlite3.connect(self.db_path)) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO actions (game_id, round, player_id, player_model, role, action_type, data)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self.game_id,
                        evaluation_event.get("round"),
                        evaluation_event.get("player_id", "referee"),
                        evaluation_event.get("model", "gemini-decision-2"),
                        "system1_referee",
                        "system1_analysis",
                        json.dumps(evaluation_event),
                    ),
                )

    def save_cross_exam(self, cross_exam_event: Dict[str, Any]) -> None:
        """Record a Hot Seat pre-vote cross-examination exchange."""
        self.add_event("cross_exam", cross_exam_event, cross_exam_event.get("target_id"))
        with closing(sqlite3.connect(self.db_path)) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO actions (game_id, round, player_id, player_model, role, action_type, data)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self.game_id,
                        cross_exam_event.get("exchange_index"),
                        cross_exam_event.get("target_id", "unknown"),
                        cross_exam_event.get("target_model", "unknown"),
                        cross_exam_event.get("target_role", "unknown"),
                        "cross_exam",
                        json.dumps(cross_exam_event),
                    ),
                )

    def save_discussion(self, discussion_event: Dict[str, Any]) -> None:
        """Record a post-game table talk reaction."""
        self.add_event("discussion", discussion_event, discussion_event.get("player_id"))
        with closing(sqlite3.connect(self.db_path)) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO actions (game_id, round, player_id, player_model, role, action_type, data)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self.game_id,
                        None,
                        discussion_event.get("player_id", "unknown"),
                        discussion_event.get("player_model", "unknown"),
                        discussion_event.get("role", "unknown"),
                        "discussion",
                        json.dumps(discussion_event),
                    ),
                )

    def save_visual_artifact(self, artifact_event: Dict[str, Any]) -> None:
        """Record a generated Nano Banana 3 visual artifact."""
        self.add_event("visual_artifact", artifact_event, "nano_banana", artifact_event.get("round"))
        with closing(sqlite3.connect(self.db_path)) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO actions (game_id, round, player_id, player_model, role, action_type, data)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self.game_id,
                        artifact_event.get("round"),
                        "nano_banana",
                        artifact_event.get("model", "gemini-nano-banana-3"),
                        "visual_artist",
                        "visual_artifact",
                        json.dumps(artifact_event),
                    ),
                )

    def save_game_result(self, result: Dict[str, Any]) -> None:
        """Record final game results and summary analytics."""
        self.add_event("game_end", result)

        with closing(sqlite3.connect(self.db_path)) as conn:
            with conn:
                cursor = conn.execute(
                    """
                    UPDATE games
                    SET result = ?
                    WHERE id = ?
                    """,
                    (json.dumps(result), self.game_id),
                )
                if cursor.rowcount == 0:
                    logger.warning(
                        "save_game_result updated 0 rows for game_id=%s (game_start not saved)",
                        self.game_id,
                    )

                s1 = result.get("system1_summary") or {}
                detection_accuracy = result.get("detection_accuracy")
                deception_rate = (
                    1.0 - float(detection_accuracy)
                    if detection_accuracy is not None
                    else None
                )
                conn.execute(
                    """
                    INSERT OR REPLACE INTO analytics
                        (game_id, deception_rate, detection_accuracy, avg_clue_quality, voting_consensus, metrics)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self.game_id,
                        deception_rate,
                        detection_accuracy,
                        s1.get("avg_clue_quality"),
                        None,
                        json.dumps({"system1": s1}),
                    ),
                )

    @staticmethod
    def load_game(
        game_id: str,
        db_path: Optional[str] = None,
        visitor_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Load a complete game and its actions from SQLite (optionally restricted to visitor_id)."""
        resolved = get_database_path(db_path)
        with closing(sqlite3.connect(resolved)) as conn:
            cursor = conn.cursor()

            cursor.execute(
                """
                SELECT id, word, category, num_players, num_imposters, model_config, result, created_at, visitor_id
                FROM games
                WHERE id = ?
                """,
                (game_id,),
            )
            game_row = cursor.fetchone()
            if not game_row:
                return None

            row_visitor_id = game_row[8]
            if visitor_id is not None and row_visitor_id != visitor_id:
                return None

            cursor.execute(
                "SELECT id, game_id, round, player_id, player_model, role, action_type, data, timestamp FROM actions WHERE game_id = ? ORDER BY id",
                (game_id,),
            )
            action_rows = cursor.fetchall()

        game_dict = dict(
            zip(
                [
                    "id",
                    "word",
                    "category",
                    "num_players",
                    "num_imposters",
                    "model_config",
                    "result",
                    "created_at",
                ],
                game_row[:8],
            )
        )
        if game_dict.get("result"):
            try:
                parsed = json.loads(game_dict["result"])
                game_dict["result"] = parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError as exc:
                logger.error("Failed to parse game result JSON for game %s: %s", game_id, exc)
                game_dict["result"] = None
        if game_dict.get("model_config"):
            try:
                parsed_cfg = json.loads(game_dict["model_config"])
                game_dict["model_config"] = parsed_cfg if isinstance(parsed_cfg, dict) else {}
            except json.JSONDecodeError as exc:
                logger.error("Failed to parse model_config JSON for game %s: %s", game_id, exc)
                game_dict["model_config"] = {}

        actions = []
        for row in action_rows:
            action_dict = dict(
                zip(
                    [
                        "id",
                        "game_id",
                        "round",
                        "player_id",
                        "player_model",
                        "role",
                        "action_type",
                        "data",
                        "timestamp",
                    ],
                    row,
                )
            )
            try:
                parsed_data = json.loads(action_dict["data"])
                action_dict["data"] = parsed_data if isinstance(parsed_data, dict) else {}
            except json.JSONDecodeError as exc:
                logger.error("Skipping malformed action JSON (id=%s): %s", action_dict["id"], exc)
                continue
            actions.append(action_dict)

        return {"game": game_dict, "actions": actions}

    @staticmethod
    def list_games(
        limit: int = 10,
        db_path: Optional[str] = None,
        include_unfinished: bool = False,
        visitor_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """List recent completed games ordered by creation timestamp descending."""
        resolved = get_database_path(db_path)
        with closing(sqlite3.connect(resolved)) as conn:
            cursor = conn.cursor()
            if visitor_id is not None:
                if include_unfinished:
                    cursor.execute(
                        """
                        SELECT id, word, category, num_players, num_imposters, created_at, result
                        FROM games
                        WHERE visitor_id = ?
                        ORDER BY created_at DESC
                        LIMIT ?
                        """,
                        (visitor_id, limit),
                    )
                else:
                    cursor.execute(
                        """
                        SELECT id, word, category, num_players, num_imposters, created_at, result
                        FROM games
                        WHERE result IS NOT NULL AND visitor_id = ?
                        ORDER BY created_at DESC
                        LIMIT ?
                        """,
                        (visitor_id, limit),
                    )
            elif include_unfinished:
                cursor.execute(
                    """
                    SELECT id, word, category, num_players, num_imposters, created_at, result
                    FROM games
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                )
            else:
                cursor.execute(
                    """
                    SELECT id, word, category, num_players, num_imposters, created_at, result
                    FROM games
                    WHERE result IS NOT NULL
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                )
            rows = cursor.fetchall()

        games = []
        for row in rows:
            try:
                result_data = json.loads(row[6]) if row[6] else None
            except json.JSONDecodeError as exc:
                logger.error("Failed to parse game result JSON for game %s: %s", row[0], exc)
                result_data = None
            games.append(
                {
                    "id": row[0],
                    "word": row[1],
                    "category": row[2],
                    "num_players": row[3],
                    "num_imposters": row[4],
                    "created_at": row[5],
                    "result": result_data,
                }
            )
        return games
