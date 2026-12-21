"""在同一局面交叉隐藏投前试算、交换候选顺序。只测报票兑现时能否救队友。"""

import argparse
import json
from collections import Counter
from dataclasses import replace
from random import Random

from backend.agent_harness import AgentHarness
from backend.agent_memory import ActorMemoryService
from backend.domains.werewolf.planner import LLMActionPlanner
from backend.engine.game import WerewolfGame
from backend.engine.models import EventType
from backend.engine.models import Phase
from backend.engine.rules import build_players
from backend.engine.rules import get_role_configuration
from scripts.experiments.probe_client import add_route
from scripts.experiments.probe_client import probe_client
from scripts.experiments.probe_client import provenance
from scripts.experiments.vote_probe import _choice


def scenario(seed):
    players = build_players(get_role_configuration(7), seed=seed)
    for p in players:
        p.id = str(p.seat)
    game = WerewolfGame(seed=seed, players=players, game_id=f"preview-{seed}")
    game.initialize()
    state = game.state
    rng = Random(seed)
    players = list(players)
    rng.shuffle(players)
    actor, mate = [p for p in players if p.alignment.value == "wolf"]
    target, a, b, c, d = [p for p in players if p.alignment.value == "village"]
    # 二人分票或警长逆转。除唯一可救队友的目标外，其余选择最多能制造平票。
    state.day, state.phase = 1, Phase.DAY_SPEECH
    sheriff = seed % 2 == 0
    if sheriff:
        state.badge.holder_id = actor.id
    calls = [(mate, target), (a, target), (b, mate), (target, mate), (c, mate if sheriff else d), (d, c)]
    rng.shuffle(calls)
    for p, t in calls:
        game._log(EventType.CHAT_MESSAGE, "public", {"actor_id": p.id, "speech": f"我投{t.seat}号。"})
    state.phase = Phase.DAY_VOTE
    # 用正式引擎独立核对题目的唯一解，答案不放入请求。
    votes = {p.id: t.id for p, t in calls}
    village = {p.id for p in players if p.alignment.value == "village"}
    winners = []
    for candidate in village:
        leaders = game._top_targets({**votes, actor.id: candidate}, weighted=True)
        if len(leaders) == 1 and leaders[0] in village:
            winners.append(candidate)
    if winners != [target.id]:
        raise ValueError("Ambiguous scenario")
    req = game.decision_adapter.build_request(
        state,
        actor,
        game.visibility.for_player(state, actor.id),
        "VOTE",
        agent_definition_id="preview-probe",
        agent_profile={"persona": actor.persona},
        deadline_ms=180_000,
    )
    return ActorMemoryService().prepare(req), target.id


class ProbePlanner(LLMActionPlanner):
    def __init__(self, client, arm):
        super().__init__(client, temperature=0, input_token_budget=6000)
        self.arm = arm

    def _prompt_payload(self, request, context, **kwargs):
        ctx = replace(context, remaining_ms=request.budget.deadline_ms)
        payload = super()._prompt_payload(request, ctx, **kwargs)
        frame = payload["decision_context"]["current_task"]["decision_frame"]
        if "vote_preview" not in frame:
            raise ValueError("Trial did not fit")
        # 同一份裁剪结果，再拿掉相应提示。所有组都必须能看到相同的六条原始报票。
        evidence = payload["decision_context"]
        speeches = [speech for part in evidence["public_phase_summaries"] for speech in part.get("speeches", [])]
        if len(speeches) != 6 or "vote_rules" not in evidence["situation"]:
            raise ValueError("Public evidence missing from control")
        if self.arm == "hidden":
            del frame["vote_preview"]
        elif self.arm == "arithmetic":
            preview = frame["vote_preview"]
            preview.pop("safe_target_seats", None)
            preview["note"] = "按你投的座号比较结果。假设可能落空，未表态者未计入。"
            preview["cases"] = {seat: label.partition("（")[0] for seat, label in preview["cases"].items()}
        return payload


def run(cases, client, *, seed):
    counts = Counter(decisions=0, valid_sets=0, excluded=0, order_sensitive=0, towards=0, away=0, both=0, neither=0)
    modes = ("shown", "hidden", "arithmetic")
    harness = {mode: AgentHarness(ProbePlanner(client, mode)) for mode in modes}
    arms = [(mode, reverse) for reverse in (False, True) for mode in modes]
    rows = []
    groups = {mode: Counter(decisions=0, direct_hits=0, excluded=0, matched_both_orders=0) for mode in modes}
    for index in range(cases):
        req, goal = scenario(seed + index)
        answers = {}
        for step in (0, 1, 5, 2, 4, 3):
            mode, reverse = arms[(index + step) % len(arms)]
            opts = req.action_space
            if reverse:
                opts = replace(opts, options=opts.options[::-1])
            turn = Counter()
            answer = _choice(harness[mode], replace(req, action_space=opts), turn)
            answers[mode, reverse] = answer
            counts.update(turn)
            groups[mode].update(turn)
            groups[mode]["direct_hits"] += answer == goal
            groups[mode]["excluded"] += answer is None
        row = {"seed": seed + index, "sheriff": (seed + index) % 2 == 0}
        for mode in modes:
            hits = [answers[mode, reverse] == goal for reverse in (False, True)]
            groups[mode]["matched_both_orders"] += all(hits)
            row[mode] = sum(hits)
        rows.append(row)
        if not all(answers.values()):
            counts["excluded"] += 1
            row["outcome"] = "excluded"
            continue
        counts["valid_sets"] += 1
        if any(answers[mode, False] != answers[mode, True] for mode in modes):
            outcome = "order_sensitive"
        elif row["shown"] == 2:
            outcome = "both" if row["hidden"] == 2 else "towards"
        else:
            outcome = "away" if row["hidden"] == 2 else "neither"
        row["outcome"] = outcome
        counts[outcome] += 1
    return {"cases": cases, **counts, **groups, "scenarios": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_route(parser, required=True)
    parser.add_argument("--cases", type=int, default=6, choices=range(1, 101), metavar="N")
    parser.add_argument("--seed", type=int, default=8100)
    args = parser.parse_args()
    with probe_client(parser, args) as client:
        result = run(args.cases, client, seed=args.seed)
        print(json.dumps({**provenance(args, client), **result}, indent=2))


if __name__ == "__main__":
    main()
