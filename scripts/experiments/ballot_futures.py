"""Offline paired continuations of model decisions, never training data or live interventions."""

from collections import Counter
from copy import deepcopy
from dataclasses import replace
from random import Random

from backend.agent_harness.contracts import ActionOption
from backend.application.matches.quick import CURRENT_BOT_VERSION
from backend.application.matches.quick import QuickTable
from backend.domains.werewolf.seer import declared_report
from backend.engine.game import WerewolfGame
from backend.engine.models import EventType
from backend.engine.models import GameState
from backend.engine.models import Phase
from backend.engine.visibility import PlayerView
from backend.engine.voting import vote_weight

_WOLF = "wolf_pressure"
_VILLAGE = "village_rescue"
_VARIANTS = (_WOLF, _VILLAGE, "both")


def _last_votes(view: PlayerView) -> dict[str, str]:
    """Use the previous day's final public round. A runoff replaces the primary."""
    votes, runoff = {}, {}
    for event in view.public_events:
        if (
            event["visibility"] != "public"
            or event["day"] != view.day - 1
            or event["type"] != "VOTE_CAST"
            or event["phase"] != "DAY_VOTE"
        ):
            continue
        data = event["payload"]
        if not data.get("badge_election"):
            (runoff if data.get("is_pk_vote") else votes)[data["voter_id"]] = data["target_id"]
    return runoff or votes


def _night_reaction(view: PlayerView, options: list[ActionOption], chosen: ActionOption, seed: int) -> ActionOption:
    """A bounded alternative using only this seat's view and already legal choices."""
    if view.phase == "NIGHT_WOLF_ACTION":
        pack = {p["id"] for p in view.known_wolves}
        threats = {v for v, t in _last_votes(view).items() if t in pack}
        eligible = [o for o in options if o.parameters.get("target_id") in threats]
        # A shared tie-break coordinates wolves without advancing the normal action RNG.
        return Random((seed << 8) + view.day).choice(eligible) if eligible else chosen
    if view.phase == "NIGHT_WITCH_ACTION":
        save = next((o for o in options if o.action_type == "witch_save"), None)
        if save:
            return save
        if chosen.action_type == "witch_poison":
            votes = Counter(_last_votes(view).values())
            if votes[chosen.parameters["target_id"]] < 2:
                return next((o for o in options if o.action_type == "witch_hold"), chosen)
    if view.phase == "NIGHT_GUARD_ACTION":
        live = {p["id"] for p in view.players if p["alive"]}
        claimants = {
            e["payload"]["actor_id"]
            for e in view.public_events
            if e["visibility"] == "public"
            and e["type"] == "CHAT_MESSAGE"
            and e["payload"]["actor_id"] in live
            and declared_report(e["payload"]["speech"].strip())
        }
        if len(claimants) == 1:
            return next((o for o in options if o.parameters.get("target_id") in claimants), chosen)
    return chosen


class _Future(QuickTable):
    """Run local seat policies from the committed prefix, with the original reveal rule."""

    def _select(self, kind, options):
        if kind != "CONTINUE":
            raise RuntimeError("Local continuation cannot request human input")
        return options[0], ""

    def _local_choice(self, decision, view, options):
        chosen, speech = super()._local_choice(decision, view, options)
        alternative = _night_reaction(view, options, chosen, self._council_seed)
        if alternative != chosen:
            policy = _WOLF if view.phase == "NIGHT_WOLF_ACTION" else _VILLAGE
            self.opportunities.add(policy)
            if self.variant in (policy, "both"):
                return alternative, ""
        return chosen, speech

    def project(self, point: GameState, voter: str, target: str, variant: str = "baseline"):
        self.variant = variant
        self.opportunities: set[str] = set()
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
        # 平票或翻牌存活也算走到了当天投票，区别于另一条路线已在夜里结束。
        exiles = {d: None for d in state.vote_history if d >= point.day}
        for event in later:
            if event.type == EventType.PLAYER_DIED and event.payload.get("reason") == "vote":
                exiles[event.day] = event.payload["player_id"]
        attacks = {e.day: e.payload["target_id"] for e in later if e.payload.get("kind") == "wolf_attack_tally"}
        return state.winner.value, state.day - point.day, exiles, attacks


