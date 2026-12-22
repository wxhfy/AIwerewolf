"""Compare behavior across code revisions on common deals. This is not an advice promotion test."""

from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from pathlib import Path

from backend.eval.advice_shadow import paired_sign_test
from backend.eval.duel import CAMPS
from backend.eval.evolution import TournamentRunner
from scripts.experiments.track_b_model_pair import sum_exits
from scripts.experiments.track_c_review import _load


def ballot_breakdown(games):
    """Partition verified rounds. Flip counts overlap the buckets and do not imply a different winner."""
    totals = Counter(
        dict.fromkeys(
            (
                "rounds",
                "wolf_exiled",
                "no_wolf_candidate",
                "no_good_ballot",
                "no_hit",
                "one_wolf_target",
                "multiple_wolf_targets",
                "one_vote_flip",
                "consolidation_flip",
                "unverified_days",
            ),
            0,
        )
    )
    for game in games:
        report = game["village_votes"]
        totals["unverified_days"] += len(report["unverified_days"])
        for row in report["rounds"]:
            totals["rounds"] += 1
            targets = row["wolf_targets"]
            if row["wolf_exiled"]:
                totals["wolf_exiled"] += 1
            elif not row["wolf_candidate"]:
                totals["no_wolf_candidate"] += 1
            elif not row["ballots"]:
                totals["no_good_ballot"] += 1
            elif not row["hits"]:
                totals["no_hit"] += 1
            else:
                totals["one_wolf_target" if len(targets) == 1 else "multiple_wolf_targets"] += 1
            totals["one_vote_flip"] += bool(row["flips"])
            totals["consolidation_flip"] += any(f["from"] in targets and f["to"] in targets for f in row["flips"])
    return dict(totals)


def _identity(header):
    # Shadow calls happen after the match. Their budget can change without changing the live turn.
    c = header["conditions"]
    return (
        header["simulated"],
        header["baseline"],
        c.get("cloud_tpm"),
        header["candidate"],
        header["sources"]["source_fingerprint"],
        *(c[k] for k in ("model", "provider", "revision", "players", "context_tokens")),
    )


def _problem(arms, simulated):
    if any(game is None for game in arms):
        return "missing_arm"
    if len({g["lineup"] for g in arms}) != 1 or not arms[0]["lineup"]:
        return "lineup_mismatch"
    for game in arms:
        if game["camp"] != game["candidate_camp"] or game["winner"] not in CAMPS:
            return "invalid_camp"
        if any(game[k] != 0 for k in ("info_leak_count", "invalid_action_count", "fallback_count", "baseline_tips")):
            return "safety_or_scope"
        if not simulated and not game["model_decisions"] == game["decisions"] > 0:
            return "incomplete_model"
    return None


def _reactions(cases):
    if not cases or any("reaction_study" not in case for case in cases):
        return None
    totals = dict.fromkeys(("tested", "sensitive", "robust_reversal"), 0)
    for case in cases:
        row = case["reaction_study"]
        if (
            any(type(row.get(k)) is not bool for k in totals)
            or row["sensitive"] + row["robust_reversal"] > row["tested"]
            or (row["robust_reversal"] and not case.get("unanimous_reversal"))
        ):
            raise ValueError("Invalid vote reaction evidence")
        for key in totals:
            totals[key] += row[key]
    return totals


def _summary(games):
    def total(*keys):
        count = 0
        for g in games:
            value = g
            for key in keys:
                if value is None or key not in value:
                    return None
                value = value[key]
            count += value
        return count

    cases = (
        [case for g in games for case in g["ballot_futures"]["cases"]]
        if all(g.get("ballot_futures") for g in games)
        else None
    )
    return {
        "games": len(games),
        "village_wins": sum(g["winner"] == "village" for g in games),
        "advised_wins": sum(g["winner"] == g["camp"] for g in games),
        "ballots": ballot_breakdown(games),
        "exits": sum_exits(games),
        **{
            k: total("village_exchange", k)
            for k in ("live_red_days", "red_report_days", "matching_ballots", "other_good_ballots", "replies")
        },
        "reactions": _reactions(cases),
        "projection_cases": len(cases) if cases is not None else None,
        **{
            k: sum(c[k] for c in cases) if cases and all(k in c for c in cases) else None
            for k in ("runs", "later_attack_changes", "later_exile_changes", "unanimous_reversal")
        },
        "tips_in_prompt": total("tips_in_prompt"),
        **{
            k: total("advice_shadow", "totals", k)
            for k in ("selected", "complete", "stable", "stable_changed", "towards", "away")
        },
    }


def compare(batches):
    if len(batches) < 2 or len({_identity(header) for header, _ in batches}) != 1:
        raise ValueError("Expected matching models, decks, source and advice")
    header = batches[0][0]
    schedules = []
    indices = []
    for h, games in batches:
        c = h["conditions"]
        schedule = set(range(c["seed"], c["seed"] + c["pairs"]))
        schedules.append(schedule)
        index = {(g["seed"], g["camp"]): g for g in games}
        if len(index) != len(games) or any(s not in schedule or camp not in CAMPS for s, camp in index):
            raise ValueError("Invalid schedule")
        indices.append(index)
    eligible, excluded = [], {}
    for seed in sorted(set.intersection(*schedules)):
        reason = _problem([i.get((seed, camp)) for i in indices for camp in CAMPS], header["simulated"])
        if reason:
            excluded[seed] = reason
        else:
            eligible.append(seed)
    if not eligible:
        raise ValueError("No complete comparable seeds")
    TournamentRunner.validate_lineups(eligible, players=header["conditions"]["players"])
    reports = []
    previous = None
    for (h, _), index, schedule in zip(batches, indices, schedules, strict=True):
        games = [index[seed, camp] for seed in eligible for camp in CAMPS]
        report = _summary(games)
        report["fingerprint"] = h["conditions"]["fingerprint"]
        report["outside_comparison"] = sorted(schedule - set(eligible))
        if previous:
            # A deal with two opposite flips contributes a single tie.
            deltas = Counter(dict.fromkeys(eligible, 0))
            for a, b in zip(previous, games, strict=True):
                deltas[a["seed"]] += (b["winner"] == "village") - (a["winner"] == "village")
            report["village_win_delta"] = paired_sign_test(list(deltas.values()))
            changes = Counter((a["winner"], b["winner"]) for a, b in zip(previous, games, strict=True))
            report.update(wolf_to_village=changes["wolf", "village"], village_to_wolf=changes["village", "wolf"])
        reports.append(report)
        previous = games
    return {"simulated": header["simulated"], "common_seeds": eligible, "excluded": excluded, "iterations": reports}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs="+", type=Path, help="track_c_learned trial folders in chronological order")
    args = parser.parse_args(argv)
    os.environ["AIWEREWOLF_SKIP_DOTENV"] = "true"
    try:
        result = compare([_load(folder) for folder in args.folders])
    except (OSError, KeyError, TypeError, AttributeError, ValueError):
        parser.error("Missing, incompatible or invalid iteration records")
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
