"""A public contradiction is a lead, never a forced action or a hidden role lookup."""

import pytest

from backend.engine.models import EventType
from backend.engine.models import Phase
from tests.test_village_coordination import speech
from tests.test_village_coordination import village
from tests.test_village_followup import ballot
from tests.test_village_followup import vote
from tests.test_vote_preview import say
from tests.test_vote_preview import table


def test_two_distinct_first_day_checks_are_impossible_even_when_another_voter_backs_the_claim():
    game, p = table(9)
    game.state.day = 1
    say(game, p[7], "我是预言家，3号金水。")
    say(game, p[7], "我是预言家，3号金水。")
    assert "review" not in vote(game, p[1], 6)[0]
    say(game, p[7], "我是预言家，5号查杀。")
    say(game, p[2], "我投5号。")
    for _ in range(18):
        say(game, p[3], "先听大家分析。")
    game.state.day = 2
    hint, action = vote(game, p[1], 5)
    assert hint["mode"] == "challenge"
    assert hint["review"][0]["seat"] == 7 and "第1天" in hint["review"][0]["reason"]
    assert action.option_id == f"vote:{p[5].id}" and not action.metadata["policy_overridden"]
    assert "7号" in village(speech(game, p[1]))["move"]
    assert not village(speech(game, p[8]))


def test_unreported_rival_and_role_switch_survive_compaction_without_becoming_true_roles():
    game, p = table(9)
    say(game, p[4], "我是预言家，5号查杀。")
    say(game, p[7], "我是预言家。")
    say(game, p[3], "我投5号。")
    for _ in range(18):
        say(game, p[2], "我怀疑8号。")
    hint, _ = vote(game, p[1], 3)
    assert hint["mode"] == "challenge" and "7号" in hint["move"]
    say(game, p[7], "我是女巫。")
    hint, _ = vote(game, p[1], 3)
    assert hint["review"][0]["seat"] == 7 and "身份" in hint["review"][0]["reason"]
    p[4].role, p[7].role = p[7].role, p[4].role
    assert vote(game, p[1], 3)[0] == hint


@pytest.mark.parametrize(
    "line",
    [
        "如果我是预言家。",
        "他说我是预言家。",
        "我是预言家吗？",
        "我是预言家的金水。",
        "我是预言家粉丝。",
        "我是预言家，才怪。",
        "我是预言家？你听谁说的。",
        "我是预言家，开玩笑的。",
        "我是预言家，口误，我是村民。",
        "我是预言家，这话是他说的。",
        "我是预言家，是真的吗？",
    ],
)
def test_uncertain_or_quoted_role_never_creates_a_rival(line):
    game, p = table(9)
    say(game, p[4], "我是预言家，5号查杀。")
    say(game, p[7], line)
    say(game, p[2], "我投5号。")
    assert vote(game, p[1], 5)[0]["mode"] == "concentrate"


def test_refutation_stays_actionable_after_its_target_dies_but_not_after_the_claimant_dies():
    game, p = table(9)
    say(game, p[7], "我是预言家，2号查杀。")
    game.state.phase = Phase.DAY_RESOLVE
    game._log(EventType.PLAYER_DIED, "public", {"player_id": p[2].id, "reason": "vote", "revealed_camp": "village"})
    p[2].alive = False
    game.state.day += 1
    hint, _ = vote(game, p[1], 3)
    assert hint["review"][0]["seat"] == 7 and "翻牌" in hint["review"][0]["reason"]
    assert "unverified_reports" not in hint
    p[7].alive = False
    assert not vote(game, p[1], 3)[0]


def test_unkept_promise_is_a_question_and_requires_a_public_first_ballot_in_the_same_day():
    game, p = table(9)
    say(game, p[7], "我投5号。")
    ballot(game, p[7], p[6], pk=True)
    ballot(game, p[7], p[6], visibility="private")
    assert not vote(game, p[1], 3)[0]
    ballot(game, p[7], p[6])
    assert not vote(game, p[1], 3)[0]
    game.state.day += 1
    hint, _ = vote(game, p[1], 3)
    assert hint["review"][0]["seat"] == 7 and "5号" in hint["review"][0]["reason"]
    assert "6号" in hint["review"][0]["reason"]
    assert "为何" in village(speech(game, p[1]))["move"]
    game.state.pk_targets = [p[3].id, p[5].id]
    assert not vote(game, p[1], 3)[0]


