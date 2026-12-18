"""Measure how hiding only teammates' proposed targets changes a model's choice."""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from backend.agent_harness.contracts import ActionOption
from backend.agent_harness.contracts import ActionSpace
from backend.agent_harness.contracts import ActorRef
from backend.agent_harness.contracts import DecisionPoint
from backend.agent_harness.contracts import DecisionRequest
from backend.agent_harness.contracts import HarnessBudget
from backend.agent_harness.contracts import InformationState
from backend.agent_harness.contracts import MemoryScope
from backend.domains.werewolf.planner import LLMActionPlanner
from backend.domains.werewolf.planner import model_options
from scripts.experiments.probe_client import add_route
from scripts.experiments.probe_client import probe_client
from scripts.experiments.probe_client import provenance


class PackPlanner(LLMActionPlanner):
    """Mask after pruning so the hidden arm cannot reclaim space for additional facts."""

    def __init__(self, client, *, reveal: bool, reverse_options: bool = False):
        super().__init__(client, temperature=0)
        self.reveal = reveal
        self.reverse_options = reverse_options

    def _submit_action_tool(self, request):
        tool = super()._submit_action_tool(request)
        if self.reverse_options:
            tool["function"]["parameters"]["properties"]["option_id"]["enum"].reverse()
        return tool

    def _prompt_payload(self, request, context, **kwargs):
        if request.decision_point.kind != "werewolf.wolf_team_vote":
            raise ValueError("Expected a wolf night vote")
        # Freeze the model-visible timer, leaving the actual harness deadline in force.
        stable = replace(context, remaining_ms=request.budget.deadline_ms)
        payload = super()._prompt_payload(request, stable, **kwargs)
        frame = payload["decision_context"]["current_task"]["decision_frame"]
        if not frame.get("proposals"):
            raise ValueError("Expected a proposal in the final prompt")
        if self.reverse_options:
            payload["action_options"].reverse()
        if not self.reveal:
            frame["proposals"] = []
        return payload


def restore_request(data: dict) -> DecisionRequest:
    data = dict(data)
    for key, cls in (
        ("actor", ActorRef),
        ("decision_point", DecisionPoint),
        ("memory_scope", MemoryScope),
        ("information_state", InformationState),
        ("budget", HarnessBudget),
    ):
        data[key] = cls(**data[key])
    data["action_space"] = ActionSpace(tuple(ActionOption(**o) for o in data["action_space"]))
    for key in ("skill_scope", "tool_scope", "policy_tags"):
        data[key] = frozenset(data[key])
    return DecisionRequest(**data)


def samples(paths):
    """Read a finished snapshot from each isolated SQLite file, deduplicating repeated requests."""
    seen = set()
    for path in paths:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            for (raw,) in db.execute("""
                SELECT json_extract(payload,'$.request') FROM agent_harness_events
                WHERE event_type='run.started' AND game_id=(
                    SELECT id FROM games WHERE status='finished' ORDER BY created_at DESC, id DESC LIMIT 1
                ) AND json_extract(payload,'$.request.decision_point.kind')='werewolf.wolf_team_vote'
                ORDER BY created_at,id
            """):
                req = restore_request(json.loads(raw))
                if req.request_id in seen or not req.information_state.observation.get("pack_proposals"):
                    continue
                seen.add(req.request_id)
                yield req


def compare_order(requests, choose):
    """Compare the same vote with the available targets presented in reverse order."""
    return _paired(requests, lambda req, reveal: choose(req, reverse_options=not reveal), order=True)


def compare(requests, choose):
    return _paired(requests, choose, order=False)


def _targets_and_order(req):
    obs = req.information_state.observation
    targets = {p["target_seat"] for p in obs["pack_proposals"]}
    seats = {p["id"]: p["seat"] for p in obs["players"]}
    options = [seats[o.parameters["target_id"]] for o in model_options(req)]
    if not targets or not targets.issubset(options):
        raise ValueError("Recorded proposal outside the actor's legal choices")
    return targets, options


def compare_factorial(requests, choose):
    """Mask proposals × reverse options within each opportunity, counting sets, not calls.

    A proposal effect must use the exact same choice in both orders for each arm.
    Merely picking *some* nominated seat in a divided pack is not robust adoption.
    """
    counts = Counter(
        opportunities=0,
        valid_sets=0,
        excluded=0,
        single_choice=0,
        split_proposals=0,
        order_sensitive=0,
        order_sensitive_hidden=0,
        order_sensitive_shown=0,
        stable_shown_match=0,
        robust_towards=0,
        robust_away=0,
        stable_dissent=0,
        matched_without_proposal=0,
        other_stable_switch=0,
    )
    games, valid_games = set(), set()
    # Four balanced presentation sequences: each arm precedes every other once.
    arms = ((True, False), (False, False), (True, True), (False, True))
    run = 0
    for req in requests:
        games.add(req.episode_id)
        counts["opportunities"] += 1
        targets, options = _targets_and_order(req)
        if len(set(options)) < 2:
            counts["excluded"] += 1
            counts["single_choice"] += 1
            continue
        choices = {}
        for offset in (0, 1, 3, 2):
            show, reverse = arms[(run + offset) % 4]
            choices[show, reverse] = choose(req, reveal=show, reverse_options=reverse)
        run += 1
        if any(seat not in options for seat in choices.values()):
            counts["excluded"] += 1
            continue
        counts["valid_sets"] += 1
        valid_games.add(req.episode_id)
        counts["split_proposals"] += len(targets) > 1
        shown, hidden = choices[True, False], choices[False, False]
        shown_changed = shown != choices[True, True]
        hidden_changed = hidden != choices[False, True]
        counts["order_sensitive_hidden"] += hidden_changed
        counts["order_sensitive_shown"] += shown_changed
        counts["stable_shown_match"] += not shown_changed and shown in targets
        if shown_changed or hidden_changed:
            counts["order_sensitive"] += 1
        elif shown == hidden:
            counts["matched_without_proposal" if shown in targets else "stable_dissent"] += 1
        elif shown in targets and hidden not in targets:
            counts["robust_towards"] += 1
        elif shown not in targets and hidden in targets:
            counts["robust_away"] += 1
        else:
            counts["other_stable_switch"] += 1
    return {"games": len(games), "valid_games": len(valid_games), **counts}


