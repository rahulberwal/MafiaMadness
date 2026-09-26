from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from simulation.roster import SIMULATION_ROSTER, VILLAGER_ROSTER, MAFIA_ROSTER, NEUTRAL_ROSTER, STARTING_CONFIGURATIONS
from simulation.simulator import ApiClient, GameSimulator, SimulationError, SimulationLogger

# Coverage is deliberate: the remainder of each setup is still randomly selected
# from the Stage 1 pool.  This prevents rare roles from being missed for dozens
# of games simply because random sampling never selected them.
PAIR_SCENARIOS = [
    ("witch", "doppelganger"),
    ("king", "suicide_bomber"),
    ("assassin", "joker_hunter"),
    ("brainwasher", "cop"),
    ("alcoholic", "king"),
    ("corruptor", "rogue"),
    ("granny", "sergeant"),
    ("undertaker", "witch"),
    ("lamb", "king"),
    ("cat", "hypnotist"),
    ("jester", "suicide_bomber"),
]

# Use larger setups for coverage so a game has a reasonable chance to reach Night.
COVERAGE_CONFIGS = (
    (5, 11), (6, 11), (6, 12), (7, 13), (7, 14), (8, 15),
)


def config_for(required: list[str], rng: random.Random) -> tuple[int, int]:
    mafia = sum(r in MAFIA_ROSTER for r in required)
    villagers = sum(r in VILLAGER_ROSTER for r in required)
    possible = [c for c in COVERAGE_CONFIGS if c[0] >= mafia and c[1] >= villagers]
    if not possible:
        raise ValueError(f"No Stage 1 coverage configuration can fit {required}")
    return rng.choice(possible)


def choose_required(remaining: set[str], game_index: int, rng: random.Random) -> list[str]:
    # Pair tests first; once those are covered, force one unseen role per game.
    if game_index <= len(PAIR_SCENARIOS):
        pair = list(PAIR_SCENARIOS[game_index - 1])
        if any(r in remaining for r in pair):
            return pair
    if remaining:
        return [rng.choice(sorted(remaining))]
    return []


def run_suite(args) -> int:
    rng = random.Random(args.seed)
    remaining = set(SIMULATION_ROSTER)
    selected_counts = Counter()
    action_counts = Counter()
    completed = 0
    failed = 0
    results = []
    suite_stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    suite_dir = Path(args.log_dir)
    suite_dir.mkdir(parents=True, exist_ok=True)
    suite_report = suite_dir / f"suite_{suite_stamp}_report.json"
    suite_log = suite_dir / f"suite_{suite_stamp}.log"

    def slog(msg: str):
        line = f"{datetime.now(timezone.utc).isoformat(timespec='milliseconds')} {msg}"
        print(line, flush=True)
        suite_log.open("a", encoding="utf-8").write(line + "\n")

    slog("=== MafiaMadness Stage 1 Coverage Suite Started ===")
    slog(f"games={args.games} seed={args.seed} max_steps={args.max_steps}")

    for index in range(1, args.games + 1):
        required = choose_required(remaining, index, rng)
        if required:
            configuration = config_for(required, rng)
            include_jester = True if "jester" in required else bool(rng.getrandbits(1))
        else:
            configuration = rng.choice(COVERAGE_CONFIGS)
            include_jester = bool(rng.getrandbits(1))

        slog(f"[GAME {index}/{args.games}] required={required or 'random'} config={configuration[0]}:{configuration[1]} jester={include_jester}")
        logger = SimulationLogger(suite_dir, game_id_hint=f"g{index:03d}")
        logger.write("=== Suite game started ===", event="suite_game_started", data={"suite_game": index, "required_roles": required, "configuration": configuration, "include_jester": include_jester})
        sim = GameSimulator(
            ApiClient(args.base_url),
            seed=rng.randrange(1, 2**31 - 1),
            verbose=not args.quiet,
            configuration=configuration,
            include_jester=include_jester,
            required_roles=required,
            logger=logger,
        )
        try:
            report = sim.run(max_steps=args.max_steps)
            completed += 1
            selected_counts.update(sim.selected_roles)
            action_counts.update(report.role_action_counts)
            remaining.difference_update(sim.selected_roles)
            result = {
                "game": index,
                "status": "COMPLETED",
                "room_code": report.room_code,
                "ratio": f"{sim.starting_mafia_count}:{sim.starting_villager_count}",
                "required_roles": required,
                "selected_roles": sim.selected_roles,
                "actions": report.actions,
                "role_action_counts": report.role_action_counts,
                "warnings": report.warnings,
            }
            results.append(result)
            logger.write_report(result)
            slog(f"[GAME {index}] COMPLETED room={report.room_code} actions={report.actions}")
        except Exception as exc:
            failed += 1
            result = {"game": index, "status": "FAILED", "required_roles": required, "error": str(exc), "error_type": type(exc).__name__}
            results.append(result)
            logger.write_report(result)
            slog(f"[GAME {index}] FAILED: {exc}")

        # Don't stop just because one game fails; the suite is intended to
        # identify isolated role/backend problems while preserving the evidence.
        if not remaining and index >= len(PAIR_SCENARIOS):
            # Continue to the requested game count as randomized regression games.
            pass

    coverage = {
        role: {
            "selected_in_games": selected_counts.get(role, 0),
            "actions_accepted": action_counts.get(role, 0),
            "selected": selected_counts.get(role, 0) > 0,
            "action_exercised": action_counts.get(role, 0) > 0,
        }
        for role in SIMULATION_ROSTER
    }
    summary = {
        "suite_started": suite_stamp,
        "games_requested": args.games,
        "games_completed": completed,
        "games_failed": failed,
        "remaining_unselected_roles": sorted(remaining),
        "coverage": coverage,
        "results": results,
    }
    suite_report.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    slog("=== SUITE SUMMARY ===")
    slog(f"completed={completed} failed={failed} unselected_roles={sorted(remaining)}")
    for role in SIMULATION_ROSTER:
        c = coverage[role]
        slog(f"{role:18s} selected={c['selected_in_games']:3d} actions={c['actions_accepted']:3d}")
    slog(f"Suite report: {suite_report}")
    return 1 if failed and args.fail_on_error else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the MafiaMadness Stage 1 simulation suite.")
    parser.add_argument("--mode", choices=("random", "scenarios"), default="random", help="random = existing Stage 1 coverage suite; scenarios = deterministic rule-interaction matrix")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--games", type=int, default=30)
    parser.add_argument("--seed", type=int, default=20260924)
    parser.add_argument("--max-steps", type=int, default=150)
    parser.add_argument("--log-dir", default="simulation/logs")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--fail-on-error", action="store_true")
    parser.add_argument("--limit", type=int, default=0, help="Scenario mode only: run first N generated scenarios; 0 = all")
    args = parser.parse_args()
    if args.mode == "scenarios":
        from simulation.scenario_suite import run_scenarios
        return run_scenarios(args)
    return run_suite(args)


if __name__ == "__main__":
    raise SystemExit(main())
