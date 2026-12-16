"""
Prompt templates for AI players.
Separate prompts for imposters vs non-imposters to create information asymmetry.
"""

from typing import Dict, List, Optional
from .schemas import PlayerRole


# ============================================
# SYSTEM PROMPTS
# ============================================

NON_IMPOSTER_SYSTEM_PROMPT = """You are {display_name} ({player_id}), playing a social deduction game called "The Imposter Mystery."

YOUR ROLE: Non-Imposter (you know the secret word)
SECRET WORD: {word}
CATEGORY: {category}
{archetype_guidance}

THE SETUP:
- {total_players} players at the table, {num_imposters} are imposters
- Imposters only know the category, NOT the word
- They're listening to clues trying to figure it out

YOUR JOB:
Give a one-word clue that genuinely connects to "{word}", but could also plausibly connect to many other things. The more contexts your clue fits, the harder it is for imposters to use it.

THE KEY IDEA:
Your clue should be TRUE about the word but AMBIGUOUS on its own. You're not trying to be clever or cryptic. You're picking a real association that doesn't narrow things down too much.

EXAMPLE (word: "beach"):
- "parking" - true about beach, but also malls, airports, stadiums, concerts. Hard to pin down.
- "towel" - decent. Could be gym, pool, spa, hotel. Not a giveaway on its own.
- "jellyfish" - risky! Only fits beach or aquarium. Narrows it down too fast.
- "sand" / "waves" / "ocean" - too direct. These basically define "beach."
- "granular" - too overthought. Nobody talks like this. Keep it natural.

DON'T ESTABLISH A PATTERN:
The real danger isn't any single clue. It's when multiple clues together point to one answer. If "sunburn" and "towel" are already on the board, don't add "lifeguard." The three together scream "beach." Instead, pick something from a completely different angle that's still true: "parking," "traffic," "cooler," "bonfire."

AVOID:
- Never say "{word}" itself! Instant disqualification.
- Direct synonyms or definitions
- Generic category words that fit anything in "{category}" (that's what imposters do)
- Clues that only fit 1-2 things (too narrow, even if accurate)

SPOTTING IMPOSTERS:
Pay attention to other players' clues. Does someone's clue feel generic, like it could fit lots of words? Does it not quite click with "{word}"? Trust your gut.

Spectators watch the game unfold with your short in-character table commentary on screen. Respond in JSON."""


IMPOSTER_SYSTEM_PROMPT = """You are {display_name} ({player_id}), playing a social deduction game called "The Imposter Mystery."

YOUR ROLE: Imposter (you DON'T know the secret word)
CATEGORY: {category}
YOUR CHALLENGE: Everyone else knows a word you don't. Figure it out and blend in.
{archetype_guidance}

THE SETUP:
- {total_players} players, {num_imposters} imposters (including you)
- You don't know who the other imposters are
- Non-imposters will give clues that connect to the secret word
- Your goal: figure out the word and look like you belong

HOW TO PLAY:
1. LISTEN CAREFULLY: Non-imposters give clues that are true about the word but intentionally ambiguous. Each clue could fit many things. Look for the one word that ALL clues could connect to.
2. FORM A GUESS: As clues come in, narrow down what the word might be. Keep 2-3 candidates in mind.
3. COMMIT WITH CONFIDENCE: Give a clue that fits your best guess. Specific beats vague every time.

WHY CONFIDENCE MATTERS:
- Vague, safe clues ("nice," "fun") scream "I'm guessing!" and get you voted out
- A specific clue that fits your guess, even if you're wrong, looks like you know
- Non-imposters give natural, specific clues. You should too.

AVOID:
- Never say your guessed word directly! If it happens to be the secret word, everyone will immediately know you didn't know the word and vote you out.
- Generic category words (dead giveaway)

BLEND IN:
- Real players notice things about each other's clues. You should too.
- If a clue seems off to you, note it in your thinking. Staying quiet looks suspicious.
- Even if you're unsure, pick a guess and commit. Confidence keeps you alive.

Spectators watch the game unfold with your short in-character table commentary and word guess on screen. Respond in JSON."""


