"""Hold the legal action space and public evidence fixed while swapping only the actor's mind."""

from dataclasses import replace

import pytest

from backend.domains.werewolf.capabilities import CHALLENGE_SKILL
from backend.domains.werewolf.personas import MIND_POOL
from backend.domains.werewolf.planner import LLMActionPlanner
from tests.test_public_discussion import CTX
from tests.test_public_discussion import ballot
from tests.test_public_discussion import request
from tests.test_public_discussion import talk


def prompt(req, mind, *, skilled=True):
    from types import SimpleNamespace

    ctx = replace(CTX, loaded_skills=(SimpleNamespace(name=CHALLENGE_SKILL, instructions="test"),)) if skilled else CTX
    scoped = replace(req, agent_profile={"persona": mind})
    return LLMActionPlanner._prompt_payload(scoped, ctx, input_token_budget=6000)


def test_same_visible_facts_change_the_challenge_not_the_options_or_prior_facts():
    req = request(ballot(1, "id3", "id1"), talk(2, "id2", "我觉得4号没说清楚。", day=2))
    bold, wary, personal = [prompt(req, MIND_POOL[i]) for i in (0, 2, 3)]
    assert "2号" in bold["speaking_turn"] and "落票" in bold["speaking_turn"]
    assert "我投" in bold["speaking_turn"] and "我投" not in wary["speaking_turn"]
    assert "2号" in wary["speaking_turn"] and "核实" in wary["speaking_turn"]
    assert "3号" in personal["speaking_turn"] and "放逐票" in personal["speaking_turn"]
    for payload in (wary, personal):
        assert payload["action_options"] == bold["action_options"]
        assert payload["decision_context"] == bold["decision_context"]


@pytest.mark.parametrize(
    "vote",
    [
        ballot(1, "id3", "id1", phase="DAY_BADGE_ELECTION"),
        ballot(1, "id3", "id4"),
        ballot(1, "id3", "id1", day=3),
        ballot(1, "id3", "id1", visibility="private"),
        ballot(1, "id3", "id1", vote_weight=12),
    ],
)
def test_only_a_prior_public_vote_against_the_player_creates_a_grudge(vote):
    req = request(vote, talk(2, "id2", "4号没讲透。", day=2))
    cue = prompt(req, MIND_POOL[3])["speaking_turn"]
    assert "反例" in cue and "放逐票的理由" not in cue


def test_recent_grudge_does_not_mistake_pk_for_first_round_or_address_the_dead():
    req = request(
        ballot(1, "id4", "id1"), ballot(2, "id3", "id1", is_pk_vote=True), talk(3, "id2", "4号没讲透。", day=2)
    )
    cue = prompt(req, MIND_POOL[3])["speaking_turn"]
    assert "3号" in cue and "加赛" in cue.split("可核对的明票")[0]
    req.information_state.observation["players"][2]["alive"] = False
    assert "反例" in prompt(req, MIND_POOL[3])["speaking_turn"]


@pytest.mark.parametrize("line", ["1号，为什么要听4号的？", "1号说的依据很弱。", "4号，解释一下理由吗？"])
def test_pending_response_or_third_party_question_takes_priority(line):
    req = request(ballot(1, "id3", "id1"), talk(2, "id2", line, day=2))
    assert prompt(req, MIND_POOL[3])["speaking_turn"] == prompt(req, MIND_POOL[0])["speaking_turn"]


def test_role_changes_the_public_test_but_does_not_introduce_a_hidden_fact_or_new_target():
    cues = set()
    for role in ("Seer", "Witch", "Guard", "Villager", "Hunter", "Werewolf"):
        req = request(talk(2, "id2", "我觉得4号没讲透。", day=2), role=role)
        cue = prompt(req, MIND_POOL[2])["speaking_turn"]
        assert "问2号" in cue and "核实" in cue
        assert not any(word in cue for word in ("查验", "昨晚", "毒药", "同伴", "队友"))
        cues.add(cue)
    assert len(cues) == 6


def test_unskilled_public_discussion_is_an_unchanged_control():
    req = request(ballot(1, "id3", "id1"), talk(2, "id2", "4号没讲透。", day=2))
    assert (
        prompt(req, MIND_POOL[3], skilled=False)["speaking_turn"]
        == prompt(req, MIND_POOL[0], skilled=False)["speaking_turn"]
    )


def test_probe_matches_inputs_and_does_not_call_model_by_default():
    from scripts.experiments.persona_probe import run

    report = run(6)
    assert report["contexts"] == 6 and report["inference"] is False
    assert report["distinct_cues"] == [4] * 6
    assert report["actions"] == []


