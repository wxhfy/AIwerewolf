"""Offline analytic controls for the paired decision benchmark. No model calls."""

import argparse
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean

from backend.eval.decision_benchmark import build_suite


def study(seeds, pairs, *, balanced=False):
    """Group before averaging. Fixed outputs may see both keys only for the oracle bound."""
    seeds = list(seeds)
    if not seeds or len(seeds) != len(set(seeds)):
        raise ValueError("Expected distinct nonempty seeds")
    metrics = defaultdict(lambda: defaultdict(list))
    prior = []
    lower = []
    for seed, rotation in [(s, r) for s in seeds for r in range(3 if balanced else 1)]:
        groups = defaultdict(list)
        for c in build_suite(seed, pairs, rotation=rotation):
            groups[c.kind, c.pair].append(c)
        for (kind, _), (a, b) in groups.items():
            if kind == "belief":
                if rotation:
                    continue
                prior.extend((p - 3 / 7) ** 2 for p in [a.answer, b.answer])
                lower.append(((a.answer - b.answer) / 2) ** 2)
                continue
            mode = "switch" if a.answer != b.answer else "hold"
            # On a switch pair either optimal seat gives one hit. Choose the
            # lower-regret one to break that tie, without sacrificing accuracy.
            best = max((a.answer, b.answer), key=lambda x: a.values[x - 1] + b.values[x - 1])
            for name, choice in [
                ("fixed_1", 1),
                ("fixed_2", 2),
                ("fixed_3", 3),
                ("constant_within_pair", best),
                ("exact", None),
            ]:
                m = metrics[name]
                m[mode].append(int(choice is None or a.answer == b.answer == choice))
                for c in [a, b]:
                    m["accuracy"].append(int(choice is None or choice == c.answer))
                    m["loss_pp"].append(max(c.values) - c.values[(choice or c.answer) - 1])
            m = metrics["uniform"]
            m[mode].append(1 / 9)
            for c in [a, b]:
                m["accuracy"].append(1 / 3)
                m["loss_pp"].append(max(c.values) - mean(c.values))
    return {
        "seeds": seeds,
        "pairs_per_family_per_seed": pairs,
        "vote_items": len(metrics["exact"]["accuracy"]),
        "unique_vote_items": len(prior),
        "balanced": balanced,
        "policies": {k: {metric: mean(values) for metric, values in v.items()} for k, v in metrics.items()},
        "prior_mse": mean(prior),
        "min_pair_mse": mean(lower),
    }


def rotation_check(records):
    """Undo candidate renamings before checking if the same decision was made."""
    from scripts.experiments.decision_benchmark import compare

    by_rotation = {}
    for record in records:
        checked = compare([record])[0]
        key = checked["conditions"].get("rotation", 0)
        if key in by_rotation:
            raise ValueError("Repeated rotation")
        by_rotation[key] = checked
    if set(by_rotation) != {0, 1, 2}:
        raise ValueError("Need all three rotations")
    ref = by_rotation[0]
    seed = ref["conditions"]["seed"]
    pairs = ref["conditions"]["pairs"]
    for r in records:
        if (
            r["conditions"]["version"] != ref["conditions"]["version"]
            or any(r[field] != ref[field] for field in ("model", "provider", "simulated"))
            or (
                r["conditions"]["seed"],
                r["conditions"]["pairs"],
            )
            != (seed, pairs)
        ):
            raise ValueError("Mismatched runs")
    complete = consistent = all_correct = 0
    for i, c in enumerate(build_suite(seed, pairs, conflict=ref["conditions"]["version"] == 2)):
        if c.kind != "vote":
            continue
        values = [by_rotation[k]["rows"][i]["value"] for k in range(3)]
        if None in values:
            continue
        complete += 1
        original = {(x - 1 - k) % 3 + 1 for k, x in enumerate(values)}
        consistent += int(len(original) == 1)
        all_correct += int(original == {c.answer})
    return {
        "model": ref["model"],
        "simulated": ref["simulated"],
        "seed": seed,
        "vote_items": 2 * pairs,
        "complete": complete,
        "consistent": consistent,
        "all_correct": all_correct,
        "accuracy": sum(r["score"]["vote_correct"] for r in by_rotation.values()) / (6 * pairs),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=101)
    parser.add_argument("--seeds", type=int, default=20)
    parser.add_argument("--pairs", type=int, default=10)
    parser.add_argument("--balanced", action="store_true")
    parser.add_argument("--check", type=Path, nargs=3)
    args = parser.parse_args()
    if args.check:
        print(json.dumps(rotation_check([json.loads(p.read_text(encoding="utf8")) for p in args.check]), indent=2))
        return
    print(json.dumps(study(range(args.seed, args.seed + args.seeds), args.pairs, balanced=args.balanced), indent=2))


if __name__ == "__main__":
    main()
