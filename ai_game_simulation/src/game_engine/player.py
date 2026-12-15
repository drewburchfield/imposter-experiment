"""
AIPlayer class - represents a single AI agent playing the imposter game.
Each player maintains isolated role knowledge and builds clean [system, user]
prompts for every turn so strict providers (like Anthropic Claude) never see
broken role alternation.
"""

import logging
from dataclasses import dataclass
from typing import Dict, List, Optional

from ..ai.prompts import (
    IMPOSTER_SYSTEM_PROMPT,
    NON_IMPOSTER_SYSTEM_PROMPT,
    build_clue_prompt,
    build_post_game_discussion_prompt,
    build_single_vote_prompt,
)
from ..ai.schemas import ClueResponse, PlayerRole

logger = logging.getLogger(__name__)


@dataclass
class PlayerKnowledge:
    """What this specific player knows about the game."""
    my_role: PlayerRole
    my_word: Optional[str]  # None for imposters
    category: str
    total_players: int
    num_imposters: int
    player_id: str


@dataclass
class GameContext:
    """Public game state visible to a player on their turn."""
    current_round: int
    clues_so_far: List[Dict]  # {round, player_id, clue}


class AIPlayer:
    """
    Represents a single AI player with isolated role knowledge.
    """

    def __init__(
        self,
        player_id: str,
        role: PlayerRole,
        secret_word: Optional[str],
        category: str,
        total_players: int,
        num_imposters: int,
        model_name: str = "gemini-3",
    ):
        self.player_id = player_id
        self.role = role
        self.secret_word = secret_word  # None for imposters
        self.category = category
        self.model_name = model_name

        self.knowledge = PlayerKnowledge(
            my_role=role,
            my_word=secret_word,
            category=category,
            total_players=total_players,
            num_imposters=num_imposters,
            player_id=player_id,
        )

        # Tracking for analysis
        self.clues_given: List[ClueResponse] = []

        logger.info("Created %s: %s, model=%s", player_id, role.value, model_name)

    def get_system_prompt(self) -> str:
        """Generate role-specific system prompt."""
        if self.role == PlayerRole.NON_IMPOSTER:
            return NON_IMPOSTER_SYSTEM_PROMPT.format(
                player_id=self.player_id,
                word=self.secret_word,
                category=self.category,
                total_players=self.knowledge.total_players,
                num_imposters=self.knowledge.num_imposters,
            )
        return IMPOSTER_SYSTEM_PROMPT.format(
            player_id=self.player_id,
            category=self.category,
            total_players=self.knowledge.total_players,
            num_imposters=self.knowledge.num_imposters,
        )

    def build_clue_messages(self, context: GameContext) -> List[Dict[str, str]]:
        """
        Build clean [system, user] messages for clue generation.
        All prior clues (including this player's own) are included in the user prompt.
        """
        clue_prompt = build_clue_prompt(
            player_id=self.player_id,
            role=self.role,
            current_round=context.current_round,
            previous_clues=context.clues_so_far,
            word=self.secret_word,
            category=self.category,
        )
        return [
            {"role": "system", "content": self.get_system_prompt()},
            {"role": "user", "content": clue_prompt},
        ]

    def build_single_vote_messages(
        self,
        all_clues: List[Dict],
        voting_round: int,
        total_voting_rounds: int,
        eliminated_players: List[str],
        previous_votes_this_round: List[Dict],
        word: str,
        active_players: Optional[List[str]] = None,
    ) -> List[Dict[str, str]]:
        """Build clean [system, user] messages for sequential voting."""
        single_vote_prompt = build_single_vote_prompt(
            player_id=self.player_id,
            role=self.role,
            all_clues=all_clues,
            voting_round=voting_round,
            total_voting_rounds=total_voting_rounds,
            eliminated_players=eliminated_players,
            previous_votes_this_round=previous_votes_this_round,
            word=word,
            category=self.category,
            active_players=active_players,
        )
        return [
            {"role": "system", "content": self.get_system_prompt()},
            {"role": "user", "content": single_vote_prompt},
        ]

    def record_clue(self, clue_response: ClueResponse) -> None:
        """Record a clue this player gave."""
        self.clues_given.append(clue_response)

    def build_post_game_discussion_messages(
        self,
        *,
        word: str,
        actual_imposters: List[str],
        eliminated_players: List[str],
        all_clues: List[Dict],
        discussion_so_far: List[Dict],
    ) -> List[Dict[str, str]]:
        """Build clean [system, user] messages for post-game table talk."""
        prompt = build_post_game_discussion_prompt(
            player_id=self.player_id,
            role=self.role,
            word=word,
            category=self.category,
            my_clues=[c.clue for c in self.clues_given],
            actual_imposters=actual_imposters,
            eliminated_players=eliminated_players,
            all_clues=all_clues,
            discussion_so_far=discussion_so_far,
        )
        return [
            {"role": "system", "content": self.get_system_prompt()},
            {"role": "user", "content": prompt},
        ]

    def __repr__(self) -> str:
        role_emoji = "🎭" if self.role == PlayerRole.IMPOSTER else "✓"
        return f"{role_emoji} {self.player_id} ({self.model_name})"
