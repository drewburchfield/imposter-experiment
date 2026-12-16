"""
Google Gemini Decisions API (gemini-decision-1) client.

Showcases a "System 1" model (fast, reflexive, closed-set evaluation with zero
output tokens and calibrated probabilities) alongside the "System 2" generative
LLM players in The Imposter Experiment.

In a single forward pass per clue (~150-250ms, 0 output tokens), it evaluates:
1. Semantic giveaway check (`noul`) — catches direct synonyms/giveaways without
   brittle substring rules.
2. Clue craft rubric (`score`) — rates how well the clue balances truth and
   ambiguity on a 5-level scale.
3. Live Suspicion Radar (`noul` per player + `choice` top suspect) — computes
   calibrated P(imposter | clues so far) across all players who have spoken,
   seeing only the secret word and public clues (never hidden roles).
"""

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

DEFAULT_DECISIONS_MODEL = "gemini-decision-1"

CLUE_QUALITY_RUBRIC = [
    "Unrelated, off-topic, or nonsensical for the secret word (strong imposter tell).",
    "Too vague or generic; repeats the category or fits almost anything in the category.",
    "Too direct or obvious; narrows the secret word down too quickly for imposters.",
    "Solid association that genuinely connects to the secret word with decent subtlety.",
    "Ideal clue: genuinely true about the secret word yet plausibly fits many unrelated concepts.",
]

CLUE_QUALITY_LABELS = [
    "Off-target",
    "Too vague",
    "Too obvious",
    "Solid",
    "Ideal sweet spot",
]


@dataclass
class System1ClueEvaluation:
    """Structured result from a single gemini-decision-1 forward pass."""
    model: str
    round_num: int
    player_id: str
    clue: str
    # Semantic giveaway check (noul)
    giveaway_probability: float
    giveaway_confidence: float
    is_giveaway: bool
    # Clue craft rubric (score 0..4)
    clue_quality_score: float
    clue_quality_label: str
    clue_quality_confidence: float
    # Calibrated per-player imposter probabilities (noul) + top suspect (choice)
    suspicion_scores: Dict[str, float] = field(default_factory=dict)
    top_suspect: Optional[str] = None
    top_suspect_probability: Optional[float] = None
    top_suspect_distribution: Dict[str, float] = field(default_factory=dict)
    # System 1 performance telemetry
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    questions_evaluated: int = 0

    def to_event_dict(self) -> Dict[str, Any]:
        """Serialize to SSE event payload."""
        return {
            "type": "system1_analysis",
            "model": self.model,
            "round": self.round_num,
            "player_id": self.player_id,
            "clue": self.clue,
            "giveaway_probability": round(self.giveaway_probability, 3),
            "giveaway_confidence": round(self.giveaway_confidence, 3),
            "is_giveaway": self.is_giveaway,
            "clue_quality_score": round(self.clue_quality_score, 2),
            "clue_quality_max": len(CLUE_QUALITY_RUBRIC) - 1,
            "clue_quality_label": self.clue_quality_label,
            "clue_quality_confidence": round(self.clue_quality_confidence, 3),
            "suspicion_scores": {
                pid: round(prob, 3) for pid, prob in self.suspicion_scores.items()
            },
            "top_suspect": self.top_suspect,
            "top_suspect_probability": (
                round(self.top_suspect_probability, 3)
                if self.top_suspect_probability is not None
                else None
            ),
            "top_suspect_distribution": {
                pid: round(prob, 3) for pid, prob in self.top_suspect_distribution.items()
            },
            "latency_ms": self.latency_ms,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "questions_evaluated": self.questions_evaluated,
        }


