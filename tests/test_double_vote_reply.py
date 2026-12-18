"""Live replies and replay must agree on election and exile ballots within one sentence."""

import pytest

from backend.domains.werewolf.ballots import check_spoken_ballots
from backend.eval.speech_signals import speech_signals
from tests.test_public_discussion import ballot
from tests.test_public_discussion import request
from tests.test_public_discussion import talk
from tests.test_reply_grounding import play


def pair(election="id4", exile="id3", question="昨天警长选举你选了谁，放逐又想送走谁？", *extra):
    return request(
        dict(ballot(1, "id1", election, phase="DAY_BADGE_ELECTION"), id="badge"),
        dict(ballot(2, "id1", exile), id="exile"),
        *extra,
        talk(8, "id2", "1号，" + question, day=2),
    )


def evidence(req, line):
    info = req.information_state
    return speech_signals(line, "id1", info.observation["players"], info.visible_history, day=2)


@pytest.mark.parametrize(
    "req,answer,order",
    [
        (pair(), "第1天警长选举我投给了4号，第1天放逐我投给了3号。", ["badge", "exile"]),
        (
            pair("id3", "id4", "你昨天竞选时投谁，放逐环节又投谁？"),
            "第1天警长选举时我投给了3号，第1天放逐时我投给了4号。",
            ["badge", "exile"],
        ),
        (pair(), "昨天放逐时，我投给了3号，警长选举时，我投给了4号。", ["exile", "badge"]),
    ],
)
def test_both_public_votes_are_accepted_without_rewriting(req, answer, order):
    chosen, calls = play(req, answer)
    assert len(calls) == 1 and chosen.response["speech"] == answer
    assert not chosen.metadata["speech_rewritten"]
    assert evidence(req, answer)["grounded_event_ids"] == order


def test_misreported_round_is_repaired_using_only_the_conflicting_ballot():
    req = pair()
    bad = "昨天警长选举我投给了4号，昨天放逐我投给了4号。"
    good = "昨天警长选举我投给了4号，昨天放逐我投给了3号。"
    chosen, calls = play(req, bad, good)
    assert chosen.metadata["speech_vote_conflicts"] == ["exile"]
    assert chosen.metadata["speech_vote_repaired"] and chosen.response["speech"] == good
    assert len(calls) == 2


@pytest.mark.parametrize(
    "bad", ["昨天警长选举我投给了3号，昨天放逐我投给了4号。", "我昨天警长选举投给了4号。", "我得查下记录。"]
)
def test_unresolved_reply_uses_both_authoritative_votes_only_when_both_asked(bad):
    req = pair()
    action, calls = play(req, bad, bad)
    assert action.metadata["speech_rewritten"] and len(calls) == 2
    assert evidence(req, action.response["speech"])["grounded_event_ids"] == ["badge", "exile"]


@pytest.mark.parametrize(
    "extra",
    [
        dict(ballot(3, "id1", "id4", is_pk_vote=True), id="playoff"),
        dict(ballot(3, "id1", "id4"), id="duplicate"),
    ],
)
def test_unqualified_exile_is_not_resolved_despite_extra_round_or_duplicate(extra):
    req = pair("id4", "id3", "你昨天竞选和放逐分别投谁？", extra)
    line = "昨天警长选举我投给了4号，昨天放逐我投给了3号。"
    assert check_spoken_ballots(req, line) == ({}, True)
    assert evidence(req, line)["grounded_event_ids"] == ["badge"]
    action, _ = play(req, line, line)
    assert "投给了3号" not in action.response["speech"]


def test_hypothetical_and_unknown_ballots_do_not_create_new_facts():
    req = pair()
    assert check_spoken_ballots(req, "假如昨天警长选举我投给了3号，昨天放逐我投给了4号。") == ({}, False)
    req = request(
        dict(ballot(1, "id1", "id4", phase="DAY_BADGE_ELECTION"), id="badge"),
        ballot(2, "id1", "id3"),
        talk(3, "id2", "1号，昨天竞选和放逐分别投谁？", day=2),
    )
    action, _ = play(req, "我昨天弃票了。", "我没有投票。")
    assert "投给了3号" not in action.response["speech"]


def test_other_players_question_or_single_vote_reply_does_not_trigger_extra_answers():
    req = pair(question="昨天警长选举你投给谁？")
    line = "昨天警长选举我投给了4号。"
    action, calls = play(req, line)
    assert len(calls) == 1 and action.response["speech"] == line


@pytest.mark.parametrize(
    "question",
    [
        "昨天警长选举你投给了谁，放逐为什么没上票？",
        "你说昨天3号警长选举投给谁，放逐投给谁？",
        "如果重来，你昨天警长选举和放逐分别投给谁？",
    ],
)
def test_mentioning_both_rounds_is_not_itself_a_request_for_two_personal_targets(question):
    line = "我得先核对记录再回答。"
    action, calls = play(pair(question=question), line)
    assert len(calls) == 1 and action.response["speech"] == line


def test_denying_two_wrong_targets_does_not_answer_who_received_the_votes():
    req = pair()
    bad = "昨天警长选举我没投给3号，昨天放逐我没投给4号。"
    good = "昨天警长选举我投给了4号，昨天放逐我投给了3号。"
    action, calls = play(req, bad, good)
    assert len(calls) == 2 and action.response["speech"] == good


def test_omitted_second_date_cannot_borrow_another_days_vote():
    req = request(
        dict(ballot(1, "id1", "id4", phase="DAY_BADGE_ELECTION"), id="badge"),
        dict(ballot(2, "id1", "id3", day=2), id="today"),
    )
    answer = "昨天警长选举我投给了4号，放逐我投给了3号。"
    assert evidence(req, answer)["grounded_event_ids"] == ["badge"]
    assert check_spoken_ballots(req, answer) == ({}, True)


def test_both_rounds_can_be_asked_by_seat_number():
    req = pair(question="你昨天警长选举和放逐分别投给几号？")
    bad = "我得查一下。"
    action, _ = play(req, bad, bad)
    assert evidence(req, action.response["speech"])["grounded_event_ids"] == ["badge", "exile"]
