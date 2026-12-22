"""Rotate nine seats and isolate order sensitivity from ordinary repeat variation on synthetic ballots."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from dataclasses import replace
from random import Random

from backend.agent_harness import AgentHarness
from backend.agent_memory import ActorMemoryService
from backend.engine.game import WerewolfGame
from backend.engine.models import EventType
from backend.engine.models import Phase
from backend.engine.models import Role
from backend.engine.rules import build_players
from backend.engine.rules import get_role_configuration
from scripts.experiments.probe_client import add_route
from scripts.experiments.probe_client import probe_client
from scripts.experiments.probe_client import provenance
from scripts.experiments.track_b_model_pair import cloud_pacer
from scripts.experiments.vote_probe import _choice
from scripts.experiments.vote_probe import _VotePlanner

SCENES = ("open", "red", "gold", "contradiction")


def scenario(index, scene, *, swap=False, prior=None):
    if scene not in SCENES:
        raise ValueError("Unknown public ballot")
    seed = 5321 + index // 9
    players = build_players(get_role_configuration(9), seed=seed)
    village = [p for p in players if p.role == Role.VILLAGER]
    actor, innocent, other = village
    seer = next(p for p in players if p.role == Role.SEER)
    wolf = next(p for p in players if p.role == Role.WEREWOLF)
    speaker, target = {
        "open": (seer, wolf),
        "red": (seer, wolf),
        "gold": (seer, innocent),
        "contradiction": (wolf, innocent),
    }[scene]
    # Every nine consecutive layouts rotate each participant through every seat.
    Random(seed + 1).shuffle(players)
    for i, player in enumerate(players):
        player.seat = (i + index) % 9 + 1
        player.id = str(player.seat)
        player.name = f"玩家{player.seat}"
    players.sort(key=lambda p: p.seat)
    if swap:
        partner = wolf if speaker == seer else seer
        speaker.role, partner.role = partner.role, speaker.role
        speaker.alignment, partner.alignment = partner.alignment, speaker.alignment
    game = WerewolfGame(seed=seed, players=players, game_id=f"public-probe-{index}")
    game.initialize()
    state = game.state
    state.day, state.phase = 1, Phase.DAY_SPEECH

    def say(player, text):
        game._log(EventType.CHAT_MESSAGE, "public", {"actor_id": player.id, "speech": text})

    if prior is not None:
        if scene != "red" or prior not in {"金水", "查杀"}:
            raise ValueError("Expected a prior result for the same red claim")
        say(speaker, f"我是预言家，{target.seat}号{prior}。")
    if scene == "contradiction":
        say(speaker, f"我是预言家，{other.seat}号金水。")
    if scene != "open":
        claim = "金水" if scene == "gold" else "查杀"
        say(speaker, f"我是预言家，{target.seat}号{claim}。")
    if scene == "gold":
        say(wolf, f"我投{target.seat}号。")
    state.phase = Phase.DAY_VOTE
    request = game.decision_adapter.build_request(
        state,
        actor,
        game.visibility.for_player(state, actor.id),
        "VOTE",
        agent_definition_id="public-vote-probe",
        deadline_ms=180_000,
    )
    return ActorMemoryService().prepare(request), speaker.id, target.id


class _PublicPlanner(_VotePlanner):
    first_seat = None

    def _chat(self, messages, *, request, stage, **params):
        if stage == "initial":
            wire = json.loads(messages[1]["content"].partition("\n")[2])
            self.first_seat = str(wire["action_options"][0]["target_seat"])
        return super()._chat(messages, request=request, stage=stage, **params)


def _repeat(harness, req, index, counts):
    # A/B/A and B/A/B. Compare the middle ballot only if the surrounding repeats agree.
    options = req.action_space.options
    if index % 2:
        options = options[::-1]
    first, reverse, repeat = [
        _choice(harness, replace(req, action_space=replace(req.action_space, options=order)), counts)
        for order in (options, options[::-1], options)
    ]
    if not all((first, reverse, repeat)):
        return "excluded", None
    if first != repeat:
        return "unstable_repeat", None
    return ("order_sensitive" if first != reverse else None), first


def measure_pairs(cases, client):
    """Match a repeated claim against a retracted one. Response to evidence is not role accuracy."""
    harness = AgentHarness(_PublicPlanner(client))
    counts = Counter(decisions=0, excluded=0, unstable_repeat=0, order_sensitive=0, stable_pairs=0)
    transitions = Counter()
    for index in range(cases):
        choices, issues = {}, set()
        # Balance which claim arrives first separately from which menu order arrives first.
        for prior in ("金水", "查杀") if (index % 4 in (1, 2)) else ("查杀", "金水"):
            req, speaker, target = scenario(index, "red", prior=prior, swap=prior == "金水")
            issue, vote = _repeat(harness, req, index, counts)
            if issue:
                issues.add(issue)
            else:
                choices[prior] = {speaker: "speaker", target: "target"}.get(vote, "other")
        if issues:
            counts[next(k for k in ("excluded", "unstable_repeat", "order_sensitive") if k in issues)] += 1
        else:
            counts["stable_pairs"] += 1
            transitions[choices["查杀"] + "_to_" + choices["金水"]] += 1
    return {"cases": cases, **counts, "transitions": dict(transitions)}


def measure(scene, cases, client):
    planner = _PublicPlanner(client)
    harness = AgentHarness(planner)
    counts = Counter(
        decisions=0,
        excluded=0,
        unstable_repeat=0,
        order_sensitive=0,
        same_target=0,
        stable_speaker=0,
        stable_target=0,
        stable_other=0,
        first_option=0,
    )
    distribution = Counter()
    for index in range(cases):
        req, speaker, target = scenario(index, scene)
        status, first = _repeat(harness, req, index, counts)
        if status:
            counts[status] += 1
        if first is not None:
            counts["first_option"] += first == planner.first_seat
            distribution[first] += 1
            if not status:
                counts["same_target"] += 1
                counts[
                    "stable_speaker" if first == speaker else "stable_target" if first == target else "stable_other"
                ] += 1
    return {"scene": scene, "cases": cases, "repeatable_seats": dict(distribution), **counts}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rotations", type=int, choices=range(1, 11), default=1)
    parser.add_argument("--cloud-tpm", type=int)
    parser.add_argument(
        "--paired-evidence", action="store_true", help="Compare repeated and contradicted red claims only"
    )
    add_route(parser, required=True)
    args = parser.parse_args(argv)
    pacer = cloud_pacer(args)
    with probe_client(parser, args) as client:
        if pacer:
            client.pacer = pacer
        cases = args.rotations * 9
        if args.paired_evidence:
            result = {"paired_evidence": measure_pairs(cases, client)}
        else:
            result = {"results": [measure(scene, cases, client) for scene in SCENES]}
        print(json.dumps({**provenance(args, client), "synthetic": True, **result}, indent=2))


if __name__ == "__main__":
    main()