class GeminiDecisionsClient:
    """
    Async wrapper around Google's Gemini Decisions API (gemini-decision-1).

    Gracefully reports `enabled = False` when GEMINI_API_KEY is unset or the
    SDK is unavailable, so the core game continues running without interruption.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = DEFAULT_DECISIONS_MODEL,
        timeout: float = 10.0,
        giveaway_threshold: float = 0.85,
    ):
        self.api_key = api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        self.model = model
        self.timeout = timeout
        self.giveaway_threshold = giveaway_threshold
        self._client = None

        if self.api_key:
            try:
                from google import genai
                self._client = genai.Client(
                    api_key=self.api_key,
                    http_options={"api_version": "v1beta"},
                )
                logger.info(
                    "Gemini Decisions API client initialized (model=%s, System 1 enabled)",
                    self.model,
                )
            except Exception as exc:
                logger.warning("Failed to initialize google-genai client: %s", exc)
                self._client = None
        else:
            logger.info("GEMINI_API_KEY not set; System 1 Gemini Decisions referee disabled")

    @property
    def enabled(self) -> bool:
        return self._client is not None

    async def evaluate_clue_and_board(
        self,
        *,
        secret_word: str,
        category: str,
        num_imposters: int,
        round_num: int,
        player_id: str,
        clue: str,
        all_clues: List[Dict[str, Any]],
        active_players: List[str],
    ) -> Optional[System1ClueEvaluation]:
        """
        Evaluate a newly submitted clue and update calibrated suspicion scores
        for every player who has spoken, in ONE zero-output-token API call.

        Returns None if the client is disabled or the API call fails.
        """
        if not self.enabled:
            return None

        # Build shared context once (prefilled once for all parallel questions)
        clues_by_player: Dict[str, List[str]] = {}
        board_lines: List[str] = []
        for entry in all_clues:
            pid = entry["player_id"]
            c_word = entry["clue"]
            clues_by_player.setdefault(pid, []).append(c_word)
            board_lines.append(f"Round {entry['round']} - {pid}: \"{c_word}\"")

        # Include the new clue if not already appended to all_clues
        already_present = (
            all_clues
            and all_clues[-1]["player_id"] == player_id
            and all_clues[-1]["round"] == round_num
            and all_clues[-1]["clue"] == clue
        )
        if not already_present:
            clues_by_player.setdefault(player_id, []).append(clue)
            board_lines.append(f"Round {round_num} - {player_id}: \"{clue}\"")

        board_text = "\n".join(board_lines) if board_lines else "(no clues yet)"
        shared_input = (
            f"Game: The Imposter Mystery (social deduction word game)\n"
            f"Secret word: \"{secret_word}\"\n"
            f"Category: \"{category}\"\n"
            f"Total imposters hidden at table: {num_imposters}\n"
            f"Active players: {', '.join(active_players)}\n\n"
            f"Public clue board so far:\n{board_text}\n\n"
            f"Latest clue under review (Round {round_num}): {player_id} said \"{clue}\"."
        )

        # Build parallel closed-set questions covering all 3 Decisions API primitives
        questions: Dict[str, Dict[str, Any]] = {
            "is_giveaway": {
                "type": "noul",
                "instructions": (
                    f"Is {player_id}'s latest clue \"{clue}\" a direct synonym, "
                    f"plural/inflection, or blatant giveaway that essentially names "
                    f"the secret word \"{secret_word}\" outright?"
                ),
                "criteria": {
                    "true_description": (
                        "The clue is a direct synonym, morphological variant, or "
                        "immediately defines the secret word with almost no ambiguity."
                    ),
                    "false_description": (
                        "The clue is an indirect association, related context, or "
                        "ambiguous word that does not directly name the secret word."
                    ),
                },
            },
            "clue_quality": {
                "type": "score",
                "instructions": (
                    f"Rate the strategic craft of {player_id}'s latest clue \"{clue}\" "
                    f"for the secret word \"{secret_word}\" in category \"{category}\"."
                ),
                "criteria": CLUE_QUALITY_RUBRIC,
            },
        }

        # Add calibrated per-player imposter suspicion (`noul`) for every player who has spoken
        spoken_players = [pid for pid in active_players if pid in clues_by_player]
        for pid in spoken_players:
            player_clues_str = ", ".join(f'"{c}"' for c in clues_by_player[pid])
            questions[f"suspect_{pid}"] = {
                "type": "noul",
                "instructions": (
                    f"Based solely on the clues on the board ({pid} gave: {player_clues_str}) "
                    f"versus the secret word \"{secret_word}\", is {pid} likely an imposter "
                    f"who does NOT know the secret word?"
                ),
                "criteria": {
                    "true_description": (
                        "Clues feel generic to the category, off-target for the secret word, "
                        "or like cautious echoing/guessing without knowing the word."
                    ),
                    "false_description": (
                        "Clues show genuine, natural knowledge of the secret word."
                    ),
                },
            }

        # Add single-select `choice` question when at least 2 players have spoken
        if len(spoken_players) >= 2:
            questions["top_suspect"] = {
                "type": "choice",
                "instructions": (
                    f"Which single player on the board is MOST likely to be an imposter "
                    f"who does not know the secret word \"{secret_word}\"?"
                ),
                "criteria": {
                    pid: (
                        f"{pid} — clues so far: "
                        + ", ".join(f'"{c}"' for c in clues_by_player[pid])
                    )
                    for pid in spoken_players
                },
            }

        start = time.perf_counter()
        try:
            response = await self._client.aio.decisions.create(
                model=self.model,
                input=shared_input,
                questions=questions,
                timeout=self.timeout,
            )
        except Exception as exc:
            logger.warning("Gemini Decisions API call failed (continuing without System 1): %s", exc)
            return None

        latency_ms = int((time.perf_counter() - start) * 1000)
        try:
            answers = getattr(response, "answers", None) or {}
            if not isinstance(answers, dict) or not answers:
                logger.warning("Gemini Decisions API returned empty answers; skipping evaluation")
                return None

            giveaway_ans = answers.get("is_giveaway")
            quality_ans = answers.get("clue_quality")
            if giveaway_ans is None and quality_ans is None and not any(
                f"suspect_{pid}" in answers for pid in spoken_players
            ):
                logger.warning("Gemini Decisions API response missing expected answer keys; skipping")
                return None

            giveaway_prob = float(getattr(giveaway_ans, "noul", 0.0)) if giveaway_ans is not None else 0.0
            giveaway_conf = float(getattr(giveaway_ans, "confidence", 0.0)) if giveaway_ans is not None else 0.0

            quality_score = float(getattr(quality_ans, "score", 2.0)) if quality_ans is not None else 2.0
            quality_conf = float(getattr(quality_ans, "confidence", 0.0)) if quality_ans is not None else 0.0
            quality_idx = max(0, min(len(CLUE_QUALITY_LABELS) - 1, round(quality_score)))
            quality_label = CLUE_QUALITY_LABELS[quality_idx]

            suspicion_scores: Dict[str, float] = {}
            for pid in spoken_players:
                ans = answers.get(f"suspect_{pid}")
                if ans is not None and getattr(ans, "noul", None) is not None:
                    suspicion_scores[pid] = float(ans.noul)

            top_suspect: Optional[str] = None
            top_suspect_prob: Optional[float] = None
            top_suspect_dist: Dict[str, float] = {}
            top_ans = answers.get("top_suspect")
            if top_ans is not None and getattr(top_ans, "choice", None) is not None:
                top_suspect = str(top_ans.choice)
                top_suspect_prob = float(getattr(top_ans, "confidence", 0.0) or 0.0)
                raw_probs = getattr(top_ans, "probabilities", None) or {}
                top_suspect_dist = {str(k): float(v) for k, v in raw_probs.items() if v is not None}
            elif suspicion_scores:
                top_suspect = max(suspicion_scores, key=suspicion_scores.get)
                top_suspect_prob = suspicion_scores[top_suspect]

            usage = getattr(response, "usage", None)
            input_tokens = int(getattr(usage, "total_input_tokens", 0) or 0) if usage else 0
            output_tokens = int(getattr(usage, "total_output_tokens", 0) or 0) if usage else 0
        except Exception as exc:
            logger.warning("Failed to parse Gemini Decisions API response (skipping): %s", exc)
            return None

        evaluation = System1ClueEvaluation(
            model=self.model,
            round_num=round_num,
            player_id=player_id,
            clue=clue,
            giveaway_probability=giveaway_prob,
            giveaway_confidence=giveaway_conf,
            is_giveaway=giveaway_prob >= self.giveaway_threshold,
            clue_quality_score=quality_score,
            clue_quality_label=quality_label,
            clue_quality_confidence=quality_conf,
            suspicion_scores=suspicion_scores,
            top_suspect=top_suspect,
            top_suspect_probability=top_suspect_prob,
            top_suspect_distribution=top_suspect_dist,
            latency_ms=latency_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            questions_evaluated=len(questions),
        )

        logger.info(
            "⚡ System 1 (%s): %dms | %d questions | %d in / %d out tokens | "
            "quality=%.2f (%s) | top_suspect=%s (%.0f%%)",
            self.model,
            latency_ms,
            len(questions),
            input_tokens,
            output_tokens,
            quality_score,
            quality_label,
            top_suspect,
            (top_suspect_prob or 0.0) * 100,
        )
        return evaluation

    async def aclose(self) -> None:
        """Close underlying async HTTP resources if exposed by the SDK."""
        if self._client is not None:
            try:
                aio_client = getattr(self._client, "aio", None)
                if aio_client is not None and hasattr(aio_client, "aclose"):
                    await aio_client.aclose()
            except Exception as exc:
                logger.debug("Error closing Gemini Decisions client: %s", exc)
