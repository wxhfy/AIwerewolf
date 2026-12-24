"""Offline, pre-split predictive check. Never loads user agents or calls an LLM."""

import argparse
import json
from collections import Counter

from scripts.experiments.studio_arena import Scenario
from scripts.experiments.studio_arena import Tournament
from scripts.experiments.studio_arena import leaderboard
from scripts.experiments.studio_arena import runner
from scripts.experiments.studio_arena import schedule


def validate(start, groups, players):
    if not 1 <= groups <= 100 or start < 0 or start + 10 * groups > 10**9:
        raise ValueError("Expected 1–100 complete groups within the seed range")
    counts = {
        name: Counter(wins=0, losses=0, ties=0, abstained=0)
        for name in ("persuade", "mislead", "coordinate", "plan", "always_v6", "always_v7")
    }
    completed = 0
    with runner(True) as run:
        for seed in range(start, start + 10 * groups, 10):
            scenario = Scenario(name="留出验证", seeds=list(range(seed, seed + 10)), players=players)
            task = Tournament(scenario=scenario, names=["v6", "v7"])
            games = [run({**job, "modules": {}, "revisions": {}}, False) for job in schedule(task)]
            report = leaderboard(task, games)
            if report["eligible"] != 20:
                continue
            completed += 1
            for key, total in counts.items():
                if key.startswith("always_"):
                    pick = key.removeprefix("always_")
                    for s in scenario.seeds[5:]:
                        wins = sum(g["teams"][g["winner"]] == pick for g in games if g["seed"] == s)
                        total[("losses", "ties", "wins")[wins]] += 1
                    continue
                check = report["skills"]["validation"].get(key)
                if not check:
                    total["abstained"] += 5
                else:
                    total.update({k: check[k] for k in ("wins", "losses", "ties")})
    return {
        "first_seed": start,
        "players": players,
        "groups": groups,
        "complete_groups": completed,
        "holdout_seeds": completed * 5,
        "metrics": counts,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=int, default=7000)
    parser.add_argument("--groups", type=int, default=1)
    parser.add_argument("--players", type=int, choices=(7, 9, 12), default=12)
    args = parser.parse_args()
    print(json.dumps(validate(args.start, args.groups, args.players), indent=2))


if __name__ == "__main__":
    main()
