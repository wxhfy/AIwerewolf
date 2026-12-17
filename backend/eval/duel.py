"""Offline-only strategy experiment. No access to tables, game truth, or live strategy versions."""

from __future__ import annotations

from collections import Counter
from collections import defaultdict
from dataclasses import replace
from math import comb
from math import log
from math import sqrt

from backend.agent_harness import DecisionRequest
from backend.agent_harness import HarnessStep
from backend.agent_harness import PlannerContext
from backend.agent_harness.runner import HarnessPlanner
from backend.domains.werewolf.decision_policy import _confirmed_seer_results

BASELINE = "actor-v1"
CANDIDATE = "actor-v2-pack-consensus-seer-check"
CAMPS = ("village", "wolf")


def _preferred_target(request: DecisionRequest) -> str | None:
    """Never infer a check from public speech or read an unobserved simultaneous ballot."""
    role = request.domain_metadata.get("role")
    kind = request.decision_point.kind
    legal = {option.parameters.get("target_id") for option in request.action_space.options}
    if kind == "werewolf.vote" and role == "Seer":
        checks = _confirmed_seer_results(request)
        return next((pid for pid, wolf in checks.items() if wolf and pid in legal), None)
    if kind == "werewolf.wolf_team_vote" and role in {"Werewolf", "WhiteWolfKing"}:
        view = request.information_state.observation
        by_seat = {p["seat"]: p["id"] for p in view["players"] if p["id"] in legal}
        counts = Counter(
            by_seat[vote["target_seat"]]
            for vote in view.get("pack_proposals", ())
            if vote.get("target_seat") in by_seat
        )
        leaders = counts.most_common(2)
        if leaders and (len(leaders) == 1 or leaders[0][1] > leaders[1][1]):
            return leaders[0][0]
    return None


class DuelPlanner:
    """Apply a versioned policy after the same planner, before harness validation.

    Record the original choice, including agreement without intervention. An
    override is a policy decision, never evidence of model-level learning.
    """

    def __init__(self, planner: HarnessPlanner, version: str):
        if version not in {BASELINE, CANDIDATE}:
            raise ValueError("Unknown experiment version")
        self.planner = planner
        self.version = version

    def next_step(self, request: DecisionRequest, context: PlannerContext) -> HarnessStep:
        if request.domain_metadata.get("strategy_version") != self.version:
            raise ValueError("Actor strategy version mismatch")
        step = self.planner.next_step(request, context)
        original = step.action_selection
        if original is None:
            return step
        target = _preferred_target(request)
        options = {opt.parameters.get("target_id"): opt.option_id for opt in request.action_space.options}
        recommended = options.get(target) if target else None
        changed = (
            self.version == CANDIDATE
            and recommended is not None
            and original.option_id != recommended
            and not (original.metadata.get("fallback_used") or original.metadata.get("fallback"))
        )
        audit = {
            "version": self.version,
            "original": original.option_id,
            "recommended": recommended,
            "intervened": changed,
        }
        choice = replace(original, metadata={**original.metadata, "duel": audit})
        if changed:
            choice = replace(choice, option_id=recommended, response={}, reasoning="Offline strategy adjustment")
        return HarnessStep.select_action(choice)


def direct_summary(games: list[dict]) -> dict:
    """One independent unit per mirrored seed. Don't apply a binomial test to 20 correlated games."""
    if not games:
        raise ValueError("Empty duel")
    pairs = defaultdict(dict)
    by_camp = Counter()
    for game in games:
        seed, camp = game["seed"], game["candidate_camp"]
        if type(seed) is not int or camp not in CAMPS or game["winner"] not in CAMPS or camp in pairs[seed]:
            raise ValueError("Invalid or repeated duel arm")
        pairs[seed][camp] = game
        by_camp[camp] += game["winner"] == camp
    outcomes = Counter()
    for arms in pairs.values():
        if set(arms) != set(CAMPS) or arms["village"]["lineup"] != arms["wolf"]["lineup"]:
            raise ValueError("Missing side swap or mismatched lineup")
        outcomes[sum(game["winner"] == camp for camp, game in arms.items())] += 1
    decisive = outcomes[2] + outcomes[0]
    tail = sum(comb(decisive, k) for k in range(min(outcomes[0], outcomes[2]) + 1))
    # Distribution-free bound on mean paired win share in [0, 1]. Unlike a
    # percentile bootstrap this does not collapse if all seeds are splits.
    radius = sqrt(log(2 / 0.05) / (2 * len(pairs)))
    rate = sum(by_camp.values()) / len(games)
    return {
        "pairs": len(pairs),
        "wins": sum(by_camp.values()),
        "wins_by_camp": dict(by_camp),
        "win_rate": rate,
        "win_rate_ci95": [max(0, rate - radius), min(1, rate + radius)],
        "interval_method": "Hoeffding, independent paired seeds",
        "sweeps": outcomes[2],
        "split_pairs": outcomes[1],
        "loss_pairs": outcomes[0],
        "paired_sign_p": min(1.0, 2 * tail / 2**decisive),
    }


def verdict(direct: dict | None, regression: str | None, *, simulated: bool, adopted: int, unsafe: bool) -> str:
    """Return a recommendation only. No mutation of the active strategy store."""
    if unsafe or regression == "rolled_back":
        return "rolled_back"
    if not direct or direct["pairs"] != 10 or simulated or not adopted or regression != "promoted":
        return "needs_more_trials"
    if direct["paired_sign_p"] < 0.05 and direct["win_rate_ci95"][0] > 0.5:
        return "promoted"
    return "needs_more_trials"
