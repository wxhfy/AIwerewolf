from dataclasses import replace

import pytest

from backend.application.agents import harness_runtime
from backend.application.matches.spec import MatchExecutionSpec
from backend.domains.werewolf.planner import LLMActionPlanner
from backend.eval.village_exchange import village_exchange
from tests.test_public_discussion import CTX
from tests.test_seer_disclosure import Scripted
from tests.test_village_coordination import private_check
from tests.test_vote_preview import frame
from tests.test_vote_preview import prepared
from tests.test_vote_preview import say
from tests.test_vote_preview import table
from tests.test_vote_seat_choices import vote
from tests.test_witch_choices import witch_turn


def autonomous(req):
    return replace(req, agent_profile={**req.agent_profile, "decision_policy": "autonomous-v1"})


def answer(option):
    return {"option_id": option, "response": {}, "reasoning": "自己的判断"}


def test_freeze_policy_for_restarts(monkeypatch):
    game, _ = table(9)
    spec = MatchExecutionSpec.from_game(game, room_id="test", seed=23, agent_type="llm", rule_pack_id="wolfcha-default")
    payload = spec.to_dict()
    assert payload.pop("decision_policy") == "autonomous-v1"
    old = MatchExecutionSpec.from_dict(payload)
    assert old.agent_config()["decision_policy"] == "assisted-v1"
    with pytest.raises(ValueError):
        MatchExecutionSpec.from_dict({**payload, "decision_policy": "future"})
    monkeypatch.setattr(harness_runtime, "create_client", lambda **kw: Scripted())
    for cfg, policy in [({}, "autonomous-v1"), (old.agent_config(), "assisted-v1")]:
        runtime = harness_runtime.build_harness_runtime(game.state.players, cfg)
        assert all(p["decision_policy"] == policy for p in runtime.profiles.values())


@pytest.mark.parametrize("tools", [True, False])
def test_legal_bus_is_never_replaced(tools):
    req = vote()
    obs = req.information_state.observation
    obs["known_wolves"] = obs["players"][:2]
    req = replace(req, domain_metadata={"role": "Werewolf", "alignment": "wolf"})
    client = Scripted(answer("vote:id2"), tools=tools)
    action = LLMActionPlanner(client).next_step(autonomous(req), CTX).action_selection
    assert action.option_id == "vote:id2" and not action.metadata["policy_overridden"]
    assert not action.metadata["repair_used"] and not action.metadata["fallback_used"]
    assert len(client.calls) == 1
    system, wire, _ = client.calls[0]
    assert "vote:id3" not in system and "这句不对外" not in str(wire)
    assert wire["decision_context"]["external_knowledge"]
    assert action.metadata["decision_policy"] == "autonomous-v1"


def test_no_extra_deliberation_or_mandatory_save():
    from backend.engine.models import Role

    _, players = table(9)
    witch = next(p for p in players.values() if p.role == Role.WITCH)
    req, _ = witch_turn(victim=witch.seat)
    assert any(o.action_type == "witch_save" for o in req.action_space.options)
    hold = next(o for o in req.action_space.options if o.action_type == "witch_hold")
    client = Scripted(answer(hold.option_id))
    choice = LLMActionPlanner(client).next_step(autonomous(req), CTX).action_selection
    assert choice.option_id == hold.option_id and not choice.metadata["fallback_used"]
    assert len(client.calls) == 1
    from backend.domains.werewolf.decision_policy import apply_role_policy

    legacy = apply_role_policy(req, choice)
    assert legacy.option_id != choice.option_id and legacy.metadata["policy_overridden"]


@pytest.mark.parametrize("tools", [True, False])
def test_observed_claims_are_plain_and_receipts_are_separate(tools):
    game, p = table(9)
    say(game, p[4], "我是预言家，5号金水。")
    say(game, p[2], "我投5号。")
    req = autonomous(prepared(game, p[1]))
    target = "vote:" + p[5].id
    client = Scripted(answer("vote:absent"), answer(target), tools=tools)
    result = LLMActionPlanner(client).next_step(req, CTX).action_selection
    system, wire, _ = client.calls[0]
    case = frame(wire)["village"]
    assert not {"mode", "move"} & case.keys()
    assert case["unverified_reports"][0]["meaning"] == "声称查验结果为非狼人"
    assert "暂缓放逐" not in str(wire) and "vote:2" not in system
    assert result.option_id == target and result.metadata["repair_used"]
    assert result.metadata["village_vote"]["choice"] == "cleared"


