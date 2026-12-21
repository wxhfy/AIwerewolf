"""Offline recommendation from two independent track_c_learned folders. No model access or deployment."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from scripts.experiments import track_b_model_pair as paired
from scripts.experiments.track_c_duel import _digest


def _load(folder):
    header = paired._read(folder / "manifest.json")
    run_id = _digest(header)
    cond = header["conditions"]
    if type(cond["pairs"]) is not int or not 1 <= cond["pairs"] <= 10 or type(cond["seed"]) is not int:
        raise ValueError("Invalid evaluation schedule")
    games = []
    for seed, camp in paired._schedule(cond):
        path = folder / f"{seed}-{camp}.json"
        if path.exists():
            games.append(paired._resume(path, run_id, seed, camp))
    return header, games


def review(trial, holdout=None, *, diagnostics=False):
    from backend.eval.advice_promotion import assess

    return assess(_load(trial), _load(holdout) if holdout else None, diagnostics=diagnostics)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trial", type=Path, required=True)
    parser.add_argument("--holdout", type=Path)
    parser.add_argument(
        "--diagnostics", action="store_true", help="Report paired evidence subsets without changing the verdict"
    )
    args = parser.parse_args(argv)
    os.environ["AIWEREWOLF_SKIP_DOTENV"] = "true"
    try:
        result = review(args.trial, args.holdout, diagnostics=args.diagnostics)
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        parser.error("Invalid evidence or incompatible trial directories")
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
