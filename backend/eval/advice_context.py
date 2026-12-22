"""Select vote advice to pause in a new offline trial. Never promote or change a live strategy."""

from collections import Counter
from collections import defaultdict

from backend.eval.advice_promotion import assess
from backend.eval.advice_shadow import VOTE_EFFECTS
from backend.eval.advice_shadow import checked_shadow_counts
from backend.eval.advice_shadow import evidence_count
from backend.eval.advice_shadow import paired_sign_test


def _contexts(game):
    """Conserve the original audit counts, including unstable or unavailable projections."""
    shadow = game["advice_shadow"]
    rows = shadow.get("vote_contexts")
    if not isinstance(rows, list):
        raise ValueError("Missing vote contexts")
    expected = Counter()
    for check in ("checked_vote", "kept_pledge", "vote_change"):
        if check in shadow["by_check"]:
            expected.update(checked_shadow_counts(shadow["by_check"][check]))
    effects, by_role, seen = Counter(), defaultdict(Counter), set()
    for row in rows:
        role, scene = row["role"], row["scene"]
        allowed = (
            {"runoff", "pack"}
            if game["camp"] == "wolf"
            else {
                "runoff",
                "first_open",
                "later_open",
                "red",
                "gold",
                "disputed",
            }
        )
        if role == "Seer":
            allowed.add("own_check")
        if (role, scene) in seen or role not in shadow["by_role"] or scene not in allowed:
            raise ValueError("Invalid vote context")
        seen.add((role, scene))
        counts = checked_shadow_counts(row)
        by_role[role].update(counts)
        expected.subtract(counts)
        effect = Counter({k: evidence_count(row, k) for k in VOTE_EFFECTS})
        effects.update(effect)
        changed = counts["stable_changed"]
        runs = 3 * (changed - effect["unverified"])
        if (
            effect["target_gain"] + effect["target_loss"] + effect["target_same"] != changed
            or effect["favored_advice"] + effect["favored_control"] > runs
            or not effect["reaction_sensitive"] <= effect["reaction_tested"] <= changed - effect["unverified"]
            or any(3 * effect["stable_" + k] > effect[k] for k in ("favored_advice", "favored_control"))
        ):
            raise ValueError("Inconsistent vote context")
        counts.update(effect)
        yield (role, scene), counts
    if (
        any(expected.values())
        or any(counts - checked_shadow_counts(shadow["by_role"][role]) for role, counts in by_role.items())
        or any(effects[k] != shadow["vote_futures"][k] for k in VOTE_EFFECTS if not k.startswith("target_"))
    ):
        raise ValueError("Vote contexts disagree with replay evidence")


def vote_screen(trial):
    """Use both arms or neither. Promising signals require re-testing, never direct publication."""
    diagnostics = assess(trial, diagnostics=True)["trial"]["diagnostics"]
    grouped = defaultdict(dict)
    for game in trial[1]:
        for key, counts in _contexts(game):
            if str(game["seed"]) not in diagnostics["excluded"]:
                grouped[key][game["seed"]] = counts
    paused, contexts = [], []
    for (role, scene), seeds in sorted(grouped.items()):
        key = {"role": role, "scene": scene}
        totals = Counter()
        for counts in seeds.values():
            totals.update(counts)
        target = paired_sign_test([r["target_gain"] - r["target_loss"] for r in seeds.values()])
        future = paired_sign_test([r["stable_favored_advice"] - r["stable_favored_control"] for r in seeds.values()])
        harmful = max(target["negative_seeds"], future["negative_seeds"]) >= 2
        helpful = max(target["positive_seeds"], future["positive_seeds"]) >= 2
        if totals["reaction_sensitive"]:
            decision = "observe"
        elif harmful and not totals["target_gain"] and not totals["favored_advice"]:
            paused.append(key)
            decision = "pause"
        elif helpful and not totals["target_loss"] and not totals["favored_control"]:
            decision = "retest"
        else:
            decision = "observe"
        contexts.append(
            {
                **key,
                "decision": decision,
                "pairs": len(seeds),
                "counts": dict(totals),
                "target": target,
                "future": future,
            }
        )
    return {
        "verified_pairs": (diagnostics["with_replays"] or {}).get("pairs", 0),
        "excluded": diagnostics["excluded"],
        "contexts": contexts,
        "paused": paused,
    }