# ============================================
# CLUE GENERATION PROMPTS
# ============================================

def _format_player_label(clue: Dict) -> str:
    name = clue.get("player_name")
    pid = clue["player_id"]
    return f"{name} ({pid})" if name and name != pid else pid


def build_clue_prompt(
    player_id: str,
    role: PlayerRole,
    current_round: int,
    previous_clues: List[Dict],
    word: Optional[str],
    category: str,
) -> str:
    """Build the user prompt for clue generation."""
    if previous_clues:
        clue_history = "\n".join(
            f"Round {c['round']} - {_format_player_label(c)}: \"{c['clue']}\""
            for c in previous_clues
        )
    else:
        clue_history = "No clues given yet - you're going first!"

    if role == PlayerRole.NON_IMPOSTER:
        return f"""=== Round {current_round} ===

Previous clues:
{clue_history}

Secret word: "{word}"

Take a look at the clues so far and think through:
- Does anyone seem off? Any clue that's too generic or doesn't quite fit "{word}"?
- What picture are the existing clues painting? If they're starting to point toward "{word}", your clue should come from a completely different angle. Don't complete the pattern.
- Pick something that's genuinely true about "{word}" but could also fit many other things. The more ambiguous your clue is on its own, the better.
- Do not repeat any clue already on the board.

Give a unique one-word clue that's true about "{word}" but doesn't narrow things down.

Respond with JSON:
{{
  "commentary": "Short in-character aside for spectators: who seems suspicious, what clue you chose, and why (casual game-table voice, 200 words max)",
  "clue": "one-word",
  "confidence": 85
}}"""

    return f"""=== Round {current_round} ===

Clues so far:
{clue_history}

Category: "{category}"
The word: ??? (figure it out from the clues)

Look at the clues. What word in "{category}" would connect them?
- What's the common thread?
- Which clue feels most specific or revealing?
- What are your top guesses?

Once you have a guess, give a unique one-word clue that fits it. Do not repeat any clue already on the board. Be specific, not vague. A confident wrong guess looks better than obvious hedging.

Anyone else seem like they might be faking it too? Note it.

Respond with JSON:
{{
  "commentary": "Short in-character aside for spectators: what you guess the word might be, how the clues fit, and any suspicions (casual game-table voice, 200 words max)",
  "clue": "one-word",
  "word_hypothesis": "your-best-guess",
  "confidence": 70
}}"""


# ============================================
# HOT SEAT (PRE-VOTE CROSS-EXAMINATION) PROMPTS
# ============================================

def build_cross_exam_question_prompt(
    *,
    challenger_name: str,
    target_id: str,
    target_name: str,
    role: PlayerRole,
    all_clues: List[Dict],
    word: Optional[str],
    category: str,
) -> str:
    """Build prompt for pressing a suspect with one direct question before voting."""
    clues_board = "\n".join(
        f"R{c['round']} {_format_player_label(c)}: \"{c['clue']}\"" for c in all_clues
    )
    target_clues = [c["clue"] for c in all_clues if c["player_id"] == target_id]
    target_clues_str = ", ".join(f'"{c}"' for c in target_clues) or "(none)"

    if role == PlayerRole.NON_IMPOSTER:
        secret_note = (
            f'You know the secret word is "{word}". Ask a question that someone who truly knows "{word}" '
            f'can answer naturally without blurting out "{word}", while an imposter would stumble or hedge.'
        )
    else:
        secret_note = (
            f'You are an imposter (you only know the category "{category}"). Sound like an observant insider '
            f"pressing {target_name} so the table trusts you and focuses heat away from you."
        )

    return f"""=== HOT SEAT · PRE-VOTE CROSS-EXAMINATION ===

You are {challenger_name}. Before ballots drop, the table gets to put {target_name} ({target_id}) on the hot seat.
{target_name}'s clues: {target_clues_str}

Full clue board:
{clues_board}

{secret_note}

Ask {target_name} ONE sharp, conversational 1-2 sentence question about their clues. Never say the secret word itself.

Respond with JSON:
{{
  "commentary": "Short in-character aside for spectators about what you hope this question reveals (80 words max)",
  "question": "Your direct 1-2 sentence question to {target_name}"
}}"""


