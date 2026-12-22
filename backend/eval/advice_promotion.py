"""Read-only recommendations for frozen advice. Each observation is a mirrored seed, never a seat or simulation."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections import defaultdict
from statistics import fmean

from backend.engine.game import WerewolfGame
from backend.engine.rules import build_players
from backend.engine.rules import get_role_configuration
from backend.eval.advice_shadow import checked_shadow_counts
from backend.eval.advice_shadow import evidence_count as _count
from backend.eval.advice_shadow import paired_sign_test
from backend.eval.dialogue_summary import DISCUSSION_PHASES
from backend.eval.duel import BASELINE
from backend.eval.duel import CAMPS
from backend.eval.duel import direct_summary
from backend.eval.duel import verdict
from backend.eval.evolution import TournamentRunner
from backend.eval.review import MetricsCalculator

_ENDINGS = {
    "all_wolves_dead": "village",
    "all_villagers_dead": "wolf",
    "all_gods_dead": "wolf",
    "wolves_reached_parity": "wolf",
}
_VOTES = ("kept_pledge", "checked_vote", "vote_change")
_HASH = r"[0-9a-f]{64}"
_INCOMPLETE = {
    "simulation",
    "missing_arms",
    "insufficient_pairs",
    "missing_role_scores",
    "unverified_model",
    "unverified_sources",
    "missing_delivery",
    "missing_shadow",
    "unverified_shadow",
    "unsafe_game",
}


def role_scores(state):
    """Score the same roster including early deaths, without persisting seat identities or private evidence."""
    scores = MetricsCalculator().compute(state)
    roles = defaultdict(list)
    for score in scores.player_scores:
        roles[score.role].append(score)
    return {
        "score_version": scores.metadata["score_version"],
        "role_scores": {
            role: {
                "players": len(rows),
                "task": round(100 * fmean(row.role_task_score for row in rows), 6),
                "process": round(fmean(row.process_score for row in rows), 6),
            }
            for role, rows in roles.items()
        },
    }


def _valid_receipt(receipt, expected, *, shadow):
    if not receipt:
        return False
    requests = _count(receipt, "requests")
    if receipt.get("unconfirmed") != 0 or receipt.get("completed") != requests or receipt.get("errors") != {}:
        return False
    if shadow:
        return requests == expected and receipt.get("truncated") == 0
    stages = receipt.get("by_stage", [])
    count = receipt.get("decision_requests", 0)
    # A witch can commit two decisions for one request.
    return (
        type(count) is int
        and count > 0
        and count <= expected <= count + 1
        and sum(_count(r, "completed") for r in stages) == requests
        and sum(r["completed"] for r in stages if r.get("stage") == "initial") == count
        and all(receipt.get(k) == 0 for k in ("missing_receipts", "unmatched_receipts", "unattributed_completed"))
    )


def _replay_issues(shadow):
    """Return fixed labels only. Checkpoint keys may contain arbitrary text."""
    reasons = {"repair", "speech_rewrite", "truncated", "prompt_mismatch", "missing", "policy_overridden", "unverified"}
    issues = shadow.get("issues_by_arm") or {}
    for arm in ("shown", "hidden", "repeat"):
        for reason in issues.get(arm, {}):
            yield f"{arm}_{reason if reason in reasons else 'issue'}"


def _shadow(game, conditions, gaps, roster, details):
    shadow = game.get("advice_shadow")
    if not shadow:
        gaps.add("missing_shadow")
        return Counter(), Counter()
    totals = checked_shadow_counts(shadow["totals"])
    eligible_roles = {p.role.value for p in roster if p.alignment.value == game["camp"]}
    if set(shadow["by_role"]) - eligible_roles:
        raise ValueError("Replay attributed to a player outside the candidate camp")
    for dimension in ("by_role", "by_check"):
        sums = Counter()
        for key, row in shadow[dimension].items():
            counts = checked_shadow_counts(row)
            if dimension == "by_check" and (
                key not in (*_VOTES, "pack_consensus", "direct_reply", "fresh_divine")
                or counts["directional"] != (0 if key == "vote_change" else counts["stable"])
            ):
                raise ValueError("Invalid advice direction")
            if dimension == "by_check" and key != "vote_change":
                # Stable changes in direction also need the live arm to have executed that behaviour.
                seen = game.get("advice_alignment", {}).get(key, {}).get("prompted")
                if not seen or (
                    counts["opportunities"] > _count(seen, "eligible")
                    or counts["towards"] > _count(seen, "aligned")
                    or counts["away"] > _count(seen, "contrary")
                    or seen["eligible"] != seen["aligned"] + seen["contrary"]
                ):
                    details.add("alignment_mismatch")
            sums.update(counts)
        if sums != totals:
            raise ValueError("Shadow counts disagree with breakdown")
    checks = shadow["by_check"]
    if (
        game["camp"] == "wolf"
        and ("checked_vote" in checks or "fresh_divine" in checks)
        or game["camp"] == "village"
        and ("kept_pledge" in checks or "pack_consensus" in checks)
    ):
        raise ValueError("Advice check attributed to the wrong camp")
    phases = game.get("prompted_decisions_by_phase", {})
    for keys, windows in (
        (_VOTES, ("DAY_VOTE",)),
        (("direct_reply",), DISCUSSION_PHASES),
        (("pack_consensus",), ("NIGHT_WOLF_ACTION",)),
        (("fresh_divine",), ("NIGHT_SEER_ACTION",)),
    ):
        if sum(checks.get(k, {}).get("opportunities", 0) for k in keys) > sum(phases.get(k, 0) for k in windows):
            details.add("phase_mismatch")
    if totals["selected"] != min(totals["opportunities"], conditions["shadow_decisions"]):
        raise ValueError("Shadow selection disagrees with experiment budget")
    if totals["opportunities"] > game["tips_in_prompt"]:
        details.add("delivery_mismatch")
    if totals["calls"] != 3 * totals["selected"] or totals["selected"] != totals["complete"]:
        details.add("incomplete_replays")
    if shadow.get("arm_issues") or shadow.get("issues_by_arm"):
        details.update(set(_replay_issues(shadow)) or {"replay_issue"})
    for reason in ("unverified", "missing", "prompt_mismatch"):
        if shadow.get("excluded", {}).get(reason):
            details.add(f"original_{reason}")
    if conditions["provider"] == "siliconflow" and not _valid_receipt(
        shadow.get("cloud_calls"), totals["calls"], shadow=True
    ):
        details.add("replay_receipt")
    if details:
        gaps.add("unverified_shadow")
    future = shadow.get("vote_futures")
    if not future:
        gaps.add("missing_vote_futures")
        return totals, Counter()
    counts = Counter(
        {
            key: _count(future, key)
            for key in (
                "cases",
                "runs",
                "favored_advice",
                "favored_control",
                "same_winner",
                "unverified",
                "changed_exile",
                "later_attack_changes",
            )
        }
    )
    for field in ("stable_favored_advice", "stable_favored_control"):
        # Old projections only counted individual runs. Don't infer unanimous reversals from a sum.
        if field in future:
            counts[field] = _count(future, field)
        elif counts["cases"]:
            gaps.add("missing_stable_futures")
    changed_votes = sum(shadow["by_check"].get(k, {}).get("stable_changed", 0) for k in _VOTES)
    if (
        counts["cases"] + counts["unverified"] != changed_votes
        or counts["runs"] != 3 * counts["cases"]
        or counts["favored_advice"] < 3 * counts["stable_favored_advice"]
        or counts["favored_control"] < 3 * counts["stable_favored_control"]
        or counts["runs"] != counts["favored_advice"] + counts["favored_control"] + counts["same_winner"]
        or max(counts["changed_exile"], counts["later_attack_changes"]) > counts["runs"]
    ):
        raise ValueError("Inconsistent local vote projections")
    # Older checkpoints only store marginals per game. Bound the intersection here:
    # never combine an unchallenged reversal with counterplay from a different ballot.
    if "reaction_tested" in future or "reaction_sensitive" in future:
        tested = counts["reaction_tested"] = _count(future, "reaction_tested")
        sensitive = counts["reaction_sensitive"] = _count(future, "reaction_sensitive")
        if not sensitive <= tested <= counts["cases"]:
            raise ValueError("Inconsistent counterplay counts")
        unchanged = tested - sensitive
        counts["robust_advice_min"] = max(0, counts["stable_favored_advice"] + unchanged - counts["cases"])
        counts["robust_control_max"] = min(counts["stable_favored_control"], unchanged)
    elif counts["cases"]:
        counts["robust_advice_min"] = 0
        counts["robust_control_max"] = counts["stable_favored_control"]
        gaps.add("missing_counterplay")
    if counts["unverified"]:
        gaps.add("missing_vote_futures")
    return totals, counts


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def held_out_fingerprint(source, candidate, players, seeds):
    """Bind the source check performed by the snapshot builder to this exact candidate and deck schedule."""
    roles = get_role_configuration(players)
    decks = [[s, [(p.seat, p.role.value) for p in build_players(roles, seed=s)]] for s in seeds]
    return _digest([source, candidate, decks])


def _roster(seed, count):
    players = build_players(get_role_configuration(count), seed=seed)
    for player in players:
        player.id = str(player.seat)
    # Only initialize the in-memory roster. Names and persona traits are assigned here, after dealing roles.
    WerewolfGame(players=players, seed=seed)
    lineup = [(p.seat, p.role.value, p.name, p.persona) for p in players]
    return players, _digest(lineup)


def _role_deltas(arms, roster):
    roles = {p.role.value: p.alignment.value for p in roster}
    sizes = Counter(p.role.value for p in roster)
    for game in arms.values():
        scores = game["role_scores"]
        if set(scores) != set(roles):
            raise ValueError("Role scores disagree with roster")
        for role, row in scores.items():
            if _count(row, "players") != sizes[role] or any(
                type(row[k]) not in (int, float) or not 0 <= row[k] <= 100 for k in ("task", "process")
            ):
                raise ValueError("Invalid role score")
    for role, camp in roles.items():
        other = "wolf" if camp == "village" else "village"
        candidate, baseline = (arms[c]["role_scores"][role] for c in (camp, other))
        yield role, {key: candidate[key] - baseline[key] for key in ("task", "process")}


def _manifest(header):
    conditions, source = header["conditions"], header["sources"]
    gaps = set()
    pairs, start = conditions["pairs"], conditions["seed"]
    simulated = header["simulated"]
    if (
        type(start) is not int
        or type(pairs) is not int
        or not 1 <= pairs <= 10
        or _count(conditions, "players") not in range(7, 13)
        or _count(conditions, "shadow_decisions") > 100
        or _count(conditions, "context_tokens") == 0
        or type(simulated) is not bool
        or simulated != (conditions["provider"] == "fake")
        or header["baseline"] != BASELINE
        or not re.fullmatch("advice-v2-" + _HASH, header["candidate"])
        or not re.fullmatch(_HASH, conditions["fingerprint"])
    ):
        raise ValueError("Invalid trial identity")
    seeds = range(start, start + pairs)
    if simulated:
        gaps.add("simulation")
    elif not (
        conditions["provider"] in {"siliconflow", "deepseek"}
        and all(isinstance(conditions.get(k), str) and conditions[k].strip() for k in ("model", "revision"))
    ):
        gaps.add("unverified_model")
    if not (
        2 <= source.get("source_lineups", 0) <= source.get("source_games", 0)
        and source.get("held_out_lineups") == pairs
        and source.get("tips") == header["lessons"] > 0
        and isinstance(source.get("source_models"), list)
        and source["source_models"]
        and all(isinstance(model, str) and model.strip() for model in source["source_models"])
        and source.get("held_out_fingerprint")
        == held_out_fingerprint(source.get("source_fingerprint"), header["candidate"], conditions["players"], seeds)
        and re.fullmatch(_HASH, source.get("source_fingerprint", ""))
    ):
        gaps.add("unverified_sources")
    return seeds, gaps


def _diagnostics(index, issues, replay_counts):
    """Describe subsets only. Never re-run the promotion decision on surviving cases."""

    def subset(keys):
        games = [game for seed in keys for game in index[seed].values()]
        if not games:
            return None
        return {
            "pairs": len(keys),
            "games": len(games),
            "village_wins": sum(g["winner"] == "village" for g in games),
            "advised_wins": sum(g["winner"] == g["camp"] for g in games),
        }

    invalid = {"missing_arms", "simulation", "unsafe_game", "unverified_model"}
    models = [seed for seed, flags in issues.items() if not flags & invalid]
    for seed in models:
        if not issues[seed] and any(not g["advice_shadow"]["totals"]["selected"] for g in index[seed].values()):
            issues[seed].add("no_replay_opportunity")
    strict = [seed for seed in models if not issues[seed]]
    verified = subset(strict)
    if verified:
        for key in ("stable", "stable_changed", "towards", "away"):
            verified[key] = sum(replay_counts[seed][key] for seed in strict)
    return {
        "model_only": subset(models),
        "with_replays": verified,
        "excluded": {str(seed): sorted(flags) for seed, flags in issues.items() if flags},
    }


def _batch(header, games, *, diagnostics):
    seeds, gaps = _manifest(header)
    conditions, simulated = header["conditions"], header["simulated"]
    harms = set()
    index = {seed: {} for seed in seeds}
    issues = {seed: set(gaps) for seed in seeds}
    replay_counts = defaultdict(Counter)
    shadow_gaps = defaultdict(dict)
    for game in games:
        seed, camp = game["seed"], game["camp"]
        if (
            type(seed) is not int
            or seed not in index
            or camp not in CAMPS
            or game["candidate_camp"] != camp
            or camp in index[seed]
        ):
            raise ValueError("Unexpected or duplicate arm")
        index[seed][camp] = game
        if any(_count(game, k) for k in ("invalid_action_count", "fallback_count", "info_leak_count", "baseline_tips")):
            issues[seed].add("unsafe_game")
            harms.add("unsafe_game")
        if (
            not (
                game["winner"] in CAMPS
                and _ENDINGS.get(game["ending"]) == game["winner"]
                and 0 < _count(game, "candidate_decisions") < _count(game, "decisions")
                and _count(game, "model_decisions") == game["decisions"]
                and (
                    conditions["provider"] != "siliconflow"
                    or _valid_receipt(game.get("cloud_calls"), game["decisions"], shadow=False)
                )
            )
            and not simulated
        ):
            issues[seed].add("unverified_model")
        phases = game.get("prompted_decisions_by_phase", {})
        prompted = sum(_count(phases, phase) for phase in phases)
        if not (
            0 < prompted <= game["candidate_decisions"]
            and prompted <= _count(game, "tips_in_prompt") <= 2 * prompted
            and game["tips_in_prompt"] <= _count(game, "tips_requested") <= 2 * game["candidate_decisions"]
        ):
            issues[seed].add("missing_delivery")
    full, observed, futures = [], Counter(), Counter()
    deltas, direction = defaultdict(list), []
    for seed, arms in index.items():
        roster, digest = _roster(seed, conditions["players"])
        if any(g["lineup"] != digest for g in arms.values()):
            raise ValueError("Seed and roster disagree")
        if len(arms) != 2:
            issues[seed].add("missing_arms")
            continue
        full.extend(arms.values())
        if not all(g.get("role_scores") and g.get("score_version") for g in arms.values()):
            issues[seed].add("missing_role_scores")
        else:
            for role, delta in _role_deltas(arms, roster):
                deltas[role].append(delta)
        effect = 0
        for g in arms.values():
            details = set()
            counts, local = _shadow(g, conditions, issues[seed], roster, details)
            if diagnostics and details:
                shadow_gaps[str(seed)][g["camp"]] = sorted(details)
            replay_counts[seed].update(counts)
            observed.update(counts)
            futures.update(local)
            effect += counts["towards"] - counts["away"]
        direction.append(effect)
    for flags in issues.values():
        gaps.update(flags - harms)
    result = _judge(full, observed, futures, deltas, direction, gaps, harms)
    if diagnostics:
        result["diagnostics"] = _diagnostics(index, issues, replay_counts)
        result["diagnostics"]["shadow_gaps"] = dict(shadow_gaps)
    return result


def _judge(full, observed, futures, deltas, direction, gaps, harms):
    summary = direct_summary(full) if full else None
    complete = len(full) == 20
    if not complete:
        gaps.add("insufficient_pairs")
    elif summary["paired_sign_p"] >= 0.05 or summary["win_rate_ci95"][0] <= 0.5:
        if summary["paired_sign_p"] < 0.05 and summary["win_rate_ci95"][1] < 0.5:
            harms.add("negative_win_evidence")
        else:
            gaps.add("win_inconclusive")
    roles = {
        role: {f"{key}_delta": round(fmean(item[key] for item in values), 6) for key in ("task", "process")}
        for role, values in deltas.items()
    }
    if (
        complete
        and "simulation" not in gaps
        and "missing_role_scores" not in gaps
        and any(value < 0 for metrics in roles.values() for value in metrics.values())
    ):
        harms.add("role_degradation")
    signs = paired_sign_test(direction)
    positive = signs["positive_seeds"] > signs["negative_seeds"]
    if signs["paired_sign_p"] >= 0.05 or (positive and observed["towards"] <= observed["away"]):
        gaps.add("direction_inconclusive")
    elif not positive:
        harms.add("direction_harm")
    # Each unstable decision is counted once even when both repetitions disagree.
    if observed["stable_changed"] <= observed["complete"] - observed["stable"]:
        gaps.add("shadow_noise")
    # Local continuations are corroboration only. They never contribute to the number of seeds or wins.
    if (
        futures["favored_advice"] <= futures["favored_control"]
        or futures["stable_favored_advice"] <= futures["stable_favored_control"]
    ):
        gaps.add("local_impact_inconclusive")
    if futures["robust_advice_min"] <= futures["robust_control_max"]:
        gaps.add("counterplay_inconclusive")
    reasons = gaps | harms
    adoption = not ((_INCOMPLETE | {"direction_inconclusive", "shadow_noise", "direction_harm"}) & reasons)
    return {
        "summary": summary,
        "roles": roles,
        "direction": signs,
        "shadow": dict(observed),
        "vote_futures": dict(futures),
        "reasons": sorted(reasons),
        "harmful": bool(harms),
        "adoption_verified": adoption,
    }


def assess(trial, holdout=None, *, diagnostics=False):
    """Pure assessment of verified per-game records. No reads of saved rollups or writes to strategy state."""
    batches = [trial] if holdout is None else [trial, holdout]
    header = trial[0]

    def identity(meta):
        c = {k: v for k, v in meta["conditions"].items() if k not in ("seed", "pairs")}
        source = {k: v for k, v in meta["sources"].items() if k not in ("held_out_lineups", "held_out_fingerprint")}
        return {**meta, "conditions": c, "sources": source}

    if holdout is not None and identity(header) != identity(holdout[0]):
        raise ValueError("Mismatched strategy, sources, model or experiment")
    versions = {g.get("score_version") for _, games in batches for g in games if g.get("score_version")}
    if len(versions) > 1:
        raise ValueError("Mixed role score versions")
    results = [_batch(*batch, diagnostics=diagnostics) for batch in batches]
    seeds = [
        seed
        for h, _ in batches
        for seed in range(h["conditions"]["seed"], h["conditions"]["seed"] + h["conditions"]["pairs"])
    ]
    TournamentRunner.validate_lineups(seeds, players=header["conditions"]["players"])
    first = results[0]
    second = results[1] if holdout is not None else None
    regression = second is not None and not (_INCOMPLETE & set(second["reasons"]))
    verified = all(r["adoption_verified"] for r in results)
    safe = not any(r["harmful"] for r in results)
    supported = regression and not any(r["reasons"] for r in results)
    status = verdict(
        first["summary"],
        "promoted" if supported else None,
        simulated=header["simulated"],
        adopted=first["shadow"].get("towards", 0) if verified else 0,
        unsafe=not safe,
    )
    reasons = {reason for result in results for reason in result["reasons"]}
    if not second and not reasons:
        reasons.add("holdout_required")
    return {
        "reasons": sorted(reasons),
        "trial": first,
        "holdout": second,
        "ready_for_holdout": not first["reasons"],
        "regression_completed": regression,
        "adoption_verified": verified,
        "status": status,
        "recommended_version": header["candidate"] if status == "promoted" else BASELINE,
        "retained_version": BASELINE,
    }
