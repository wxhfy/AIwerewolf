"""Credit a direct ballot answer only for the requested public evidence."""

import pytest

from backend.eval.per_step_scorer import PerStepScorer
from tests.test_public_discussion import ballot
from tests.test_public_discussion import request
from tests.test_public_discussion import talk

ELECTION = dict(ballot(1, "id1", "id4", phase="DAY_BADGE_ELECTION"), id="badge")
EXILE = dict(ballot(2, "id1", "id3"), id="exile")
PK = dict(ballot(3, "id1", "id2", is_pk_vote=True), id="pk")
PAIR = "昨天警长选举我投给了4号，昨天放逐我投给了3号。"


def result(question, reply, *votes):
    asked = dict(talk(5, "id2", "1号，" + question, day=2), id="question")
    obs = request().information_state.observation
    decision = {
        "id": "reply",
        "phase": "DAY_SPEECH",
        "action_type": "talk",
        "player_id": "id1",
        "day": 2,
        "observation": dict(obs, player_id="id1", public_events=[*votes, asked]),
        "raw_text": reply,
    }
    return PerStepScorer().score_all([decision], {}, [])[0].metadata


@pytest.mark.parametrize(
    "question,reply,votes,refs",
    [
        ("你投给谁？", "我投给了3号。", [EXILE], ["exile"]),
        ("昨天警长选举你选了谁，放逐又想送走谁？", PAIR, [ELECTION, EXILE], ["badge", "exile"]),
        ("你昨天竞选时投谁，放逐环节又投谁？", PAIR, [ELECTION, EXILE], ["badge", "exile"]),
        ("你昨天警选和放逐分别投给几号？", PAIR, [ELECTION, EXILE], ["badge", "exile"]),
        ("你的加赛票究竟是投给了谁？", "第1天放逐加赛，我投给了2号。", [EXILE, PK], ["pk"]),
        ("你昨天在加赛还是坚持投3号吗？", "我昨天加赛投给了2号。", [EXILE, PK], ["pk"]),
        ("昨天你是不是把警徽票给了3号？", "昨天警长选举，我投给了4号。", [ELECTION, EXILE], ["badge"]),
        ("你昨天是给4号投过放逐票吗？", "昨天放逐，我投给了3号。", [EXILE], ["exile"]),
        ("竞选时你明明支持了3号，怎么还说没投他？", "我昨天竞选时投给了4号。", [ELECTION], ["badge"]),
    ],
)
def test_verified_target_answers_the_question_without_causal_fillers(question, reply, votes, refs):
    meta = result(question, reply, *votes)
    current = meta["dialogue_quality"]
    assert current["verified_ballot_ids"] == refs
    assert current["direct_answer"] and current["evidence_event_ids"] == ["question"]
    assert not meta["dialogue_quality_v2"]["direct_answer"]
    assert meta["dialogue_learning_block"] is None


@pytest.mark.parametrize(
    "reply",
    [
        "我昨天警长选举投给了4号。",
        "因为昨天放逐我投给了3号。",
        "昨天警长选举我投给了4号，昨天放逐我投给了2号。",
        "昨天警长选举我投给了4号，昨天放逐我没投给2号。",
        "昨天警长选举我投给了4号，昨天放逐3号投给了2号。",
    ],
)
def test_a_partial_or_contradictory_answer_cannot_learn_from_one_correct_ballot(reply):
    other = dict(ballot(3, "id3", "id2"), id="other")
    meta = result("你昨天警长选举和放逐分别投给谁？", reply, ELECTION, EXILE, other)
    assert not meta["dialogue_quality"]["verified_ballot_ids"]
    assert not meta["dialogue_quality"]["direct_answer"] and meta["dialogue_learning_block"]


@pytest.mark.parametrize(
    "question,votes",
    [
        ("你昨天投给谁？", [ELECTION, EXILE]),
        ("你昨天放逐投给谁？", [EXILE, PK]),
        ("你昨天放逐投给谁？", [EXILE, dict(EXILE, id="second", seq=4)]),
        ("你投给谁？", [dict(EXILE, visibility="private")]),
        ("你投给谁？", [dict(EXILE, seq=6)]),
        ("你投给谁？", [dict(EXILE, id="")]),
        ("你投给谁？", []),
        ("你今天投给谁？", [EXILE]),
        ("你的警徽票投给谁？", [ELECTION, EXILE]),
        ("你的加赛票投给谁？", [PK, EXILE]),
        ("你说3号投给谁？", [EXILE]),
        ("你觉得昨天2号投给谁？", [EXILE]),
        ("2号，你昨天投给谁？", [EXILE]),
        ("如果重来，你投给谁？", [EXILE]),
        ("你打算投谁？", [EXILE]),
        ("你明天投给谁？", [EXILE]),
    ],
)
def test_no_open_credit_for_unseen_ambiguous_or_unrelated_ballots(question, votes):
    meta = result(question, "昨天放逐首轮，我投给了3号。", *votes)
    assert not meta["dialogue_quality"]["verified_ballot_ids"]
    assert not meta["dialogue_quality"]["direct_answer"] and meta["dialogue_learning_block"]


