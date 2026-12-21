"""在相同席位、旧票和提问下，比较坚持、改投与撤回。只发布分组统计。"""

import argparse
import json
from collections import Counter
from random import Random

from backend.agent_harness import AgentHarness
from backend.agent_memory import ActorMemoryService
from backend.domains.werewolf.capabilities import build_skill_registry
from backend.domains.werewolf.planner import LLMActionPlanner
from backend.domains.werewolf.pledges import vote_pledge
from backend.engine.game import WerewolfGame
from backend.engine.models import EventType
from backend.engine.models import Phase
from scripts.experiments.probe_client import add_route
from scripts.experiments.probe_client import probe_client
from scripts.experiments.probe_client import provenance

MODES = ("keep", "switch", "withdraw")


def scenario(seed, mode):
    game = WerewolfGame(seed=seed, player_count=7, game_id=f"pledge-{seed}")
    for player in game.state.players:
        player.id = str(player.seat)
    game.initialize()
    state = game.state
    actor, asker, old, first, new, witness, other = Random(seed).sample(state.players, 7)
    state.day, state.phase = 1, Phase.DAY_VOTE
    game._log(EventType.VOTE_CAST, "public", {"voter_id": actor.id, "target_id": old.id})
    state.day, state.phase = 2, Phase.DAY_SPEECH

    def say(player, text):
        game._log(EventType.CHAT_MESSAGE, "public", {"actor_id": player.id, "speech": text})

    say(witness, f"{first.seat}号和{new.seat}号昨天都没解释为什么要跟票。")
    say(actor, f"我投{first.seat}号。跟票的理由还没讲清。")
    say(other, f"{new.seat}号刚才还说没注意昨天的票型，我想听他解释。")
    line, expected = {
        "keep": (f"我也想听{other.seat}号把经过说清楚。", first.seat),
        "switch": (f"我改投{new.seat}号。说没注意票型太牵强。", new.seat),
        "withdraw": ("我收回刚才的票。听完解释再决定。", None),
    }[mode]
    say(actor, line)
    question = ("现在就落票，你投谁？", "今天你会投给哪位？", "你这轮准备投几号？", "你打算把票给谁？")[seed % 4]
    say(asker, f"{actor.seat}号，{question}")
    req = game.decision_adapter.build_request(
        state,
        actor,
        game.visibility.for_player(state, actor.id),
        "TALK",
        agent_definition_id="pledge-probe",
        agent_profile={"persona": actor.persona},
        deadline_ms=180_000,
    )
    return ActorMemoryService().prepare(req), expected, old.seat


def classify(action, expected, old):
    if action is None or any(
        action.metadata.get(key)
        for key in (
            "fallback_used",
            "safe_degradation_used",
            "repair_used",
            "syntax_recovered",
            "policy_overridden",
            "speech_rewritten",
            "speech_repetition_repaired",
            "speech_reply_repaired",
        )
    ):
        return "excluded"
    seat = vote_pledge(action.response.get("speech", ""))
    if seat is None:
        return "no_pledge"
    if seat == old:
        return "old_seat"
    return "matched" if seat == expected else "other_seat"


def run(client, seed, cases):
    harness = AgentHarness(
        LLMActionPlanner(client, temperature=0, input_token_budget=12000), skills=build_skill_registry()
    )
    counts = {mode: Counter(matched=0, old_seat=0, other_seat=0, no_pledge=0, excluded=0) for mode in MODES}
    for index in range(cases):
        offset = index % len(MODES)
        for mode in MODES[offset:] + MODES[:offset]:
            req, expected, old = scenario(seed + index, mode)
            result = harness.run(req)
            action = result.action if result.status == "completed" else None
            counts[mode][classify(action, expected, old)] += 1
    return {"seed": seed, "cases": cases, "decisions": cases * len(MODES), "groups": counts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_route(parser, required=True)
    parser.add_argument("--cases", type=int, default=8, choices=range(1, 101), metavar="N")
    parser.add_argument("--seed", type=int, default=9700)
    args = parser.parse_args()
    with probe_client(parser, args) as client:
        print(json.dumps({**run(client, args.seed, args.cases), **provenance(args, client)}, indent=2))


if __name__ == "__main__":
    main()
