#!/usr/bin/env python3
"""
CLI Interface for AI Imposter Game Simulation.

Usage:
    python cli_game.py --word beach --category nature --players 6 --imposters 2 --rounds 3
"""

import argparse
import asyncio
import logging
from pathlib import Path
import sys
from typing import Optional

from dotenv import load_dotenv

# Ensure ai_game_simulation directory is importable as root for `src.*`
repo_dir = Path(__file__).parent
if str(repo_dir) not in sys.path:
    sys.path.insert(0, str(repo_dir))

from src.ai.decisions import GeminiDecisionsClient  # noqa: E402
from src.ai.openrouter_sdk import AVAILABLE_MODELS, OpenRouterSDKClient  # noqa: E402
from src.game_engine.engine import GameConfig, GameEngine  # noqa: E402
from src.utils.cli_display import print_game_setup, print_results as display_final_results  # noqa: E402

logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


async def run_cli_game(
    word: str,
    category: str,
    num_players: int = 6,
    num_imposters: int = 2,
    num_rounds: int = 3,
    num_voting_rounds: Optional[int] = None,
    models: Optional[str] = None,
    enable_system1: bool = True,
) -> None:
    """Run a complete game from the CLI and print results."""
    if models:
        model_list = [m.strip() for m in models.split(",") if m.strip()]
        if len(model_list) != num_players:
            print(f"Error: Model count ({len(model_list)}) must match players ({num_players})")
            return

        model_dist: dict[str, int] = {}
        for m in model_list:
            model_dist[m] = model_dist.get(m, 0) + 1

        config = GameConfig(
            word=word,
            category=category,
            num_players=num_players,
            num_imposters=num_imposters,
            num_rounds=num_rounds,
            num_voting_rounds=num_voting_rounds,
            model_strategy="mixed",
            model_distribution=model_dist,
            enable_system1=enable_system1,
        )
        models_used = model_dist
    else:
        config = GameConfig(
            word=word,
            category=category,
            num_players=num_players,
            num_imposters=num_imposters,
            num_rounds=num_rounds,
            num_voting_rounds=num_voting_rounds,
            model_strategy="single",
            default_model="gemini-3",
            enable_system1=enable_system1,
        )
        models_used = {"gemini-3": num_players}

    print_game_setup(config, models_used)

    client = OpenRouterSDKClient()
    decisions_client = GeminiDecisionsClient() if enable_system1 else None
    engine = GameEngine(
        config,
        client,
        visual_mode=True,
        decisions_client=decisions_client,
    )

    try:
        result = await engine.run_game()
        display_final_results(result, pause_time=2.0)
        if result.system1_summary:
            s1 = result.system1_summary
            print("\n⚡ SYSTEM 1 (Gemini Decisions API) SHOWDOWN:")
            print(
                f"   Model: {s1['model']} | Avg latency: {s1['avg_latency_ms']}ms "
                f"(vs System 2 {s1['system2_avg_latency_ms']}ms) | "
                f"Output tokens: {s1['total_output_tokens']}"
            )
            print(
                f"   Top suspects: {s1['top_suspects']} | "
                f"System 1 accuracy: {s1['detection_accuracy'] * 100:.0f}%"
            )
    except KeyboardInterrupt:
        print("\n\n⏸️  Game interrupted by user")
        sys.exit(0)
    except Exception as exc:
        logger.error("Game error: %s", exc, exc_info=True)
        sys.exit(1)
    finally:
        await client.aclose()
        if decisions_client is not None:
            await decisions_client.aclose()


def main() -> None:
    load_dotenv(Path(__file__).parent / ".env")

    available_keys = ", ".join(sorted(AVAILABLE_MODELS.keys()))
    parser = argparse.ArgumentParser(
        description="Run AI-powered imposter game",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--word", required=True, help="Secret word")
    parser.add_argument("--category", required=True, help="Word category")
    parser.add_argument("--players", type=int, default=6, help="Number of players (4-18)")
    parser.add_argument("--imposters", type=int, default=2, help="Number of imposters")
    parser.add_argument("--rounds", type=int, default=3, help="Number of clue rounds")
    parser.add_argument(
        "--voting-rounds",
        type=int,
        default=None,
        help="Number of voting rounds (default: min(2, imposters), max: imposters)",
    )
    parser.add_argument(
        "--models",
        help=f"Comma-separated model keys matching player count. Available: {available_keys}",
    )
    parser.add_argument(
        "--no-system1",
        action="store_true",
        help="Disable Gemini Decisions API (System 1) referee and suspicion radar",
    )

    args = parser.parse_args()

    if args.imposters >= args.players or args.imposters < 1:
        print("Error: Imposters must be at least 1 and less than total players")
        sys.exit(1)

    asyncio.run(
        run_cli_game(
            word=args.word,
            category=args.category,
            num_players=args.players,
            num_imposters=args.imposters,
            num_rounds=args.rounds,
            num_voting_rounds=args.voting_rounds,
            models=args.models,
            enable_system1=not args.no_system1,
        )
    )


if __name__ == "__main__":
    main()
