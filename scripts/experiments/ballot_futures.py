"""Offline paired continuations of model decisions, never training data or live interventions."""

from collections import Counter
from copy import deepcopy
from dataclasses import replace

from backend.application.matches.quick import CURRENT_BOT_VERSION
from backend.application.matches.quick import QuickTable
from backend.engine.game import WerewolfGame
from backend.engine.models import EventType
from backend.engine.models import GameState
from backend.engine.models import Phase
from backend.engine.voting import vote_weight


class _Future(QuickTable):
    """Run local seat policies from the committed prefix, with the original reveal rule."""

    def _select(self, kind, options):
        if kind != "CONTINUE":
            raise RuntimeError("Local continuation cannot request human input")
        return options[0], ""

    def project(self, point: GameState, voter: str, target: str):
        self.state = deepcopy(point)
        state = self.state
        # Replace the same public ballot in both arms, including the evidence bots will see.
        rows = [
            e
            for e in state.events
            if e.type == EventType.VOTE_CAST
            and e.phase == Phase.DAY_VOTE
            and e.day == point.day
            and e.payload["voter_id"] == voter
            and bool(e.payload.get("is_pk_vote")) == bool(point.pk_targets)
        ]
        if len(rows) != 1 or rows[0].payload["target_id"] != point.votes[voter]:
            raise ValueError("No unique committed ballot")
        rows[0].payload.update(target_id=target, target_name=state.player(target).name, reasoning="")
        state.votes[voter] = target
        boundary = len(state.events)
        self._day_resolve()
        if not state.winner:
            self.play()
        later = state.events[boundary:]
        if not state.winner or any(e.payload.get("reason") == "max_days_reached" for e in later):
            raise RuntimeError("Censored continuation")
        exile = next(
            (
                e.payload["player_id"]
                for e in later
                if e.day == point.day and e.type == EventType.PLAYER_DIED and e.payload.get("reason") == "vote"
            ),
            None,
        )
        attacks = {e.day: e.payload["target_id"] for e in later if e.payload.get("kind") == "wolf_attack_tally"}
        return state.winner.value, state.day - point.day, exile, attacks


class BallotStudy(WerewolfGame):
    """For the two experiments where every actor's id equals their seat number."""

    def __init__(self, *, seed, players, game_id):
        super().__init__(seed=seed, players=players, game_id=game_id)
        self.seed = seed
        self.ballots: dict[tuple[int, bool], GameState] = {}

    def _day_resolve(self):
        state = self.state
        if state.votes and not self._phase_done(Phase.DAY_RESOLVE):
            # Copy before exile, last words, hunter shots, PK speeches or any new decision.
            self.ballots[state.day, bool(state.pk_targets)] = deepcopy(replace(state, decision_records=[]))
        super()._day_resolve()

    def compare(self, day, pk, voter, target):
        if not self.state.winner:
            raise ValueError("Continuations require a finished match")
        point = self.ballots[day, pk]
        old = point.votes.get(voter)
        eligible = point.pk_targets or [p.id for p in point.alive_players]
        if not old or target in {old, voter} or target not in eligible or not point.player(target).alive:
            raise ValueError("Not a legal vote change")
        results = Counter()
        changed_exile = changed_attack = days = 0
        for trial in range(3):
            seed = self.seed * 1000 + 10 * day + trial
            arms = []
            for choice in (old, target):
                branch = _Future(seed, len(point.players), "watch", None, [])
                branch.reveal_exile = self.reveal_exile
                branch.day_reply_enabled = self.day_reply_enabled
                arms.append(branch.project(point, voter, choice))
            (before, d0, e0, a0), (after, d1, e1, a1) = arms
            results[f"{before}_to_{after}"] += 1
            days = max(days, d0, d1)
            changed_exile += e0 != e1
            changed_attack += any(a0[k] != a1[k] for k in a0.keys() & a1.keys())
        return {
            "day": day,
            "pk": pk,
            "voter": int(voter),
            "from": int(old),
            "to": int(target),
            "runs": sum(results.values()),
            "outcomes": dict(results),
            "days_forward": days,
            "changed_exile": changed_exile,
            "later_attack_changes": changed_attack,
            "village_to_wolf": results["village_to_wolf"],
            "wolf_to_village": results["wolf_to_village"],
        }

    def futures(self):
        """One example per ballot, selected using only its public tally, independent of outcomes."""
        cases = []
        for (day, pk), point in self.ballots.items():
            tally = Counter()
            for actor, target in point.votes.items():
                tally[target] += vote_weight(point, actor)
            candidates = point.pk_targets or [p.id for p in point.alive_players]
            choices = [(v, t) for v, old in point.votes.items() for t in candidates if t not in {old, v}]
            if choices:
                # Prefer a switch between the two strongest alternatives, with the runner-up gaining.
                def rank(pair):
                    voter, target = pair
                    source = point.votes[voter]
                    return tally[target] + tally[source], tally[source], -int(voter), -int(target)

                cases.append(self.compare(day, pk, *max(choices, key=rank)))
        return {"policy": f"local-v{CURRENT_BOT_VERSION}", "ballots": len(self.ballots), "cases": cases}