def _path_effect(day, original, alternative):
    (before, d0, e0, a0), (after, d1, e1, a1) = original, alternative
    shared = a0.keys() & a1.keys()
    later = (e0.keys() & e1.keys()) - {day}
    return {
        "outcome": f"{before}_to_{after}",
        "days_forward": max(d0, d1),
        "changed_exile": e0.get(day) != e1.get(day),
        "shared_nights": len(shared),
        "one_sided_nights": len(a0.keys() ^ a1.keys()),
        "later_attack_changes": any(a0[k] != a1[k] for k in shared),
        "shared_later_ballots": len(later),
        "later_exile_changes": any(e0[k] != e1[k] for k in later),
    }


def _vote_effect(outcome):
    # A different winner in both arms need not imply a different effect of switching the vote.
    return outcome if outcome in {"wolf_to_village", "village_to_wolf"} else "unchanged"


def _reaction_study(baseline, trials):
    variants = {}
    for name, paths in trials.items():
        pairs = list(zip(baseline, paths, strict=True))
        variants[name] = {
            "paths": paths,
            "runs": len(paths),
            "outcomes": dict(Counter(p["outcome"] for p in paths)),
            "active_pairs": sum(bool(p["changed_arms"]) for p in paths),
            "changed_pairs": sum(a["outcome"] != b["outcome"] for a, b in pairs),
            "changed_effects": sum(_vote_effect(a["outcome"]) != _vote_effect(b["outcome"]) for a, b in pairs),
        }
    tested = any(v["active_pairs"] for v in variants.values())
    sensitive = any(v["changed_effects"] for v in variants.values())
    effects = {_vote_effect(p["outcome"]) for p in baseline}
    return {
        "variants": variants,
        "tested": tested,
        "sensitive": sensitive,
        "robust_reversal": tested and not sensitive and len(effects) == 1 and "unchanged" not in effects,
    }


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

    def _projections(self, point, voter, choice, seed):
        def simulate(variant):
            branch = _Future(seed, len(point.players), "watch", None, [])
            branch.reveal_exile = self.reveal_exile
            branch.day_reply_enabled = self.day_reply_enabled
            return branch.project(point, voter, choice, variant), branch.opportunities

        normal, possible = simulate("baseline")
        alternatives = {}
        # No divergence implies the identical trajectory, including same-day wins.
        # A response can open or close the other side's opportunity on a later turn.
        combined = normal if not possible else None
        for name in (_WOLF, _VILLAGE):
            if name in possible:
                projection, opportunities = simulate(name)
                if opportunities == {name}:
                    combined = projection
            else:
                projection = normal
            alternatives[name] = projection[0], int(name in possible)
        if combined is None:
            combined, _ = simulate("both")
        alternatives["both"] = combined[0], int(bool(possible))
        return normal, alternatives

    def compare(self, day, pk, voter, target):
        if not self.state.winner:
            raise ValueError("Continuations require a finished match")
        point = self.ballots[day, pk]
        old = point.votes.get(voter)
        eligible = point.pk_targets or [p.id for p in point.alive_players]
        if not old or target in {old, voter} or target not in eligible or not point.player(target).alive:
            raise ValueError("Not a legal vote change")
        paths = []
        reactions = {name: [] for name in _VARIANTS}
        for trial in range(3):
            seed = self.seed * 1000 + 10 * day + trial
            before, original = self._projections(point, voter, old, seed)
            after, alternative = self._projections(point, voter, target, seed)
            paths.append({"seed": seed, **_path_effect(day, before, after)})
            for name in _VARIANTS:
                first, a = original[name]
                second, b = alternative[name]
                reactions[name].append({"seed": seed, "outcome": f"{first}_to_{second}", "changed_arms": a + b})
        results = Counter(p["outcome"] for p in paths)
        return {
            "day": day,
            "pk": pk,
            "voter": int(voter),
            "from": int(old),
            "to": int(target),
            "runs": sum(results.values()),
            "outcomes": dict(results),
            "paths": paths,
            "reaction_study": _reaction_study(paths, reactions),
            "days_forward": max(p["days_forward"] for p in paths),
            "changed_exile": sum(p["changed_exile"] for p in paths),
            "later_attack_changes": sum(p["later_attack_changes"] for p in paths),
            "later_exile_changes": sum(p["later_exile_changes"] for p in paths),
            "stable_pair": len(results) == 1,
            "unanimous_reversal": max(results["village_to_wolf"], results["wolf_to_village"]) == len(paths),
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
