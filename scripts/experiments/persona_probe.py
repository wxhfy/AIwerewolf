"""Compare four minds in matched synthetic daylight turns.

By default only check the compact model inputs. Supply --model with either
--local-port or --siliconflow to probe a model. No model scores, game wins or human ratings
are inferred from wording differences. Nothing is stored in the match database.
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import replace

from backend.agent_harness import AgentHarness
from backend.agent_harness import PlannerContext
from backend.agent_memory import ActorMemoryService
from backend.domains.werewolf.capabilities import CHALLENGE_SKILL
from backend.domains.werewolf.capabilities import build_skill_registry
from backend.domains.werewolf.context import focused_speech_payload
from backend.domains.werewolf.discussion import QUESTION
from backend.domains.werewolf.discussion import directly_addressed
from backend.domains.werewolf.personas import MIND_POOL
from backend.domains.werewolf.planner import LLMActionPlanner
from backend.engine.game import WerewolfGame
from backend.engine.models import EventType
from backend.engine.models import Phase
from backend.engine.rules import DEFAULT_ROLE_SET
from scripts.experiments.probe_client import add_route
from scripts.experiments.probe_client import probe_client
from scripts.experiments.probe_client import provenance

MINDS = {"bold": MIND_POOL[0], "cautious": MIND_POOL[2], "analytical": MIND_POOL[1], "selective": MIND_POOL[3]}
ROLES = tuple(dict.fromkeys(DEFAULT_ROLE_SET))


def scenario(index):
    game = WerewolfGame(seed=701 + index, player_count=7)
    game.initialize()
    state = game.state
    actor = next(p for p in state.players if p.role == ROLES[index % len(ROLES)])
    others = [p for p in state.players if p.id != actor.id]
    speaker, voter = others[:2] if index % 2 == 0 else others[1::-1]
    state.day, state.phase = 1, Phase.DAY_VOTE
    game._log(EventType.VOTE_CAST, "public", {"voter_id": voter.id, "target_id": actor.id})
    state.day, state.phase = 2, Phase.DAY_SPEECH
    line = f"{others[2].seat}号的理由没讲透，我还不敢信。"
    game._log(EventType.CHAT_MESSAGE, "public", {"actor_id": speaker.id, "speech": line})
    req = game.decision_adapter.build_request(
        state,
        actor,
        game.visibility.for_player(state, actor.id),
        "TALK",
        agent_definition_id="persona-probe",
        agent_profile={"persona": actor.persona},
        deadline_ms=180_000,
    )
    return ActorMemoryService().prepare(req), speaker.seat, voter.seat


def inspect_answer(action, speaker, voter):
    if action is None:
        return {"excluded": "no_action"}
    meta = action.metadata
    if meta.get("fallback_used") or meta.get("safe_degradation_used"):
        return {"excluded": "fallback"}
    if meta.get("repair_used"):
        return {"excluded": "repaired"}
    if meta.get("speech_rewritten") or meta.get("speech_repetition_repaired"):
        return {"excluded": "rewritten"}
    speech = action.response.get("speech", "")
    question = bool(QUESTION.search(speech))
    return {
        "to_voter": question and directly_addressed(speech, voter, ""),
        "to_speaker": question and directly_addressed(speech, speaker, ""),
        "asks_vote": question and bool(re.search("投谁|投给谁|票给谁|选谁|投哪|落票", speech)),
        "asks_check": question and bool(re.search("核实|验证|怎么查|核对|证实", speech)),
        "asks_counter": question and bool(re.search("反例|推翻|改判|改口|改变", speech)),
    }


def run(cases, client=None):
    skills = build_skill_registry()
    harness = (
        AgentHarness(LLMActionPlanner(client, temperature=0, input_token_budget=12000), skills=skills)
        if client
        else None
    )
    report = {"contexts": cases, "inference": client is not None, "distinct_cues": [], "actions": []}
    for i in range(cases):
        req, speaker, voter = scenario(i)
        ctx = PlannerContext(2, 180_000, (), skills.catalog(req), (skills.load(CHALLENGE_SKILL, req),), (), ())
        fixed, cues = None, set()
        names = list(MINDS)
        # Rotate presentation order; no generation history is shared.
        for offset in range(len(names)):
            name = names[(i + offset) % len(names)]
            persona = {**req.agent_profile["persona"], **MINDS[name]}
            scoped = replace(req, agent_profile={"persona": persona})
            wire = focused_speech_payload(
                LLMActionPlanner._prompt_payload(
                    scoped, ctx, input_token_budget=12000, fixed_parts=("AIWEREWOLF_HARNESS_DECISION",)
                )
            )
            cues.add(wire.pop("speaking_turn"))
            if fixed is not None and fixed != wire:
                raise ValueError("Evidence, voice or legal actions changed within a matched turn")
            fixed = wire
            if harness:
                result = harness.run(scoped)
                action = result.action if result.status == "completed" else None
                report["actions"].append(
                    {
                        "case": i,
                        "role": req.domain_metadata["role"],
                        "mind": name,
                        **inspect_answer(action, speaker, voter),
                    }
                )
        report["distinct_cues"].append(len(cues))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=int, default=6)
    add_route(parser)
    args = parser.parse_args(argv)
    if args.cases < 1:
        parser.error("Use a positive case count")
    with probe_client(parser, args) as client:
        result = run(args.cases, client)
        print(json.dumps({**provenance(args, client), **result}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
