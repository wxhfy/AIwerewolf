"""The witch sees only the legal menu, both when weighing and using potions."""

from dataclasses import replace

import pytest

from backend.agent_harness import AgentHarness
from backend.agent_memory import ActorMemoryService
from backend.domains.werewolf.planner import LLMActionPlanner
from backend.engine.models import Phase
from backend.engine.models import Role
from tests.test_seer_disclosure import Scripted
from tests.test_vote_preview import table


def witch_turn(*, spent=False, victim=1, guard=None, size=9):
    game, players = table(size)
    witch = next(p for p in players.values() if p.role == Role.WITCH)
    game.state.phase = Phase.NIGHT_WITCH_ACTION
    game.state.day = 1
    game.state.night_actions.wolf_target_id = players[victim].id
    game.state.night_actions.guard_target_id = players[guard].id if guard else None
    game.state.abilities.witch_heal_used = spent
    req = game.decision_adapter.build_request(
        game.state, witch, game.visibility.for_player(game.state, witch.id), "WITCH", agent_definition_id="test"
    )
    return ActorMemoryService().prepare(req), players


def pick(value):
    return {"option_id": value, "response": {}, "reasoning": "已核对"}


def choose(req, *answers, tools=False):
    client = Scripted("先看刀口和误伤风险。", *map(pick, answers), tools=tools)
    result = AgentHarness(LLMActionPlanner(client, input_token_budget=12000)).run(req)
    assert result.status == "completed"
    return result.action, client.calls


def test_witch_reuses_the_same_legal_seats_in_assessment_and_final_without_forcing_a_save():
    req, players = witch_turn()
    req = replace(req, knowledge_context=({"source": "track_c", "version": "advice-v2", "content": ["注意误伤"]},))
    action, calls = choose(req, "witch:hold")
    assert len(calls) == 2
    assert action.action_type == "witch_hold" and not action.metadata["policy_overridden"]
    assert calls[0][1]["action_options"] == calls[1][1]["action_options"]
    for system, wire, _ in calls:
        assert "刀口" in system and "同守同救" not in system
        assert all(p.id not in str(wire) for p in players.values())
        ctx = wire["decision_context"]
        assert not ctx["inferences"] and ctx["external_knowledge"][0]["content"] == ["注意误伤"]
        assert "witch:save:1" in {o["option_id"] for o in wire["action_options"]}
        assert len(wire["action_options"]) == len(req.action_space.options)
    assert calls[1][1]["decision_context"]["current_task"]["prior_reflections"] == ["先看刀口和误伤风险。"]


@pytest.mark.parametrize("fix", [True, False])
def test_save_and_poison_is_a_single_selection_bound_to_both_original_targets(fix):
    req, players = witch_turn()
    victim = next(p for p in players.values() if p.role == Role.WITCH)
    poison = next(s for s in players if s not in (1, victim.seat))
    correct = f"witch:save:1:poison:{poison}"
    answers = [f"witch:save:1:poison:{victim.seat}", correct] if fix else [correct]
    action, calls = choose(req, *answers)
    assert action.action_type == "witch_save_and_poison"
    assert action.parameters == {"save_target_id": players[1].id, "poison_target_id": players[poison].id}
    assert action.metadata["repair_used"] == fix
    if fix:
        assert correct in calls[-1][1]["legal_options"] and answers[0] not in calls[-1][1]["legal_options"]


def test_spent_antidote_hides_the_attack_and_guard_choice_in_both_prompts():
    req, _ = witch_turn(spent=True, size=12, guard=1)
    for _, wire, _ in choose(req, "witch:hold")[1]:
        assert all("save" not in o["option_id"] for o in wire["action_options"])
    messages = []
    for victim, guard in ((1, 1), (1, 2), (2, 1)):
        request, _ = witch_turn(spent=True, size=12, victim=victim, guard=guard)
        _, calls = choose(request, "witch:hold")
        assert all("同守同救" in system for system, _, _ in calls)
        messages.append([(system, body) for system, body, _ in calls])
    assert messages[0] == messages[1] == messages[2]


def test_witch_tool_clients_keep_original_ids():
    req, players = witch_turn()
    saved = "witch:save:" + players[1].id
    action, calls = choose(req, saved, tools=True)
    assert action.option_id == saved
    assert saved in [o["option_id"] for o in calls[1][1]["action_options"]]


def test_witch_advice_matches_real_attack_rules_without_revealing_a_hidden_role():
    from backend.engine.models import Alignment

    for size in range(7, 13):
        game, players = table(size)
        game.state.phase = Phase.NIGHT_WOLF_ACTION
        for actor in players.values():
            if actor.alignment != Alignment.WOLF:
                continue
            view = game.visibility.for_player(game.state, actor.id)
            request = game.decision_adapter.build_request(
                game.state, actor, view, "WOLF_TEAM_VOTE", agent_definition_id="test"
            )
            assert {o.parameters["target_id"] for o in request.action_space.options} == {
                p.id for p in players.values() if p.alignment != Alignment.WOLF
            }

    for size, guarded in ((9, False), (12, True)):
        request, players = witch_turn(size=size)
        victim = next(p for p in players.values() if p.role == Role.VILLAGER)
        request, _ = witch_turn(size=size, victim=victim.seat)
        action, calls = choose(request, "witch:hold")
        assert action.action_type == "witch_hold" and not action.metadata["policy_overridden"]
        for system, _, _ in calls:
            assert f"刀口是{victim.seat}号" in system and "狼队不能袭击队友" in system
            assert "村民" not in system
            assert ("同守同救" in system) == guarded
            assert ("无人守护" in system) == (not guarded)
            assert ("witch:save:" in system) == (not guarded)

    request, _ = witch_turn(spent=True)
    for system, _, _ in choose(request, "witch:hold")[1]:
        assert "刀口是" not in system and "witch:save:" not in system


def test_witch_knows_when_the_legal_rescue_is_for_herself():
    _, players = table(9)
    witch = next(p for p in players.values() if p.role == Role.WITCH)
    request, _ = witch_turn(victim=witch.seat)
    action, calls = choose(request, f"witch:save:{witch.seat}")
    assert action.action_type == "witch_save" and not action.metadata["policy_overridden"]
    assert all("解药可以自救" in system for system, _, _ in calls)