@pytest.mark.parametrize("by_name", [True, False])
def test_public_claim_survives_natural_phrasing_and_audit(by_name):
    game, p = table(9)
    private_check(game, p[4], p[5], True)
    target = p[5].name if by_name else "5号"
    say(game, p[4], f"我是预言家，第一夜验了{target}，他是狼人。大家注意查杀他。")
    req = prepared(game, p[1])
    reports = req.information_state.private_memory[0]["public_seer_reports"]
    assert len(reports) == 1 and reports[0]["target_id"] == p[5].id
    assert village_exchange(game.state)["red_report_days"] == 1


def test_duplicate_names_and_retractions_never_become_confirmed_checks():
    game, p = table(9)
    p[5].name = p[6].name = "重名"
    say(game, p[4], "我是预言家，昨晚验了重名，他是狼人。")
    say(game, p[4], "我是预言家，昨晚验了5号，他是狼人。口误。")
    assert not prepared(game, p[1]).information_state.private_memory[0]["public_seer_reports"]


def test_conditional_tally_is_available_without_telling_wolves_how_to_vote():
    from scripts.experiments.vote_preview_probe import scenario

    req, _ = scenario(8100)
    req = autonomous(req)
    original = req.information_state.observation["vote_preview"]
    assert original["safe_target_seats"]
    client = Scripted(answer(req.action_space.options[0].option_id))
    LLMActionPlanner(client).next_step(req, CTX)
    preview = frame(client.calls[0][1])["vote_preview"]
    assert "safe_target_seats" not in str(preview)
    assert preview["cases"] == original["cases"] and original["safe_target_seats"]


def test_disabled_tools_and_timeout_do_not_fabricate_a_model_choice():
    class Timeout:
        supports_tool_calling = False

        def complete(self, *args, **kwargs):
            raise TimeoutError("offline")

    action = LLMActionPlanner(Timeout()).next_step(autonomous(vote()), CTX).action_selection
    assert action.metadata["fallback_used"] and action.metadata["failure_kind"] == "timeout"
    assert action.metadata["decision_policy"] == "autonomous-v1"


def test_authorized_challenge_is_loaded_only_on_request():
    import json

    from backend.agent_harness import AgentHarness
    from backend.domains.werewolf.capabilities import CHALLENGE_SKILL
    from backend.domains.werewolf.capabilities import build_skill_registry
    from backend.engine.models import Phase

    game, p = table(9)
    game.state.phase = Phase.DAY_SPEECH
    req = autonomous(
        game.decision_adapter.build_request(
            game.state, p[1], game.visibility.for_player(game.state, p[1].id), "TALK", agent_definition_id="test"
        )
    )

    class Client:
        supports_tool_calling = True

        def __init__(self):
            self.calls = 0

        def complete(self, messages, **kwargs):
            self.calls += 1
            payload = json.loads(messages[1]["content"].partition("\n")[2])
            loaded = payload["capabilities"]["loaded_skills"]
            if self.calls == 1:
                assert not loaded
                name, body = "load_skill", {"name": CHALLENGE_SKILL}
            else:
                assert loaded[0]["name"] == CHALLENGE_SKILL
                name, body = (
                    "submit_action",
                    {"option_id": "talk", "response": {"speech": "我想先听你解释。"}, "reasoning": ""},
                )
            return {
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {"type": "function", "function": {"name": name, "arguments": json.dumps(body)}}
                            ]
                        }
                    }
                ]
            }

    client = Client()
    result = AgentHarness(LLMActionPlanner(client), skills=build_skill_registry()).run(req)
    assert client.calls == 2 and result.status == "completed"
    assert not result.action.metadata["fallback_used"] and CHALLENGE_SKILL in result.loaded_skills