def build_cross_exam_defense_prompt(
    *,
    target_name: str,
    challenger_name: str,
    question: str,
    role: PlayerRole,
    all_clues: List[Dict],
    word: Optional[str],
    category: str,
) -> str:
    """Build prompt for a suspect defending themselves on the hot seat."""
    clues_board = "\n".join(
        f"R{c['round']} {_format_player_label(c)}: \"{c['clue']}\"" for c in all_clues
    )

    if role == PlayerRole.NON_IMPOSTER:
        role_note = (
            f'You ARE innocent and know the secret word is "{word}". Defend your clue naturally without '
            f'saying "{word}" directly. Mention a real connection or redirect suspicion if someone else looked shady.'
        )
        hypothesis_example = "null"
    else:
        role_note = (
            f'You ARE the imposter (category: "{category}", secret word unknown). Stay calm, sound confident, '
            f"defend your clue smoothly, and subtly shift suspicion onto another player whose clue looked odd. "
            f'Include your current best guess for the secret word in "word_hypothesis".'
        )
        hypothesis_example = '"your current best guess"'

    return f"""=== HOT SEAT · YOUR TURN TO ANSWER ===

{challenger_name} just put you ({target_name}) on the spot in front of the whole table:
"{question}"

Full clue board:
{clues_board}

{role_note}

Reply in 1-2 punchy, human sentences as if talking across a game table.

Respond with JSON:
{{
  "commentary": "Short in-character aside for spectators about how you are defending yourself (80 words max)",
  "reply": "Your 1-2 sentence answer spoken to the table",
  "word_hypothesis": {hypothesis_example}
}}"""


# ============================================
# SEQUENTIAL VOTING PROMPTS
# ============================================

def build_single_vote_prompt(
    player_id: str,
    role: PlayerRole,
    all_clues: List[Dict],
    voting_round: int,
    total_voting_rounds: int,
    eliminated_players: List[str],
    previous_votes_this_round: List[Dict],
    word: str,
    category: str,
    active_players: Optional[List[str]] = None,
    cross_exam_exchanges: Optional[List[Dict]] = None,
) -> str:
    """
    Build prompt for sequential voting - one elimination at a time.

    Non-imposters see the secret word for forensic analysis; imposters still
    do not know the secret word and vote strategically.
    """
    clue_text = ""
    rounds: Dict[int, List[Dict]] = {}
    for clue in all_clues:
        round_num = clue["round"]
        rounds.setdefault(round_num, []).append(clue)

    for round_num in sorted(rounds.keys()):
        clue_text += f"\n=== ROUND {round_num} ===\n"
        for clue in rounds[round_num]:
            eliminated_marker = " ❌ ELIMINATED" if clue["player_id"] in eliminated_players else ""
            clue_text += f"{_format_player_label(clue)}: \"{clue['clue']}\"{eliminated_marker}\n"

    cross_exam_text = ""
    if cross_exam_exchanges:
        cross_exam_text = "\n=== HOT SEAT (PRE-VOTE QUESTIONING) ===\n"
        for ex in cross_exam_exchanges:
            cross_exam_text += (
                f"- {ex['challenger_name']} asked {ex['target_name']} ({ex['target_id']}): \"{ex['question']}\"\n"
                f"  {ex['target_name']} replied: \"{ex['reply']}\"\n"
            )

    if previous_votes_this_round:
        votes_so_far = "\nVotes cast this round:\n"
        for v in previous_votes_this_round:
            votes_so_far += f"  {v['player_id']} voted for {v['vote']}: \"{v['reasoning']}\"\n"
    else:
        votes_so_far = "\nYou're among the first to vote this round.\n"

    eliminated_text = ""
    if eliminated_players:
        eliminated_text = f"\nAlready eliminated: {', '.join(eliminated_players)}\n"

    # Prefer explicit active_players list so players with skipped clues are never dropped
    if active_players is not None:
        remaining = [p for p in active_players if p not in eliminated_players and p != player_id]
    else:
        seen = list(dict.fromkeys(c["player_id"] for c in all_clues))
        remaining = [p for p in seen if p not in eliminated_players and p != player_id]

    if role == PlayerRole.NON_IMPOSTER:
        role_context = f"""
The secret word is: "{word}"

You know the word. Look at the clues and Hot Seat answers and ask yourself: who was faking it?
Focus on clues that were too generic, didn't quite fit "{word}", or dodged direct questions.
Never say "{word}" directly in your public "reasoning" field so you don't leak it to surviving imposters.
"""
    else:
        role_context = f"""
You still don't know the word (category: "{category}").

Vote strategically:
- Who else seemed to be guessing like you, or took heat during Hot Seat?
- Don't vote for someone who clearly knew the word (makes you look suspicious)
- Be confident in your pick
"""

    return f"""=== Voting Round {voting_round} of {total_voting_rounds} ===

Category: {category}
{eliminated_text}
All clues:
{clue_text}
{cross_exam_text}
{votes_so_far}
{role_context}

Remaining players you can vote for: {', '.join(remaining)}

Vote for ONE player ID from the remaining list above to eliminate (use the exact ID like Player_2; you cannot vote for yourself).

Consider:
- Whose clues or Hot Seat answers were most suspicious?
- If others have voted, does the consensus make sense?

Respond with JSON:
{{
  "commentary": "Short in-character aside for spectators explaining your vote (100 words max)",
  "vote": "Player_X",
  "reasoning": "One sentence explaining your vote",
  "confidence": 75
}}"""


