"""
Pydantic schemas for structured AI responses.
All AI players return JSON matching these schemas.
"""

from enum import Enum
from typing import Optional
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