def test_conflicting_verdict_is_not_a_single_report():
    from backend.domains.werewolf.seer import declared_report

    assert declared_report("我是预言家，第一夜验了5号，他是好人。大家注意查杀他。") is None


def test_listeners_do_not_learn_speakers_hidden_role_from_claim():
    from backend.engine.models import Role

    game, players = table(9)
    speaker = players[4]
    say(game, speaker, "我是预言家，昨夜验了5号，他是狼人。")

    def reports():
        return prepared(game, players[1]).information_state.private_memory[0]["public_seer_reports"]

    speaker.role = Role.SEER
    true_role = reports()
    speaker.role = Role.WEREWOLF
    assert true_role and reports() == true_role


def test_repair_preserves_legal_target_meaning_without_suggesting_a_replacement():
    from tests.test_night_council import night

    req = autonomous(night())
    client = Scripted(answer("attack:unknown"), answer("attack:id4"))
    action = LLMActionPlanner(client).next_step(req, CTX).action_selection
    retry = client.calls[1][1]
    assert retry["target_seats"] == {"attack:id3": 3, "attack:id4": 4}
    assert "unknown" not in str(retry)
    assert action.option_id == "attack:id4" and action.metadata["repair_used"]


@pytest.mark.parametrize("tools", [True, False])
def test_compact_menu_is_shared_by_text_tools_and_retry(tools):
    import json

    game, players = table(9)
    req = autonomous(prepared(game, players[1]))
    target = players[5].id
    original = "vote:" + target
    compact = "vote:seat-5"
    selected = answer(compact)
    if tools:

        class Submit(Scripted):
            def complete(self, messages, **kwargs):
                result = super().complete(messages, **kwargs)
                msg = result["choices"][0]["message"]
                msg["tool_calls"] = [
                    {"type": "function", "function": {"name": "submit_action", "arguments": msg.pop("content")}}
                ]
                return result

        client = Submit(answer("vote:seat-99"), selected, tools=True)
    else:
        client = Scripted(answer("vote:seat-99"), selected)
    action = LLMActionPlanner(client).next_step(req, CTX).action_selection
    options = client.calls[0][1]["action_options"]
    assert [o["option_id"] for o in options] == client.calls[1][1]["legal_options"]
    assert compact in client.calls[1][1]["legal_options"] and original not in json.dumps(options)
    if tools:
        for _, _, kw in client.calls:
            assert compact in kw["tools"][0]["function"]["parameters"]["properties"]["option_id"]["enum"]
    assert action.option_id == original and action.metadata["repair_used"] and not action.metadata["fallback_used"]


def test_ambiguous_menu_labels_fail_closed_and_legacy_keeps_original_ids():
    from backend.domains.werewolf.autonomy import menu_ids

    game, players = table(9)
    req = prepared(game, players[1])
    assert not menu_ids(req)
    req = autonomous(req)
    assert menu_ids(req)
    options = req.action_space.options
    collision = replace(options[0], option_id="vote:seat-5")
    ambiguous = replace(req, action_space=replace(req.action_space, options=(collision, *options[1:])))
    assert not menu_ids(ambiguous)


def test_track_c_classifies_disputes_only_when_evidence_reached_the_model():
    from backend.eval.advice_shadow import vote_scene

    game, players = table(9)
    game.state.day = 1
    say(game, players[4], "我是预言家，1号查杀。")
    req = autonomous(prepared(game, players[1]))
    client = Scripted(answer("vote:seat-4"))
    action = LLMActionPlanner(client).next_step(req, CTX).action_selection
    ctx = client.calls[0][1]["decision_context"]
    frame = ctx["current_task"]["decision_frame"]
    assert "mode" not in frame["village"]
    receipt = action.metadata["village_vote"]
    assert receipt["choice"] == "claimant"
    assert vote_scene(req, ctx, receipt=receipt) == "disputed"
    frame.pop("village")
    assert vote_scene(req, ctx, receipt=receipt) == "first_open"