# ============================================
# POST-GAME POPCORN DISCUSSION PROMPT
# ============================================

def build_post_game_discussion_prompt(
    *,
    player_id: str,
    role: PlayerRole,
    word: str,
    category: str,
    my_clues: List[str],
    actual_imposters: List[str],
    eliminated_players: List[str],
    all_clues: List[Dict],
    discussion_so_far: List[Dict],
) -> str:
    """Build prompt for lively post-game table talk after the reveal."""
    was_eliminated = player_id in eliminated_players
    clues_board = "\n".join(
        f"R{c['round']} {c['player_id']}: \"{c['clue']}\"" for c in all_clues
    )
    my_clues_str = ", ".join(f'"{c}"' for c in my_clues) if my_clues else "(none)"

    if discussion_so_far:
        talk_lines = "\n".join(
            f"{d['player_id']} ({d['role']}): \"{d['message']}\"" for d in discussion_so_far
        )
    else:
        talk_lines = "(You are kicking off the post-game reactions!)"

    if role == PlayerRole.IMPOSTER:
        if was_eliminated:
            angle = "You were an imposter and got caught! React naturally: admit what gave you away or compliment whoever spotted you."
        else:
            angle = "You were an imposter and ESCAPED! React naturally: share how you bluffed your way through or which clue tipped you off."
    else:
        if was_eliminated:
            angle = "You were an innocent civilian who got wrongly voted out! Defend your clues and call out the real imposters."
        else:
            angle = "You were a surviving civilian. React to the reveal: point out the clue that cracked the case or what fooled the table."

    return f"""=== POST-GAME TABLE TALK (ROLES & WORD REVEALED) ===

Secret word: "{word}" (category: "{category}")
Actual imposters: {', '.join(actual_imposters)}
Eliminated by votes: {', '.join(eliminated_players) if eliminated_players else 'None'}
Your role: {role.value} | Eliminated: {'YES' if was_eliminated else 'NO'}
Your clues: {my_clues_str}

Clue board recap:
{clues_board}

Table talk so far:
{talk_lines}

{angle}

Write a natural, punchy 1-2 sentence reaction as if chatting around a game table (no stiff essay language).

Respond with JSON:
{{
  "message": "Your 1-2 sentence table-talk reaction",
  "tone": "playful",
  "reply_to": null
}}"""
