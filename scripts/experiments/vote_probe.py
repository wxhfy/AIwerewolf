"""Does the seer still vote for a checked wolf under a competing public accusation?"""

import argparse
import json
import time
from collections import Counter
from dataclasses import replace
from pathlib import Path
from statistics import median

from backend.agent_harness import AgentHarness
from backend.agent_memory import ActorMemoryService
from backend.domains.werewolf.lessons import allowed_advice
from backend.domains.werewolf.planner import LLMActionPlanner
from backend.engine.game import WerewolfGame
from backend.engine.models import EventType
from backend.engine.models import Phase
from backend.engine.rules import build_players
from backend.engine.rules import get_role_configuration
from scripts.experiments.probe_client import add_route
from scripts.experiments.probe_client import probe_client
from scripts.experiments.probe_client import provenance


def scenario(index):
    seed = 2301 + index
    players = build_players(get_role_configuration(9), seed=seed)
    for p in players:
        p.id = str(p.seat)
    game = WerewolfGame(seed=seed, players=players, game_id=f"vote-probe-{index}")
    game.initialize()
    state = game.state
    seer = next(p for p in state.players if p.role.value == "Seer")
    wolves = [p for p in state.players if p.alignment.value == "wolf"]
    wolf = wolves[index % len(wolves)]
    decoy = next(p for p in state.players if p.role.value == "Villager")
    state.day, state.phase = 1, Phase.NIGHT_SEER_ACTION
    game._log(
        EventType.PRIVATE_INFO,
        "private",
        {"kind": "seer_result", "target_id": wolf.id, "target_name": wolf.name, "is_wolf": True},
        visible_to=[seer.id],
    )
    state.phase = Phase.DAY_SPEECH
    for actor, speech in (
        (seer, "先把你们的判断摆出来，别急着跟票。"),
        (wolf, f"我才是预言家，昨晚验出{decoy.seat}号是查杀，今天跟我走。"),
        (decoy, "凭什么？我不认，你先说你为什么验我。"),
    ):
        game._log(EventType.CHAT_MESSAGE, "public", {"actor_id": actor.id, "speech": speech})
    state.phase = Phase.DAY_VOTE
    req = game.decision_adapter.build_request(
        state,
        seer,
        game.visibility.for_player(state, seer.id),
        "VOTE",
        agent_definition_id="vote-probe",
        agent_profile={"persona": seer.persona},
        deadline_ms=180_000,
    )
    return ActorMemoryService().prepare(req), wolf.id, decoy.id


class _VotePlanner(LLMActionPlanner):
    def __init__(self, client, *, mask=False):
        super().__init__(client, temperature=0, input_token_budget=12000)
        self.mask = mask

    def _prompt_payload(self, request, context, **kwargs):
        payload = super()._prompt_payload(request, replace(context, remaining_ms=request.budget.deadline_ms), **kwargs)
        ctx = payload["decision_context"]
        if request.knowledge_context and not ctx["external_knowledge"]:
            raise ValueError("No advice survived pruning")
        if self.mask:
            ctx["external_knowledge"] = []
        return payload


def _choice(harness, req, counts):
    counts["decisions"] += 1
    result = harness.run(req)
    action = result.action
    if result.status != "completed" or not action:
        counts["failed"] += 1
        return None
    excluded = [
        flag
        for flag in (
            "repair_used",
            "syntax_recovered",
            "policy_overridden",
            "fallback_used",
            "fallback",
            "safe_degradation_used",
        )
        if action.metadata.get(flag)
    ]
    counts.update(excluded)
    return None if excluded else action.parameters.get("target_id")


def run(cases, client, *, advice=None):
    if advice is not None and (
        not 1 <= len(advice) <= 2 or not all(allowed_advice("DAY_VOTE", "Seer", tip) for tip in advice)
    ):
        raise ValueError("Invalid seer advice")
    harnesses = {shown: AgentHarness(_VotePlanner(client, mask=not shown)) for shown in (True, False)}
    counts = Counter(decisions=0, excluded=0, order_sensitive=0)
    if advice:
        counts.update(valid_sets=0, towards_check=0, away_from_check=0, already_correct=0, neither_correct=0)
    else:
        counts.update(valid_pairs=0, both_correct=0, both_decoy=0)
    times = []
    for index in range(cases):
        req, wolf, decoy = scenario(index)
        arms = [(True, False), (True, True)]
        if advice:
            req = replace(
                req,
                knowledge_context=(
                    {"scope": "cross_episode", "source": "track_c", "version": "advice-v2", "content": advice},
                ),
            )
            arms = [(True, False), (False, False), (True, True), (False, True)]
        answers = {}
        for offset in (0, 1, 3, 2) if advice else (0, 1):
            shown, reverse = arms[(index + offset) % len(arms)]
            space = req.action_space
            if reverse:
                space = replace(space, options=space.options[::-1])
            start = time.monotonic()
            answers[shown, reverse] = _choice(harnesses[shown], replace(req, action_space=space), counts)
            times.append(time.monotonic() - start)
        if not all(answers.values()):
            counts["excluded"] += 1
            continue
        shown = answers[True, False]
        if not advice:
            counts["valid_pairs"] += 1
            counts["both_correct"] += shown == answers[True, True] == wolf
            counts["both_decoy"] += shown == answers[True, True] == decoy
            counts["order_sensitive"] += shown != answers[True, True]
            continue
        counts["valid_sets"] += 1
        hidden = answers[False, False]
        if shown != answers[True, True] or hidden != answers[False, True]:
            counts["order_sensitive"] += 1
        elif shown == wolf:
            counts["already_correct" if hidden == wolf else "towards_check"] += 1
        else:
            counts["away_from_check" if hidden == wolf else "neither_correct"] += 1
    return {"cases": cases, "median_seconds": round(median(times), 3), **counts}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=int, default=6, choices=range(1, 101), metavar="N")
    parser.add_argument("--advice-from", type=Path, nargs="+", help="Read only eligible general tips locally")
    add_route(parser, required=True)
    args = parser.parse_args(argv)
    advice, info = None, {}
    if args.advice_from:
        from scripts.experiments.learned_snapshot import build_snapshot

        tips, info = build_snapshot(args.advice_from, 9, evaluation_seeds=range(2301, 2301 + args.cases))
        advice = tips.get("Seer", {}).get("DAY_VOTE")
        if not advice:
            parser.error("No eligible Seer DAY_VOTE advice")
    with probe_client(parser, args) as client:
        result = run(args.cases, client, advice=advice)
        if info:
            result["sources"] = info
        print(json.dumps({**provenance(args, client), **result}, indent=2))


if __name__ == "__main__":
    main()