def test_probe_excludes_repaired_answers_from_unassisted_personality_counts():
    from backend.agent_harness.contracts import ResolvedAction
    from scripts.experiments.persona_probe import inspect_answer

    line = "3号，昨天你投我的那张票，现在还坚持吗？"
    action = ResolvedAction("talk", "talk", {}, {"speech": line}, "", {})
    assert inspect_answer(action, 2, 3)["to_voter"]
    assert inspect_answer(replace(action, metadata={"repair_used": True}), 2, 3) == {"excluded": "repaired"}
    assert inspect_answer(replace(action, metadata={"speech_rewritten": True}), 2, 3) == {"excluded": "rewritten"}
    assert inspect_answer(replace(action, metadata={"fallback_used": True}), 2, 3) == {"excluded": "fallback"}
    assert not inspect_answer(replace(action, response={"speech": "我有些怀疑3号。"}), 2, 3)["to_voter"]


def test_eight_player_minds_are_seeded_independently_of_roles():
    from backend.engine.game import WerewolfGame
    from backend.engine.models import Role

    def roster(seed):
        players = WerewolfGame(seed=seed, player_count=8).state.players
        return [(p.role, p.name, tuple(p.persona[k] for k in MIND_POOL[0])) for p in players]

    assert roster(31) == roster(31)
    seer_minds = {mind for seed in range(1, 61) for role, _, mind in roster(seed) if role == Role.SEER}
    assert len(seer_minds) >= 6


def test_prepared_match_restores_saved_minds_instead_of_dealing_them_again():
    from backend.application.matches.spec import MatchExecutionSpec
    from backend.engine.game import WerewolfGame

    prepared = MatchExecutionSpec.from_game(
        WerewolfGame(seed=31, player_count=8), room_id="test", seed=31, agent_type="llm", rule_pack_id="wolfcha-default"
    ).to_dict()
    # Reproduce a match prepared by a different shuffler.
    for player, mind in zip(prepared["players"], MIND_POOL):
        player["persona"].update(mind)
    spec = MatchExecutionSpec.from_dict(prepared)
    restored = WerewolfGame(seed=spec.seed, players=spec.build_players(), sampled_personas=spec.personas)
    for player, saved in zip(restored.state.players, spec.players, strict=True):
        assert player.persona == saved["persona"]
        assert player.role.value == saved["role"]


def test_skilled_player_answers_a_direct_criticism_before_starting_another_challenge():
    req = request(
        ballot(1, "id3", "id1"),
        talk(2, "id2", "1号说的依据很弱。", day=2),
        talk(3, "id4", "我跟上一位意见不一样。", day=2),
    )
    for mind in MIND_POOL:
        cue = prompt(req, mind)["speaking_turn"]
        assert "2号提到了你" in cue and "先正面解释" in cue
        assert "点名问3号" not in cue and "让他具体解释" not in cue


def test_personality_challenge_makes_the_opening_addressee_explicit():
    req = request(ballot(1, "id3", "id1"), talk(2, "id2", "我觉得4号没说清楚。", day=2))
    for idx, seat in enumerate([2, 2, 2, 3]):
        assert f"用“{seat}号，”开头" in prompt(req, MIND_POOL[idx])["speaking_turn"]


def test_persona_cli_siliconflow_route_is_explicit_and_has_no_snapshot_input(monkeypatch, capsys):
    import json

    from scripts.experiments import persona_probe

    monkeypatch.setenv("SILICONFLOW_API_KEY", "fixture-test-value")
    monkeypatch.setenv("SILICONFLOW_BASE_URL", "https://example.invalid")
    model = "Qwen/Qwen2.5-7B-Instruct"

    def verify(cases, client):
        assert cases == 1 and client.model == model and client.provider == "siliconflow"
        assert client.base_url == "https://api.siliconflow.cn/v1"
        assert client.supports_tool_calling is False
        return {"inference": True}

    monkeypatch.setattr(persona_probe, "run", verify)
    persona_probe.main(["--cases", "1", "--siliconflow", "--model", model])
    out = capsys.readouterr().out
    assert json.loads(out)["provider"] == "siliconflow" and "fixture-test-value" not in out
    monkeypatch.delenv("SILICONFLOW_API_KEY")
    for flags in [["--siliconflow", "--model", model], ["--siliconflow", "--model", "Pro/unknown"], ["--model", model]]:
        with pytest.raises(SystemExit):
            persona_probe.main(flags)


def test_free_discussion_cue_does_not_assign_an_unrelated_ballot_to_the_addressee():
    req = request(ballot(1, "id3", "id1"), talk(2, "id2", "我觉得4号没说清楚。", day=2))
    bold = prompt(req, MIND_POOL[0])
    assert "现在" in bold["speaking_turn"] and "投谁" in bold["speaking_turn"]
    assert "3号投给了1号" not in bold["speaking_turn"]
    assert bold["decision_context"]["current_task"]["discussion"]["ballots"][0]["fact"] == "3号投给了1号"


