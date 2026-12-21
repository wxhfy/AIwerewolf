"""Actor-local evidence from a real nine-seat table reaches speech and vote without directing either."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from backend.agent_memory import ActorMemoryService
from backend.domains.werewolf.capabilities import CHALLENGE_SKILL
from backend.domains.werewolf.context import focused_speech_payload
from backend.domains.werewolf.context_budget import ContextTokenBudgetManager
from backend.domains.werewolf.planner import LLMActionPlanner
from backend.engine.models import EventType
from backend.engine.models import Phase
from backend.engine.models import Role
from tests.test_night_seat_choices import Capture
from tests.test_public_discussion import CTX
from tests.test_vote_preview import frame
from tests.test_vote_preview import prepared
from tests.test_vote_preview import say
from tests.test_vote_preview import table


def private_check(game, seer, target, wolf=True):
    game.state.phase = Phase.NIGHT_SEER_ACTION
    game._log(
        EventType.PRIVATE_INFO,
        "private",
        {"kind": "seer_result", "target_id": target.id, "is_wolf": wolf},
        visible_to=[seer.id],
    )


def speech(game, actor):
    game.state.phase = Phase.DAY_SPEECH
    req = game.decision_adapter.build_request(
        game.state, actor, game.visibility.for_player(game.state, actor.id), "TALK", agent_definition_id="test"
    )
    ctx = replace(CTX, loaded_skills=(SimpleNamespace(name=CHALLENGE_SKILL, instructions="test"),))
    return focused_speech_payload(
        LLMActionPlanner._prompt_payload(ActorMemoryService().prepare(req), ctx, input_token_budget=6000)
    )


def village(payload):
    return frame(payload).get("village", {})


def test_private_check_is_an_optional_seat_based_move_for_the_seer_alone_after_memory_compaction():
    game, p = table(9)
    assert p[4].role == Role.SEER
    game.state.day = 1
    private_check(game, p[4], p[5])
    game.state.day = 2
    private_check(game, p[4], p[3], False)
    for _ in range(14):
        say(game, p[2], "我还没想好。")
    payload = speech(game, p[4])
    hint = village(payload)
    assert hint["own_check"] == {"night": 1, "target_seat": 5, "result": "查杀"}
    assert "可保留" in hint["move"] and "预言家" in hint["move"]
    assert "报验" in payload["speaking_turn"] and "用“2号" not in payload["speaking_turn"]
    for observer in (p[1], p[5]):
        other = speech(game, observer)
        assert not village(other)
        assert "seer_result" not in str(other)
    p[5].alive = False
    assert village(speech(game, p[4]))["own_check"] == {"night": 2, "target_seat": 3, "result": "金水"}


@pytest.mark.parametrize(
    "line", ["我是预言家，第2夜我验了5号，是查杀。", "我跳预言家，昨晚查了五号，是狼人。", "我是预言家。5号查杀。"]
)
def test_declared_check_outlives_recent_claims_and_reaches_both_wires_as_a_claim_only(line):
    game, p = table(9)
    say(game, p[4], line)
    for _ in range(16):
        say(game, p[6], "怀疑9号。")
    req = prepared(game, p[1])
    assert not any(c["kind"] == "check_claim" for c in req.information_state.private_memory[0]["recent_claims"])
    assert not req.information_state.private_memory[0]["confirmed_private_facts"]
    payload = speech(game, p[1])
    reports = village(payload)["unverified_reports"]
    assert len(reports) == 1
    assert (reports[0]["speaker_seat"], reports[0]["target_seat"], reports[0]["claim"]) == (4, 5, "查杀")
    assert "核实" in village(payload)["move"] and "报验" in payload["speaking_turn"]
    client = Capture("vote:3")
    choice = LLMActionPlanner(client, input_token_budget=6000).next_step(req, CTX).action_selection
    wire = client.calls[0][0]
    assert village(wire)["unverified_reports"] == reports
    assert "集中" in village(wire)["move"] and "own_checks" not in wire
    assert choice.option_id == f"vote:{p[3].id}" and not choice.metadata["policy_overridden"]
    assert not village(speech(game, p[7]))


@pytest.mark.parametrize(
    "line",
    [
        "如果我是预言家，5号是查杀。",
        "他说我是预言家，5号是查杀。",
        "我是预言家，听说5号是查杀。",
        "我是预言家，5号是查杀吗？",
        "我是预言家，5号和6号都是查杀。",
        "我是预言家，5号不是查杀。",
        "5号是查杀。",
        "我是预言家，4号查杀。",
    ],
)
def test_ambiguous_or_unattributed_reports_never_trigger_coordination(line):
    game, p = table(9)
    say(game, p[4], line)
    assert not village(speech(game, p[1]))


def test_fake_claim_and_true_claim_get_equal_treatment_until_observer_can_refute_them():
    game, p = table(9)
    say(game, p[7], "我是预言家，1号查杀。")
    say(game, p[4], "我是预言家，5号查杀。")
    accused = village(speech(game, p[1]))
    observer = village(speech(game, p[3]))
    assert "对跳" in observer["move"]
    assert {r["speaker_seat"] for r in observer["unverified_reports"]} == {4, 7}
    assert "与本人身份冲突" in str(accused) and "与本人身份冲突" not in str(observer)
    p[4].role, p[7].role = p[7].role, p[4].role
    assert village(speech(game, p[3])) == observer


def test_retraction_conflicting_reports_and_private_messages_cannot_be_used_as_lone_confirmations():
    game, p = table(9)
    game._log(
        EventType.CHAT_MESSAGE,
        "private",
        {"actor_id": p[7].id, "speech": "我是预言家，5号查杀。"},
        visible_to=[p[1].id],
    )
    assert not village(speech(game, p[1]))
    say(game, p[4], "我是预言家，5号查杀。")
    say(game, p[4], "我撤回对5号的查杀。")
    assert not village(speech(game, p[1]))
    say(game, p[7], "我是预言家，3号金水。")
    say(game, p[7], "我是预言家，3号查杀。")
    assert "前后矛盾" in str(village(speech(game, p[1])))


def test_answering_an_addressed_question_takes_precedence_over_opening_a_new_challenge():
    game, p = table(9)
    say(game, p[4], "我是预言家，5号查杀。")
    say(game, p[6], "1号，你为什么怀疑3号？")
    payload = speech(game, p[1])
    assert "回答6号" in payload["speaking_turn"] and "报验" not in payload["speaking_turn"]


def test_vote_hints_never_reintroduce_an_ineligible_runoff_target_or_a_dead_seat():
    game, p = table(9)
    say(game, p[4], "我是预言家，5号查杀。")
    game.state.pk_targets = [p[2].id, p[6].id]
    assert not village(LLMActionPlanner._prompt_payload(prepared(game, p[1]), CTX))
    game.state.pk_targets = []
    p[5].alive = False
    assert not village(speech(game, p[1]))


@pytest.mark.parametrize(
    "line", ["我跳预言家，查杀5号。", "我是预言家，5号是我的查杀。", "我是预言家，昨晚验了5号，他是狼。"]
)
def test_report_word_order_does_not_change_or_duplicate_the_evidence(line):
    game, p = table(9)
    say(game, p[4], line)
    hint = village(speech(game, p[1]))
    assert [r["target_seat"] for r in hint["unverified_reports"]] == [5]
    req = prepared(game, p[1])
    assert len([c for c in req.information_state.private_memory[0]["recent_claims"] if c["kind"] == "check_claim"]) == 1


@pytest.mark.parametrize(
    "line",
    [
        "我是预言家，5号是狼。",
        "我是预言家，5号是好人。",
        "我是预言家，昨晚验了5号是狼吗？",
        "我是预言家，5号查杀，6号金水。",
        "我是预言家，5号查杀，哦不，5号金水。",
    ],
)
def test_do_not_elevate_a_read_or_an_ambiguous_check_to_a_direct_report(line):
    game, p = table(9)
    say(game, p[4], line)
    assert not village(speech(game, p[1]))


@pytest.mark.parametrize(
    ("camp", "visibility", "reason", "change"),
    [
        ("wolf", "public", "vote", 1),
        ("village", "public", "vote", -1),
        (None, "public", "vote", 0),
        ("wolf", "private", "vote", 0),
        ("wolf", "public", "night", 0),
    ],
)
def test_only_public_exile_revelation_confirms_or_refutes_a_report_once(camp, visibility, reason, change):
    game, p = table(9)
    say(game, p[4], "我是预言家，5号查杀。")
    say(game, p[4], "我是预言家，5号查杀。")
    game.state.phase = Phase.DAY_RESOLVE
    game._log(
        EventType.PLAYER_DIED,
        visibility,
        {"player_id": p[5].id, "reason": reason, "revealed_camp": camp},
        visible_to=[p[1].id] if visibility == "private" else None,
    )
    p[5].alive = False
    game.state.day = 3
    say(game, p[4], "我是预言家，7号查杀。")
    req = prepared(game, p[1])
    memory = req.information_state.private_memory[0]
    trust = next(r["trust"] for r in memory["relationships"] if r["player_id"] == p[4].id)
    assert (trust > 0) - (trust < 0) == change
    report = village(speech(game, p[1]))["unverified_reports"][0]
    assert report.get("prior_reveal") == {1: "先前报验与公开翻牌一致", -1: "先前报验与公开翻牌冲突", 0: None}[change]
    assert "own_check" not in frame(LLMActionPlanner._prompt_payload(req, CTX))


def test_reporting_an_observer_as_wolf_still_matters_for_their_own_vote():
    game, p = table(9)
    say(game, p[7], "我是预言家，1号查杀。")
    req = prepared(game, p[1])
    hint = village(LLMActionPlanner._prompt_payload(req, CTX))
    assert "与本人身份冲突" in str(hint) and "自投" in hint["move"]


def test_a_retraction_cancels_repeated_testimony_and_a_later_withdrawal_does_not_revive_it():
    game, p = table(9)
    for line in ["我是预言家，5号查杀。", "我是预言家，5号查杀。", "我撤回对5号的查杀。"]:
        say(game, p[4], line)
    assert not village(speech(game, p[1]))


def test_public_report_cannot_be_misplaced_under_a_users_nickname():
    game, p = table(9)
    p[2].name = "5号"
    say(game, p[4], "我是预言家，昨晚我验了5号，查杀。")
    assert village(speech(game, p[1]))["unverified_reports"][0]["target_seat"] == 5


def test_competing_reports_keep_a_voice_for_each_claimant():
    game, p = table(9)
    say(game, p[6], "我是预言家，2号金水。")
    for target in (3, 7, 8, 9):
        say(game, p[4], f"我是预言家，{target}号查杀。")
    reports = village(speech(game, p[1]))["unverified_reports"]
    assert len(reports) <= 3
    assert {r["speaker_seat"] for r in reports} == {4, 6}


def test_negative_check_not_counted_again_as_a_wolf_claim():
    game, p = table(9)
    say(game, p[4], "我是预言家，昨晚查验了3号是非狼人。")
    req = prepared(game, p[1])
    claims = req.information_state.private_memory[0]["recent_claims"]
    assert [c["value"] for c in claims if c["kind"] == "check_claim"] == ["village"]


def test_private_check_on_a_publicly_questioned_seer_stays_seat_addressable_without_prompting_a_counterquestion():
    game, p = table(9)
    private_check(game, p[4], p[5])
    say(game, p[2], "4号，你昨晚验了谁？")
    payload = speech(game, p[4])
    assert "回答2号" in payload["speaking_turn"]
    assert "报验" not in payload["speaking_turn"]
    assert village(payload) == {"own_check": {"night": 2, "target_seat": 5, "result": "查杀"}}


def test_fallback_does_not_choose_to_disclose_a_private_check_on_the_players_behalf():
    game, p = table(9)
    private_check(game, p[4], p[5])
    game.state.phase = Phase.DAY_SPEECH
    req = game.decision_adapter.build_request(
        game.state, p[4], game.visibility.for_player(game.state, p[4].id), "TALK", agent_definition_id="test"
    )
    prepared_req = ActorMemoryService().prepare(req)
    fallback = LLMActionPlanner._fallback_selection(prepared_req, "unavailable", "unavailable")
    line = fallback.response["speech"]
    assert line and "预言家" not in line and "查杀" not in line and p[5].name not in line


@pytest.mark.parametrize(
    "line", ["我是预言家，第2夜我验了5号，是查杀。5号，你怎么解释？", "我还没决定。我想听听今天谁愿意先报票。"]
)
def test_a_valid_model_decision_to_report_or_hold_is_preserved_verbatim(line):
    from tests.test_reply_grounding import play

    game, p = table(9)
    private_check(game, p[4], p[5])
    game.state.phase = Phase.DAY_SPEECH
    req = game.decision_adapter.build_request(
        game.state, p[4], game.visibility.for_player(game.state, p[4].id), "TALK", agent_definition_id="test"
    )
    chosen, calls = play(ActorMemoryService().prepare(req), line)
    assert len(calls) == 1 and chosen.response["speech"] == line
    assert not chosen.metadata["speech_rewritten"] and not chosen.metadata["fallback_used"]


def test_accusers_and_accused_get_distinct_questions_while_the_target_is_still_available():
    game, p = table(9)
    say(game, p[4], "我是预言家，5号查杀。")
    game.state.phase = Phase.DAY_SPEECH
    req = game.decision_adapter.build_request(
        game.state, p[1], game.visibility.for_player(game.state, p[1].id), "TALK", agent_definition_id="test"
    )
    req = ActorMemoryService().prepare(req)

    def move(courage):
        actor = replace(req, agent_profile={"persona": {"courage": courage}})
        return village(LLMActionPlanner._prompt_payload(actor, CTX))["move"]

    assert "问5号" in move("bold") and "问4号" in move("cautious")
    assert move("bold") != move("cautious")


def test_tiny_prompt_budget_drops_the_entire_optional_hint_without_changing_actions():
    game, p = table(9)
    say(game, p[4], "我是预言家，5号查杀。")
    req = prepared(game, p[1])
    full = LLMActionPlanner._prompt_payload(req, CTX, input_token_budget=15000)
    assert village(full)
    manager = ContextTokenBudgetManager()
    minimal = {
        "action_options": full["action_options"],
        "decision_context": {"current_task": {"decision_frame": {"village": village(full)}}},
    }
    small = manager.fit(minimal, input_token_budget=manager.estimate(minimal) + manager.MANIFEST_RESERVE_TOKENS - 1)
    assert not village(small)
    assert small["action_options"] == full["action_options"]
