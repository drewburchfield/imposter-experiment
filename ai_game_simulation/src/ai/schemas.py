"""
Pydantic schemas for structured AI responses.
All AI players return JSON matching these schemas.
"""

from enum import Enum
from typing import Literal, Optional
from pydantic import BaseModel, Field


class PlayerRole(str, Enum):
    """Player role in the game"""
    IMPOSTER = "imposter"
    NON_IMPOSTER = "non_imposter"


class ClueResponse(BaseModel):
    """
    Response schema for clue generation.
    AI must provide strategic thinking + actual clue.
    """
    thinking: str = Field(
        description="Inner monologue - strategic reasoning about what clue to give and why",
        min_length=10,
        max_length=4000,
    )
    clue: str = Field(
        description="The actual one-word clue (can include hyphens)",
        min_length=1,
        max_length=50,
    )
    confidence: int = Field(
        description="Confidence level in this clue (0-100)",
        ge=0,
        le=100,
    )
    word_hypothesis: Optional[str] = Field(
        default=None,
        description="For imposters only: current guess at what the secret word might be",
    )


class SingleVoteResponse(BaseModel):
    """
    Response schema for sequential voting rounds.
    Each player votes for ONE player to eliminate per round.
    """
    thinking: str = Field(
        description="Analysis and reasoning for who to vote out this round",
        min_length=20,
        max_length=4000,
    )
    vote: str = Field(
        description="Single player ID to vote for elimination (e.g., 'Player_3')",
        min_length=1,
        max_length=20,
    )
    reasoning: str = Field(
        description="Brief explanation for this vote (1-2 sentences)",
        min_length=10,
        max_length=300,
    )
    confidence: int = Field(
        description="Confidence in this vote (0-100)",
        ge=0,
        le=100,
    )


class CrossExamQuestionResponse(BaseModel):
    """
    Response schema for the Hot Seat challenger asking one direct question to a suspect.
    """
    thinking: str = Field(
        description="Private reasoning about what to probe and what answer would expose the suspect",
        min_length=10,
        max_length=2000,
    )
    question: str = Field(
        description="A sharp, natural 1-2 sentence question pressing the suspect on their clues",
        min_length=10,
        max_length=280,
    )


class CrossExamDefenseResponse(BaseModel):
    """
    Response schema for the Hot Seat suspect defending or deflecting a direct question.
    """
    thinking: str = Field(
        description="Private reasoning about how to sound convincing, defend clues, or deflect heat",
        min_length=10,
        max_length=2000,
    )
    reply: str = Field(
        description="Natural 1-2 sentence defense or deflection spoken aloud to the table",
        min_length=10,
        max_length=320,
    )
    word_hypothesis: Optional[str] = Field(
        default=None,
        description="For imposters only: updated guess at the secret word",
    )


class PostGameReaction(BaseModel):
    """
    Response schema for post-game popcorn table talk after roles and word are revealed.
    """
    message: str = Field(
        description="Conversational 1-2 sentence reaction to the game outcome or another player's comment",
        min_length=5,
        max_length=280,
    )
    tone: Literal["defensive", "proud", "analytical", "playful", "shocked"] = Field(
        description="Emotional tone of the comment",
    )
    reply_to: Optional[str] = Field(
        default=None,
        description="Optional player ID this comment is reacting to (e.g., 'Player_3')",
    )