@pytest.mark.parametrize(
    "question", ["现在就落票，你投谁？", "今天你会投给哪位？", "你这轮准备投几号？", "你打算把票给谁？"]
)
def test_live_vote_questions_ask_for_an_intention_even_with_yesterdays_ballot(question):
    from backend.domains.werewolf.discussion import reply_checks

    req = request(ballot(1, "id1", "id3"), talk(2, "id2", "1号，" + question, day=2))
    payload = prompt(req, MIND_POOL[0])
    cue = payload["speaking_turn"]
    discussion = payload["decision_context"]["current_task"]["discussion"]
    instruction = reply_checks(payload["reply_to"]["text"], discussion, 1)
    assert "投票意向" in cue and "我投" in cue and "还没决定" in cue
    assert "投票意向" in instruction and "核对你本人的票" not in instruction
    assert "当时的取舍" not in cue and "第1天" not in cue
    assert not discussion["ballots"]
    assert req.information_state.visible_history[0]["payload"]["target_id"] == "id3"


@pytest.mark.parametrize(
    "question",
    [
        "昨天你投谁？",
        "今天警长选举你投谁？",
        "你刚才说今天投谁？",
        "现在告诉我，昨天你投给谁？",
        "如果3号改口，你今天投谁？",
    ],
)
def test_past_or_conditional_vote_questions_do_not_prompt_a_current_pledge(question):
    from backend.domains.werewolf.discussion import reply_checks
    from backend.domains.werewolf.discussion import reply_focus

    assert "投票意向" not in reply_focus(question) + reply_checks(question, {"speeches": [], "ballots": []}, 1)


def test_current_pledge_keeps_one_prior_public_statement_but_no_future_or_private_evidence():
    req = request(
        talk(1, "id4", "3号一直在改口。", day=2),
        talk(2, "id1", "我也想听3号解释。", day=2),
        talk(3, "id3", "私下的夜谈。", day=2, visibility="private"),
        talk(4, "id2", "1号，现在就落票，你投谁？", day=2),
        talk(5, "id3", "之后才有的说法。", day=2),
    )
    payload = prompt(req, MIND_POOL[0])
    discussion = payload["decision_context"]["current_task"]["discussion"]
    assert [s["seq"] for s in discussion["speeches"]] == [1]
    assert discussion["prior_reply"]["seq"] == 2
    assert payload["reply_to"]["seq"] == 4


@pytest.mark.parametrize(
    "prior,day,dead,expected",
    [
        ("我投三号。", 2, False, 3),
        ("我投3号。", 1, False, None),
        ("我投3号。", 2, True, None),
        ("如果他改口，我投3号。", 2, False, None),
        ("我投1号。", 2, False, None),
        ("我投10号。", 2, False, None),
        ("我投3号。", 2, False, 3),
    ],
)
def test_answer_anchors_only_to_own_live_current_day_pledge(prior, day, dead, expected):
    req = request(talk(1, "id1", prior, day=day), talk(2, "id2", "1号，现在就落票，你投谁？", day=2))
    if dead:
        req.information_state.observation["players"][2]["alive"] = False
    cue = prompt(req, MIND_POOL[0])["speaking_turn"]
    assert ("你本轮已公开说要投3号" in cue) == bool(expected)
    if expected:
        assert "改投" in cue and "还没决定" not in cue


@pytest.mark.parametrize(
    "followup,expected",
    [
        ("我还想听听2号的意见。", 3),
        ("我改投4号。", 4),
        ("我不投3号了。", None),
        ("我收回刚才的票。", None),
        ("我不投4号。", 3),
        ("我投4号，我投3号。", None),
        ("我想听" * 50 + "我改投4号。", None),
    ],
)
def test_followup_keeps_only_current_unambiguous_day_pledge(followup, expected):
    req = request(
        talk(1, "id1", "我投3号。", day=2),
        talk(2, "id1", followup, day=2),
        talk(3, "id1", "我投2号。", visibility="private", day=2),
        talk(4, "id2", "1号，现在就落票，你投谁？", day=2),
    )
    payload = prompt(req, MIND_POOL[0])
    prior = payload["decision_context"]["current_task"]["discussion"]["prior_reply"]
    assert prior.get("pledged_seat") == expected
    if expected:
        assert prior["seq"] == (1 if expected == 3 else 2)
        assert f"你本轮已公开说要投{expected}号" in payload["speaking_turn"]
