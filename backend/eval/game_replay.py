"""Game state replay engine — exact recalculation for counterfactuals.

Provides deterministic replay of the game engine's resolution logic
without requiring LLM calls. Used by CounterfactualAnalyzer to upgrade
counterfactual confidence from "estimated" to "exact" where possible.

Design: pure functions over snapshot data. No side effects, no LLM.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from typing import Any

from backend.engine.models import EventType
from backend.engine.models import GameEvent
from backend.engine.models import Phase
from backend.engine.models import Role
from backend.engine.voting import top_targets
from backend.engine.voting import weighted_tally

# ============================================================
# Night Resolution — exact recalculation
# ============================================================


@dataclass
class NightActionsSnapshot:
    """Snapshot of night actions for a single night."""

    day: int
    wolf_target_id: str | None = None
    guard_target_id: str | None = None
    witch_save_used: bool = False
    witch_poison_target_id: str | None = None


@dataclass
class NightResolutionResult:
    """Deterministic result of night resolution."""

    deaths: list[dict[str, str]] = field(default_factory=list)
    survivors: set[str] = field(default_factory=set)
    # Who would have died under the ORIGINAL actions
    original_deaths: list[dict[str, str]] = field(default_factory=list)


def resolve_night(snapshot: NightActionsSnapshot) -> NightResolutionResult:
    """Mirror WerewolfGame._night_resolve, including double protection and death order."""
    deaths: list[dict[str, str]] = []
    if snapshot.wolf_target_id:
        guarded = snapshot.wolf_target_id == snapshot.guard_target_id
        if guarded and snapshot.witch_save_used:
            deaths.append({"player_id": snapshot.wolf_target_id, "reason": "milk_through"})
        elif not guarded and not snapshot.witch_save_used:
            deaths.append({"player_id": snapshot.wolf_target_id, "reason": "wolf"})

    # Witch poison: target dies unconditionally
    if snapshot.witch_poison_target_id:
        deaths.append({"player_id": snapshot.witch_poison_target_id, "reason": "poison"})

    # Deduplicate (same player can't die twice)
    unique_deaths: list[dict[str, str]] = []
    seen: set[str] = set()
    for death in deaths:
        if death["player_id"] not in seen:
            unique_deaths.append(death)
            seen.add(death["player_id"])

    # Survivors = all involved players minus the dead
    all_involved = set()
    if snapshot.wolf_target_id:
        all_involved.add(snapshot.wolf_target_id)
    if snapshot.guard_target_id:
        all_involved.add(snapshot.guard_target_id)
    if snapshot.witch_poison_target_id:
        all_involved.add(snapshot.witch_poison_target_id)
    survivors = all_involved - {d["player_id"] for d in unique_deaths}

    return NightResolutionResult(deaths=unique_deaths, survivors=survivors)


_UNCHANGED = object()  # Sentinel: distinguishes "don't change" from "set to None"


def replay_night_with_change(
    original: NightActionsSnapshot,
    *,
    new_wolf_target: str | None = _UNCHANGED,
    new_guard_target: str | None = _UNCHANGED,
    new_witch_save: bool | None = _UNCHANGED,
    new_poison_target: str | None = _UNCHANGED,
) -> tuple[NightResolutionResult, NightResolutionResult]:
    """Replay night resolution with an alternative decision.

    Returns (original_result, counterfactual_result) for comparison.

    Example:
        # "What if the guard had protected the Seer instead of the Villager?"
        original = NightActionsSnapshot(
            day=1, wolf_target_id=seer_id,
            guard_target_id=villager_id,  # Guard protected the wrong person
        )
        orig, cf = replay_night_with_change(original, new_guard_target=seer_id)
        # orig.deaths = [{seer_id, "wolf"}]
        # cf.deaths = []  # Seer survives!

    """
    original_result = resolve_night(original)

    cf_snapshot = NightActionsSnapshot(
        day=original.day,
        wolf_target_id=new_wolf_target if new_wolf_target is not _UNCHANGED else original.wolf_target_id,
        guard_target_id=new_guard_target if new_guard_target is not _UNCHANGED else original.guard_target_id,
        witch_save_used=new_witch_save if new_witch_save is not _UNCHANGED else original.witch_save_used,
        witch_poison_target_id=new_poison_target
        if new_poison_target is not _UNCHANGED
        else original.witch_poison_target_id,
    )

    cf_result = resolve_night(cf_snapshot)
    cf_result.original_deaths = original_result.deaths

    return original_result, cf_result


# ============================================================
# Vote Resolution — exact recalculation
# ============================================================


@dataclass
class VoteSnapshot:
    """Only the decisive DAY_VOTE round, with eligibility as of that round."""

    day: int
    votes: list[tuple[str, str]]
    badge_weight: dict[str, float] | None = None
    pk_targets: set[str] | None = None
    eligible_targets: set[str] | None = None
    immune_targets: set[str] = field(default_factory=set)
    event_ids: dict[str, str] = field(default_factory=dict)
    actual_exile: str | None = None

    def tally(self, votes: dict[str, str]) -> dict[str, float]:
        weights = self.badge_weight or {}
        return weighted_tally(votes, lambda voter: weights.get(voter, 1.0))

    def evidence_for(self, voter: str) -> list[str]:
        return [self.event_ids[voter], *(eid for vid, eid in self.event_ids.items() if vid != voter)]


def _resolve_round(
    snapshot: VoteSnapshot, votes: dict[str, str], pk_targets: set[str] | None
) -> tuple[dict[str, float], list[str], str, str | None]:
    if snapshot.pk_targets is not None and pk_targets is not None and snapshot.pk_targets != pk_targets:
        raise ValueError("PK candidates must match the first-round tie")
    pk = snapshot.pk_targets or pk_targets
    if len(votes) != len(snapshot.votes):
        raise ValueError("A voter cannot cast multiple ballots")
    for voter, target in votes.items():
        if not voter or not target or voter == target:
            raise ValueError("Invalid ballot or self-vote")
        if pk and (voter in pk or target not in pk):
            raise ValueError("Illegal PK voter or target")
        if snapshot.eligible_targets is not None and target not in snapshot.eligible_targets:
            raise ValueError("Target was not alive for this round")
    tally = snapshot.tally(votes)
    leaders = top_targets(tally)
    if len(leaders) != 1:
        return tally, leaders, "no_exile" if pk or not leaders else "pk_required", None
    if leaders[0] in snapshot.immune_targets:
        return tally, leaders, "idiot_revealed", None
    return tally, leaders, "exile", leaders[0]


def resolve_vote(snapshot: VoteSnapshot, pk_targets: set[str] | None = None) -> str | None:
    """A first tie requires a runoff. A second tie ends the day with no exile."""
    return _resolve_round(snapshot, dict(snapshot.votes), pk_targets)[-1]


def recompute_vote_flip(
    snapshot: VoteSnapshot, voter_id: str, new_target_id: str, pk_targets: set[str] | None = None
) -> dict[str, Any]:
    """Change exactly one legal vote while holding all other ballots fixed."""
    votes = dict(snapshot.votes)
    if voter_id not in votes:
        raise ValueError("The voter did not participate in the decisive round")
    original, _, original_resolution, original_exile = _resolve_round(snapshot, votes, pk_targets)
    old_target = votes[voter_id]
    votes[voter_id] = new_target_id
    changed, leaders, resolution, new_exile = _resolve_round(snapshot, votes, pk_targets)
    return {
        "voter_id": voter_id,
        "original_target_id": old_target,
        "new_target_id": new_target_id,
        "is_pk_vote": bool(snapshot.pk_targets or pk_targets),
        "original_tally": original,
        "new_tally": changed,
        "original_exile": original_exile,
        "new_exile": new_exile,
        "new_leaders": leaders,
        "resolution": resolution,
        "outcome_changed": (original_resolution, original_exile) != (resolution, new_exile),
        "method": "exact_recalculation",
    }


def replay_vote_with_swap(
    snapshot: VoteSnapshot,
    voter_id: str,
    new_target_id: str,
    pk_targets: set[str] | None = None,
) -> tuple[str | None, str | None]:
    """Return the original exile and the exile after a legal single-ballot edit."""
    result = recompute_vote_flip(snapshot, voter_id, new_target_id, pk_targets)
    return result["original_exile"], result["new_exile"]


# ============================================================
# Hunter Shot Resolution — exact recalculation
# ============================================================


def replay_hunter_shot(
    original_target_id: str,
    alternative_target_id: str,
) -> dict[str, Any]:
    """Replay hunter shot: simple — hunter shoots X instead of Y.

    Returns comparison dict with outcome_change flag.
    """
    return {
        "original_shot_target": original_target_id,
        "alternative_shot_target": alternative_target_id,
        "outcome_changed": original_target_id != alternative_target_id,
        "method": "exact_recalculation",
    }


# ============================================================
# GameState Counterfactual Replayer
# ============================================================


@dataclass
class ReplayResult:
    """Result of a counterfactual replay."""

    counterfactual_type: str
    original_outcome: dict[str, Any]
    alternative_outcome: dict[str, Any]
    outcome_changed: bool
    confidence: float
    evidence: list[str] = field(default_factory=list)


def extract_night_snapshot(
    events: list[Any],
    day: int,
    player_resolver: callable,
) -> NightActionsSnapshot | None:
    """Extract night actions for a specific day from game events.

    Args:
        events: GameEvent list from GameState.
        day: Which night to extract.
        player_resolver: Function(id) → Player.

    Returns:
        NightActionsSnapshot or None if insufficient data.
    """
    snapshot = NightActionsSnapshot(day=day)
    proposals: set[str] = set()

    for event in events:
        if event.day != day:
            continue
        payload = event.payload or {}
        if payload.get("ignored"):
            continue
        action_type = payload.get("action_type", "")
        target = payload.get("target_id")
        if payload.get("kind") == "wolf_attack_tally":
            snapshot.wolf_target_id = target
        elif action_type == "attack" and target:
            proposals.add(target)
        elif action_type in ("guard", "guard_protect") and target:
            snapshot.guard_target_id = target
        elif action_type == "witch_save":
            snapshot.witch_save_used = True
        elif action_type == "witch_poison":
            snapshot.witch_poison_target_id = str(payload.get("target_id", "") or "")

    # Old records with unanimous votes remain usable. Never infer a split result from the last proposal.
    if not snapshot.wolf_target_id and len(proposals) == 1:
        snapshot.wolf_target_id = proposals.pop()
    if not snapshot.wolf_target_id and (proposals or not snapshot.witch_poison_target_id):
        return None

    return snapshot


def extract_vote_snapshot(
    events: list[GameEvent] | list[dict[str, Any]],
    day: int,
    *,
    roles: dict[str, str] | None = None,
) -> VoteSnapshot | None:
    """Reconstruct one round from live events or ReplayBundle.events.

    With the roster, require every eligible ballot. Legacy unweighted
    rounds require consistent sheriff history or no evidence of an election.
    """
    alive = set(roles) if roles is not None else None
    revealed: set[str] = set()
    sheriff: str | None = None
    badge_known = election_seen = False
    has_explicit_weights: bool | None = None
    first = VoteSnapshot(day, [], {})
    current = first
    seen_ids: set[str] = set()
    for event in sorted(events, key=lambda e: e.seq if isinstance(e, GameEvent) else e.get("seq", 0)):
        if isinstance(event, GameEvent):
            when, kind, phase, eid, payload = event.day, event.type, event.phase, event.id, event.payload
        else:
            when, kind, phase = event["day"], event["event_type"], event["phase"]
            eid, payload = event["event_id"], event["content"]
        if when > day:
            continue
        if kind == EventType.PLAYER_DIED:
            player_id = payload.get("player_id")
            if when == day and payload.get("reason") == "vote":
                if not current.votes or current.actual_exile is not None:
                    return None
                current.actual_exile = player_id
            if alive is not None:
                alive.discard(player_id)
        elif kind == EventType.SYSTEM_MESSAGE:
            if payload.get("notice") == "idiot":
                revealed.add(payload.get("player_id"))
            elif payload.get("notice") == "sheriff" and payload.get("player_id"):
                sheriff = payload["player_id"]
                badge_known = True
            elif phase == Phase.BADGE_TRANSFER and "to_id" in payload:
                sheriff = payload["to_id"]
                badge_known = True
        elif kind == EventType.VOTE_CAST and (phase == Phase.DAY_BADGE_ELECTION or payload.get("badge_election")):
            election_seen = True
        if when != day or kind != EventType.VOTE_CAST or phase != Phase.DAY_VOTE or payload.get("badge_election"):
            continue
        if current.actual_exile or not eid or eid in seen_ids:
            return None
        seen_ids.add(eid)
        is_pk = payload.get("is_pk_vote", False)
        if not isinstance(is_pk, bool) or (not is_pk and current is not first):
            return None
        if is_pk and current is first:
            tied = set(top_targets(first.tally(dict(first.votes))))
            if len(tied) < 2:
                return None
            current = VoteSnapshot(day, [], {}, pk_targets=tied)
        if not current.votes and alive is not None:
            current.eligible_targets = alive.copy()
            current.immune_targets = {pid for pid in alive - revealed if roles[pid] == Role.IDIOT}
        voter, target = payload.get("voter_id"), payload.get("target_id")
        if badge_known:
            weight = 1.5 if voter == sheriff else 1.0
            if payload.get("vote_weight", weight) != weight:
                return None
        else:
            explicit = "vote_weight" in payload
            if not explicit and election_seen or has_explicit_weights not in (None, explicit):
                return None
            has_explicit_weights = explicit
            weight = payload.get("vote_weight", 1.0)
        if (
            not isinstance(voter, str)
            or not isinstance(target, str)
            or not voter
            or not target
            or voter == target
            or voter in current.event_ids
            or voter in revealed
            or isinstance(payload.get("vote_weight"), bool)
            or weight not in (1.0, 1.5)
            or (weight == 1.5 and 1.5 in current.badge_weight.values())
            or (alive is not None and (voter not in alive or target not in alive))
            or (
                is_pk
                and (
                    voter in current.pk_targets
                    or target not in current.pk_targets
                    or first.badge_weight.get(voter) != weight
                )
            )
        ):
            return None
        current.votes.append((voter, target))
        current.event_ids[voter] = eid
        current.badge_weight[voter] = weight
    if not current.votes:
        return None
    for round_ in (first, current):
        if round_.eligible_targets is not None:
            # An unrevealed Idiot can still vote. A revealed one stays targetable.
            expected = round_.eligible_targets - (round_.pk_targets or set())
            expected -= {pid for pid in expected if roles[pid] == Role.IDIOT and pid not in round_.immune_targets}
            if set(round_.event_ids) != expected:
                return None
    return current