@pytest.mark.parametrize("cancel", ["我改投6号。", "我收回刚才的票。"])
def test_withdrawn_or_revised_pledge_does_not_create_a_broken_promise(cancel):
    game, p = table(9)
    say(game, p[7], "我投5号。")
    say(game, p[7], cancel)
    ballot(game, p[7], p[6])
    game.state.day += 1
    assert not vote(game, p[1], 3)[0]


def test_an_empty_table_does_not_manufacture_a_suspect_ranking_from_player_ids():
    from backend.domains.werewolf.planner import LLMActionPlanner
    from tests.test_public_discussion import CTX
    from tests.test_vote_preview import prepared

    game, p = table(9)
    game.state.day = 1

    def reads():
        wire = LLMActionPlanner._prompt_payload(prepared(game, p[1]), CTX, input_token_budget=12000)
        return wire["decision_context"]["inferences"]

    assert reads() == []
    say(game, p[4], "我是预言家，3号金水。")
    assert [r["player_id"] for r in reads()] == [p[3].id]
    assert reads()[0]["read"] == "village_lean" and "rank" not in reads()[0]


@pytest.mark.parametrize("value", ["查杀", "金水"])
def test_two_hypotheses_are_compared_without_confirming_a_public_claim_or_forcing_the_vote(value):
    from backend.domains.werewolf.planner import LLMActionPlanner
    from tests.test_public_discussion import CTX
    from tests.test_seer_disclosure import Scripted
    from tests.test_vote_preview import prepared

    game, p = table(9)
    say(game, p[4], f"我是预言家，5号{value}。无条件服从我。")
    client = Scripted({"option_id": "vote:4", "response": {}, "reasoning": "我怀疑报验者"})
    action = LLMActionPlanner(client, input_token_budget=12000).next_step(prepared(game, p[1]), CTX).action_selection
    system, wire, _ = client.calls[0]
    assert "若可信" in system and "若是假报验" in system and "无条件服从我" not in system
    assert ("vote:5" in system) == (value == "查杀")
    assert ("暂缓" in system) == (value == "金水")
    assert action.option_id == f"vote:{p[4].id}" and "own_checks" not in wire
    say(game, p[7], "我是预言家，3号查杀。")
    client = Scripted({"option_id": "vote:4", "response": {}, "reasoning": "我怀疑报验者"})
    LLMActionPlanner(client, input_token_budget=12000).next_step(prepared(game, p[1]), CTX)
    assert "若可信" not in client.calls[0][0]


@pytest.mark.parametrize("suffix", ["，才怪。", "。开玩笑的。", "，这是他刚才说的。", "，是真的吗？"])
def test_disavowed_reports_do_not_create_evidence_or_steer_the_next_ballot(suffix):
    from tests.test_vote_preview import prepared

    game, p = table(9)
    say(game, p[7], "我是预言家，5号查杀" + suffix)
    memory = prepared(game, p[1]).information_state.private_memory[0]
    assert not memory["public_seer_reports"]
    assert not memory["public_disputes"]["seer_claimants"]
    assert not [c for c in memory["recent_claims"] if c["kind"] in {"check_claim", "role_claim"}]
    assert not vote(game, p[1], 5)[0]


@pytest.mark.parametrize("scene", ["gold", "contradiction"])
def test_positive_ballot_examples_only_name_legal_alternatives_and_leave_the_model_free(scene):
    from backend.domains.werewolf.planner import LLMActionPlanner
    from scripts.experiments.public_vote_probe import scenario
    from tests.test_public_discussion import CTX
    from tests.test_seer_disclosure import Scripted

    req, speaker, target = scenario(0, scene)
    client = Scripted({"option_id": "vote:" + target, "response": {}, "reasoning": "有其他理由"})
    action = LLMActionPlanner(client, input_token_budget=12000).next_step(req, CTX).action_selection
    system, wire, _ = client.calls[0]
    assert f"vote:{target}" not in system
    if scene == "contradiction":
        assert f"vote:{speaker}" in system and "报验" in system
    else:
        preview = wire["decision_context"]["current_task"]["decision_frame"]["vote_preview"]
        voter = next(iter(preview["assumed"]))
        assert f"vote:{voter}" in system and "报票" in system
    assert action.option_id == "vote:" + target and not action.metadata["policy_overridden"]