def _paired(requests, choose, *, order):
    counts = Counter(opportunities=0, valid_pairs=0, excluded=0)
    games = set()
    for index, req in enumerate(requests):
        games.add(req.episode_id)
        counts["opportunities"] += 1
        targets, options = _targets_and_order(req)
        legal = set(options)
        if order and len(legal) < 2:
            counts["excluded"] += 1
            continue
        arms = (True, False)
        choices = [choose(req, reveal=arm) for arm in (arms if index % 2 == 0 else reversed(arms))]
        shown, hidden = choices if index % 2 == 0 else reversed(choices)
        if shown not in legal or hidden not in legal:
            counts["excluded"] += 1
            continue
        counts["valid_pairs"] += 1
        counts["changed"] += shown != hidden
        counts["proposal_includes_first"] += options[0] in targets
        if order:
            counts["first_original"] += shown == options[0]
            counts["first_reversed"] += hidden == options[-1]
            counts["followed_first_both"] += shown == options[0] and hidden == options[-1]
            counts["matched_original"] += shown in targets
            counts["matched_reversed"] += hidden in targets
            continue
        counts["matched_shown"] += shown in targets
        counts["matched_hidden"] += hidden in targets
        counts["towards_proposal"] += shown in targets and hidden not in targets
        counts["away_from_proposal"] += hidden in targets and shown not in targets
    return {"games": len(games), **counts}


def synthetic_nights(count):
    """Fresh synthetic evidence only. No saved player names, speech, or real night logs."""
    from backend.agent_memory import ActorMemoryService
    from backend.engine.game import WerewolfGame
    from backend.engine.models import EventType
    from backend.engine.models import Phase

    for index in range(count):
        game = WerewolfGame(seed=1801 + index, player_count=9, game_id=f"night-probe-{index}")
        game.initialize()
        state = game.state
        wolves = sorted((p for p in state.players if p.alignment.value == "wolf"), key=lambda p: p.seat)
        targets = [p for p in state.players if p not in wolves]
        if index % 2:
            state.day, state.phase = 1, Phase.DAY_VOTE
            game._log(EventType.VOTE_CAST, "public", {"voter_id": targets[-1].id, "target_id": wolves[0].id})
        state.day, state.phase = 1 + index % 2, Phase.NIGHT_WOLF_ACTION
        for n, other in enumerate(wolves[:-1]):
            offset = n if index % 3 == 2 else 0
            target = targets[(index + offset) % len(targets)]
            game._log(
                EventType.NIGHT_ACTION,
                "private",
                {
                    "kind": "wolf_attack_vote",
                    "actor_id": other.id,
                    "target_id": target.id,
                },
                visible_to=[p.id for p in wolves],
            )
        actor = wolves[-1]
        req = game.decision_adapter.build_request(
            state,
            actor,
            game.visibility.for_player(state, actor.id),
            "WOLF_TEAM_VOTE",
            agent_definition_id="pack-probe",
            agent_profile={"persona": actor.persona},
            deadline_ms=180_000,
        )
        yield ActorMemoryService().prepare(req)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshots", type=Path, nargs="*")
    parser.add_argument("--synthetic", type=int, choices=range(1, 101), metavar="N")
    add_route(parser, required=True)
    design = parser.add_mutually_exclusive_group()
    design.add_argument(
        "--factorial",
        action="store_true",
        help="Cross proposal masking and option reversal, four calls per opportunity",
    )
    design.add_argument(
        "--probe-order", action="store_true", help="Keep proposals visible and only reverse action options"
    )
    args = parser.parse_args(argv)
    if bool(args.snapshots) == bool(args.synthetic) or (args.siliconflow and args.snapshots):
        parser.error("Supply --synthetic N, or snapshots with --local-port only")
    with probe_client(parser, args) as client:
        result = run(args, client)
        print(json.dumps({**provenance(args, client), **result}, indent=2))


def run(args, client):
    from backend.agent_harness import AgentHarness

    def choose(req, *, reveal=True, reverse_options=False):
        req = replace(req, budget=replace(req.budget, deadline_ms=180_000))
        result = AgentHarness(PackPlanner(client, reveal=reveal, reverse_options=reverse_options)).run(req)
        action = result.action
        if (
            not action
            or result.status != "completed"
            or (args.factorial and (action.metadata.get("repair_used") or action.metadata.get("syntax_recovered")))
            or any(
                action.metadata.get(key)
                for key in ("policy_overridden", "fallback", "fallback_used", "safe_degradation_used")
            )
        ):
            return None
        seats = {p["id"]: p["seat"] for p in req.information_state.observation["players"]}
        return seats.get(action.parameters.get("target_id"))

    design, experiment = "post-pruning-mask-v1", compare
    if args.factorial:
        design, experiment = "proposal-by-order-v1", compare_factorial
    elif args.probe_order:
        design, experiment = "option-order-v1", compare_order
    requests = synthetic_nights(args.synthetic) if args.synthetic else samples(args.snapshots)
    return {"source": "synthetic" if args.synthetic else "history", "design": design, **experiment(requests, choose)}


if __name__ == "__main__":
    main()
