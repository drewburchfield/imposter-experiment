"""
Table roster, player-count-scaled skill archetypes, and mystery word bank.

Skill disparity scales strictly with player count:
- 4-5 players: all Sharp (tight, balanced table)
- 6-7 players: subtle mix (mostly Sharp, 1-2 Casual)
- 8-12 players: full party-table spread (Sharp, Casual, Wildcard, Rookie)
"""

import random
from typing import Dict, List, Tuple

ROSTER_PLAYERS: List[Dict[str, str]] = [
    {"name": "Maya", "initials": "MY", "accent": "#38bdf8"},
    {"name": "Devon", "initials": "DV", "accent": "#a78bfa"},
    {"name": "Sora", "initials": "SR", "accent": "#34d399"},
    {"name": "Marcus", "initials": "MC", "accent": "#fb7185"},
    {"name": "Priya", "initials": "PR", "accent": "#fbbf24"},
    {"name": "Leo", "initials": "LO", "accent": "#60a5fa"},
    {"name": "Nadia", "initials": "ND", "accent": "#f472b6"},
    {"name": "Tariq", "initials": "TQ", "accent": "#2dd4bf"},
    {"name": "Hannah", "initials": "HN", "accent": "#c084fc"},
    {"name": "Cole", "initials": "CL", "accent": "#f97316"},
    {"name": "Elena", "initials": "EL", "accent": "#22d3ee"},
    {"name": "Sam", "initials": "SM", "accent": "#a3e635"},
]

ARCHETYPES: Dict[str, Dict[str, str]] = {
    "sharp": {
        "id": "sharp",
        "label": "Sharp",
        "short_desc": "Calibrated clues, reads subtle hedging, bluffs calmly under pressure.",
        "prompt_guidance": (
            "PLAYSTYLE (Sharp): You are a composed, observant party-game player. "
            "Pick natural clues that sit right in the sweet spot between too vague and too obvious. "
            "Track subtle patterns, notice who echoes other people's clues, and stay calm if challenged."
        ),
    },
    "casual": {
        "id": "casual",
        "label": "Casual",
        "short_desc": "Relaxed human player who goes with first instincts and conversational reads.",
        "prompt_guidance": (
            "PLAYSTYLE (Casual): You play intuitively like a friend on game night rather than an analyst. "
            "Go with a relatable everyday association rather than overthinking the optimal move. "
            "Judge suspects by vibe and how smoothly they answer questions."
        ),
    },
    "wildcard": {
        "id": "wildcard",
        "label": "Wildcard",
        "short_desc": "Lateral associations and bold reads that shake up the table.",
        "prompt_guidance": (
            "PLAYSTYLE (Wildcard): You love clever, slightly sideways associations that make people squint "
            "before realizing the connection. You are willing to make a bold accusation when something feels off."
        ),
    },
    "rookie": {
        "id": "rookie",
        "label": "Rookie",
        "short_desc": "Leans a bit literal with clues and can get slightly flustered if put on the spot.",
        "prompt_guidance": (
            "PLAYSTYLE (Rookie): You are still getting the hang of social deduction games. "
            "Your clues lean a little more literal or straightforward than veterans, and if someone "
            "questions you directly, you may sound slightly eager to prove you belong."
        ),
    },
}

VALID_ARCHETYPES = frozenset(ARCHETYPES.keys())

MYSTERY_WORD_BANK: List[Tuple[str, str]] = [
    ("piano", "music"),
    ("campfire", "outdoors"),
    ("espresso", "food"),
    ("lighthouse", "places"),
    ("chess", "games"),
    ("submarine", "vehicles"),
    ("telescope", "science"),
    ("hammock", "outdoors"),
    ("vinyl", "music"),
    ("compass", "tools"),
    ("origami", "art"),
    ("bowling", "sports"),
    ("croissant", "food"),
    ("carousel", "places"),
    ("typewriter", "objects"),
    ("aurora", "nature"),
    ("trampoline", "sports"),
    ("aquarium", "places"),
    ("sourdough", "food"),
    ("hourglass", "objects"),
    ("glacier", "nature"),
    ("banjo", "music"),
    ("greenhouse", "places"),
    ("astronaut", "space"),
]


def get_default_archetypes(num_players: int) -> List[str]:
    """
    Return the default archetype per seat, introducing skill disparity ONLY as player count rises:
    - 4-5 players: all sharp (no disparity)
    - 6-7 players: subtle mix (mostly sharp, 1-2 casual)
    - 8-12 players: full party-table mix (sharp, casual, wildcard, rookie)
    """
    if num_players <= 5:
        return ["sharp"] * num_players
    if num_players <= 7:
        pool = ["sharp", "casual", "sharp", "sharp", "casual", "sharp", "sharp"]
        return pool[:num_players]
    pool = [
        "sharp",
        "casual",
        "sharp",
        "wildcard",
        "casual",
        "rookie",
        "sharp",
        "casual",
        "wildcard",
        "sharp",
        "rookie",
        "casual",
    ]
    return [pool[i % len(pool)] for i in range(num_players)]


def get_seat_profile(seat_index: int) -> Dict[str, str]:
    """Return display name, initials, and accent color for a seat."""
    if seat_index < len(ROSTER_PLAYERS):
        return dict(ROSTER_PLAYERS[seat_index])
    num = seat_index + 1
    return {"name": f"Player {num}", "initials": f"P{num}", "accent": "#94a3b8"}


def pick_mystery_word() -> Tuple[str, str]:
    """Pick a random (word, category) pair for Play Detective / Surprise Me mode."""
    return random.choice(MYSTERY_WORD_BANK)
