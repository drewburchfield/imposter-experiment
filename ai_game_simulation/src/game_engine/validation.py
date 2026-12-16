"""
Game rule validation and enforcement.
Handles word restrictions, win conditions, and tie resolution.
"""

from dataclasses import dataclass
from typing import List, Optional
import random

from ..ai.schemas import PlayerRole


@dataclass
class ValidationResult:
    """Result of validating a clue or action."""
    valid: bool
    reason: Optional[str] = None
    game_over: bool = False
    message: Optional[str] = None


def validate_clue(
    clue: str,
    secret_word: str,
    player_id: str,
    role: PlayerRole,
    previous_clues: Optional[List[str]] = None,
) -> ValidationResult:
    """
    Validate a clue according to deterministic game rules.

    Rules:
    0. Cannot repeat a clue already on the board.
    1. Non-imposters cannot say the exact secret word (game over if they do).
       Imposters who coincidentally guess the secret word remain in play
       (their clue is recorded as a huge tell for other players).
    2. Non-imposters cannot embed the secret word inside their clue (e.g.
       "beaches" or "beachball" for "beach"), nor use a near-complete truncated
       stem of the secret word (>= 4 chars and >= 60% of secret word length).
       Short unrelated substrings like "air" in "airport" or "ice" in "juice"
       are allowed; semantic giveaways/synonyms are checked separately by the
       System 1 Gemini Decisions referee when configured.
    3. Multi-word clues (> 3 words) are allowed but flagged.
    """
    clue_norm = clue.lower().strip()
    word_norm = secret_word.lower().strip()

    if not clue_norm:
        return ValidationResult(
            valid=False,
            reason="empty_clue",
            game_over=False,
            message=f"{player_id} submitted an empty clue.",
        )

    # Rule 1: Exact match with secret word (checked before duplicate check so a civilian leak cannot be masked)
    if clue_norm == word_norm:
        if role == PlayerRole.IMPOSTER:
            if previous_clues and clue_norm in {c.lower().strip() for c in previous_clues}:
                return ValidationResult(
                    valid=False,
                    reason="duplicate_clue",
                    game_over=False,
                    message=f"{player_id} repeated clue '{clue}' - clues must be unique!",
                )
            return ValidationResult(
                valid=True,
                reason="imposter_said_word",
                game_over=False,
                message=f"{player_id} said '{clue}' - coincidentally the secret word! A huge tell for other players.",
            )
        return ValidationResult(
            valid=False,
            reason="word_match",
            game_over=True,
            message=f"{player_id} broke the rule by saying the secret word '{clue}'! Game over.",
        )

    # Rule 2: Cannot repeat a clue already given
    if previous_clues:
        normalized_prev = {c.lower().strip() for c in previous_clues}
        if clue_norm in normalized_prev:
            return ValidationResult(
                valid=False,
                reason="duplicate_clue",
                game_over=False,
                message=f"{player_id} repeated clue '{clue}' - clues must be unique!",
            )

    # Rule 2: Morphological / stem containment for non-imposters only
    if role == PlayerRole.NON_IMPOSTER and len(word_norm) > 3:
        contains_secret = word_norm in clue_norm
        is_long_stem_of_secret = (
            len(clue_norm) >= 4
            and clue_norm in word_norm
            and (len(clue_norm) / len(word_norm)) >= 0.6
        )
        if contains_secret or is_long_stem_of_secret:
            return ValidationResult(
                valid=False,
                reason="partial_word_match",
                game_over=False,
                message=f"{player_id}'s clue '{clue}' contains the secret word stem!",
            )

    # Rule 3: Clue length warning (still valid)
    word_count = len(clue_norm.split())
    if word_count > 3:
        return ValidationResult(
            valid=True,
            reason="long_clue",
            message=f"{player_id} gave a {word_count}-word clue ('{clue}'). One word is standard.",
        )

    return ValidationResult(valid=True)


@dataclass
class WinCondition:
    """Game end state."""
    game_over: bool
    winner: Optional[str]  # 'civilians', 'imposters', or None
    reason: str
    eliminated_imposters: List[str]
    surviving_imposters: List[str]


def check_win_condition(
    eliminated_players: List[str],
    all_imposters: List[str],
    remaining_players: List[str],
    num_civilians: int,
) -> WinCondition:
    """
    Check if game should end based on current eliminations.

    Win Conditions:
    - Civilians win: ALL imposters eliminated
    - Imposters win: Surviving imposters equal or outnumber remaining civilians
    """
    eliminated_imposters = [p for p in eliminated_players if p in all_imposters]
    surviving_imposters = [p for p in all_imposters if p not in eliminated_players]

    if len(surviving_imposters) == 0:
        return WinCondition(
            game_over=True,
            winner="civilians",
            reason="all_imposters_eliminated",
            eliminated_imposters=eliminated_imposters,
            surviving_imposters=[],
        )

    eliminated_civilians = [p for p in eliminated_players if p not in all_imposters]
    remaining_civilians = num_civilians - len(eliminated_civilians)

    if len(surviving_imposters) >= remaining_civilians:
        return WinCondition(
            game_over=True,
            winner="imposters",
            reason="imposters_outnumber_civilians",
            eliminated_imposters=eliminated_imposters,
            surviving_imposters=surviving_imposters,
        )

    return WinCondition(
        game_over=False,
        winner=None,
        reason="game_in_progress",
        eliminated_imposters=eliminated_imposters,
        surviving_imposters=surviving_imposters,
    )


def resolve_vote_tie(
    tied_players: List[str],
    method: str = "random",
) -> str:
    """Resolve a tie in voting."""
    if method == "random":
        return random.choice(tied_players)
    if method == "first":
        return sorted(tied_players)[0]
    return tied_players[0]
