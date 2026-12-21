"""Shared vote arithmetic. Multiple leaders stay tied until the engine resolves the round."""

from collections.abc import Callable
from collections.abc import Mapping

from backend.engine.models import GameState
from backend.engine.models import Player
from backend.engine.models import Role


def day_voters(state: GameState) -> list[Player]:
    return [
        p
        for p in state.alive_players
        if p.id not in state.pk_targets and not (state.abilities.idiot_revealed and p.role == Role.IDIOT)
    ]


def vote_weight(state: GameState, voter_id: str) -> float:
    return 1.5 if state.badge.holder_id == voter_id else 1.0


def weighted_tally(votes: Mapping[str, str], weight_for: Callable[[str], float]) -> dict[str, float]:
    counts: dict[str, float] = {}
    for voter, target in votes.items():
        counts[target] = counts.get(target, 0.0) + weight_for(voter)
    return counts


def top_targets(counts: Mapping[str, float]) -> list[str]:
    if not counts:
        return []
    highest = max(counts.values())
    return sorted(target for target, count in counts.items() if count == highest)