@pytest.mark.parametrize(
    "question, reply, votes, expected",
    [
        ("昨天那张警徽票你投给谁了？", "昨天警长选举，我投给了4号。", [ELECTION], ["badge"]),
        ("昨天平票后你把加赛票投给了哪一位？", "我昨天加赛投给了2号。", [EXILE, PK], ["pk"]),
        ("昨天放逐你投了2号还是3号，警长选举支持的是谁？", PAIR, [ELECTION, EXILE], ["badge", "exile"]),
        ("你选谁当队长？", "我昨天投给了3号。", [EXILE], []),
        ("你支持了4号吗？", "我昨天投给了3号。", [EXILE], []),
        ("你昨天放逐投给谁？", "我没投给4号。", [EXILE], []),
        ("你昨天放逐投给谁？", "昨天放逐，我没有投给3号，我投给了3号。", [EXILE], []),
        ("你昨天放逐投给谁？", "3号投给了4号。", [EXILE, dict(ballot(4, "id3", "id4"), id="other")], []),
        ("你昨天警选和放逐分别投给谁？", PAIR, [ELECTION, dict(EXILE, day=2)], []),
        (
            "你昨天放逐投给谁？",
            "我昨天放逐投给了3号。",
            [dict(EXILE, payload=dict(EXILE["payload"], vote_weight=2))],
            [],
        ),
    ],
)
def test_vote_scope_matches_only_the_requested_rounds_and_person(question, reply, votes, expected):
    metric = result(question, reply, *votes)["dialogue_quality"]
    assert metric["verified_ballot_ids"] == expected
    assert metric["direct_answer"] == bool(expected)


@pytest.mark.parametrize(
    "question, expected",
    [
        ("你说你考虑好了，那昨天放逐是不是投了4号？", ["exile"]),
        ("你说4号想清楚了，那昨天放逐是不是投了4号？", []),
        ("你说他们商量过，那昨天放逐是不是投了4号？", []),
        ("如果你改变主意，那昨天放逐是不是投了4号？", []),
        ("你说如果改票，那昨天放逐是不是投了4号？", []),
    ],
)
def test_personal_followup_does_not_treat_other_players_as_the_subject(question, expected):
    metric = result(question, "我第1天放逐确实投了3号。", EXILE)["dialogue_quality"]
    assert metric["verified_ballot_ids"] == expected
    assert metric["direct_answer"] == bool(expected)


def test_other_seat_vote_sharing_a_broken_id_is_not_evidence():
    other = dict(ballot(3, "id3", "id4"), id=EXILE["id"])
    metric = result("你昨天放逐投给谁？", "3号投给了4号。", EXILE, other)["dialogue_quality"]
    assert not metric["direct_answer"] and not metric["verified_ballot_ids"]


def test_one_personal_ballot_does_not_disambiguate_a_day_with_multiple_votes():
    badge = dict(ballot(1, "id3", "id4", phase="DAY_BADGE_ELECTION"), id="other-badge")
    metric = result("你昨天投给谁？", "昨天放逐我投给了3号。", badge, EXILE)["dialogue_quality"]
    assert not metric["verified_ballot_ids"] and not metric["direct_answer"]


@pytest.mark.parametrize(
    "speech,expected",
    [
        ("2号，第1天你投了3号，现在你会投谁？", ({}, True)),
        ("2号，你昨天投给了3号。", ({}, True)),
        ("3号，你昨天投给了1号，今天还会投他吗？", ({}, False)),
        ("三号，你昨天投了2号，现在呢？", ({"vote3": "第1天放逐，3号投给了1号"}, False)),
        ("2号，昨天你投了3号吗？", ({}, False)),
        ("2号，如果你投了3号，现在会后悔吗？", ({}, False)),
        ("2号，假设你投了3号，你会改票吗？", ({}, False)),
        ("2号，你投给3号，我再考虑。", ({}, False)),
        ("2号，你觉得3号投了4号吗？", ({}, False)),
        ("2号，你昨天投给了3号，还是4号？", ({}, False)),
        ("2号，你昨天投给了3号，对吗？", ({}, False)),
    ],
)
def test_a_question_cannot_hide_a_fabricated_past_vote(speech, expected):
    from backend.domains.werewolf.ballots import check_spoken_ballots

    req = request(dict(ballot(1, "id3", "id1"), id="vote3"))
    assert check_spoken_ballots(req, speech) == expected
