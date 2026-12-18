"""Regression cases from public challenges, plus privacy and ambiguity controls."""

import json

import pytest

from backend.domains.werewolf.discussion import public_discussion
from tests.test_public_discussion import ballot
from tests.test_public_discussion import request
from tests.test_public_discussion import talk
from tests.test_reply_grounding import play


def asked(question, *events):
    return request(*events, talk(10, "id2", "1号，" + question, day=2))


@pytest.mark.parametrize(
    ("req", "draft", "expected"),
    [
        (asked("你之前承认自己在跟风投票，是跟着哪位走的？"), "我没明确说跟风，只是提到自己有时会随大流投票。", "原话"),
        (asked("你能从3号的音量判断他紧张吗？"), "我没太注意3号说话的音量。", "文字"),
        (asked("如果4号能解释清楚，你会改变投票意向吗？"), "我现在还在怀疑他。", "重新考虑"),
        (asked("两人都跳预言家你会怎么分辨？"), "我之前并没有明确表态过。", "查验"),
        (
            asked("刚才说宁愿弃票也不投4号的是你吗？", talk(2, "id3", "我宁愿弃票也不投4号。", day=2)),
            "我宁愿弃票也不投4号。",
            "3号",
        ),
        (
            asked("你说已经确认3号是好人，靠什么确认的？", talk(2, "id1", "我愿意听3号发言，但还要再看。", day=2)),
            "我确认了3号是好人。",
            "3号",
        ),
    ],
)
def test_repeated_unreliable_answer_is_narrowed_to_available_evidence(req, draft, expected):
    action, calls = play(req, draft, draft)
    assert len(calls) == 2
    assert action.metadata["speech_rewritten"]
    assert action.metadata["speech_reply_issue"]
    assert expected in action.response["speech"] and draft != action.response["speech"]


def test_quoted_author_is_recovered_by_words_not_by_seat_mentioned_inside_quote():
    req = asked(
        "说过再等一天才出4号的人是你吗？",
        talk(2, "id3", "再等一天才出4号。", day=2),
        talk(3, "id4", "我等你说。", day=2),
        talk(4, "id1", "私下内容", day=2, visibility="private"),
        talk(11, "id4", "再等一天才出4号。", day=2),
    )
    selected = public_discussion(req, include_source=True)
    assert [s["speaker"] for s in selected["speeches"]] == ["3号", "2号"]
    line = "2号，能对上这句话的是3号，请你先核对发言人。"
    action, calls = play(req, line)
    assert len(calls) == 1 and action.response["speech"] == line
    assert "私下内容" not in json.dumps(calls, ensure_ascii=False)


@pytest.mark.parametrize("actor", ["id1", "id4"])
def test_multiple_speakers_do_not_identify_a_unique_speaker(actor):
    req = asked(
        "刚才说自己一定会支持4号的是你吗？",
        talk(1, "id3", "自己一定会支持4号。", day=2),
        talk(2, actor, "自己一定会支持4号。", day=2),
    )
    assert "quote_source" not in public_discussion(req, include_source=True)


def test_actual_past_vote_takes_priority_over_unrelated_missing_quote():
    req = asked("你说昨晚想过了，那昨天放逐是不是投了4号？", dict(ballot(1, "id1", "id4"), id="e1"))
    action, calls = play(req, "我需要先核对原话。", "2号，我昨天放逐投给了4号。")
    assert len(calls) == 2 and "4号" in action.response["speech"]
    assert action.metadata["speech_reply_repaired"]


def test_election_support_may_not_reverse_a_recorded_ballot():
    req = asked("你竞选时明明支持了4号，为什么？", dict(ballot(1, "id1", "id3", phase="DAY_BADGE_ELECTION"), id="b"))
    action, _ = play(req, "我竞选时确实支持了4号。", "我在警长选举时投给了3号。")
    assert "3号" in action.response["speech"]


def test_copied_grounding_cue_cannot_become_a_player_line():
    req = asked("刚才说宁愿弃票也不投4号的是你吗？", talk(2, "id3", "我宁愿弃票也不投4号。", day=2))
    leak = "这句原话出自3号。点出发言者，别冒认，不讨论自己的票。"
    action, calls = play(req, leak, leak)
    assert "别冒认" not in action.response["speech"]
    assert "3号" in action.response["speech"] and len(calls) == 2


def test_negative_quotation_does_not_create_an_endorsement():
    req = asked("刚才说愿意支持4号出任警长的是你吗？", talk(2, "id3", "我不愿意支持4号出任警长。", day=2))
    assert "quote_source" not in public_discussion(req, include_source=True)


@pytest.mark.parametrize(
    ("question", "prior", "draft", "needed"),
    [
        ("两边都跳预言家，如何判断？", "", "我会查看他们的夜间行动，目标不同就有真的。", "查验"),
        ("如果两人都验了同一人却给相反结论，怎样辨别？", "", "我会怀疑查验的可信度。", "查验"),
        ("你亲口保证要保4号，怎么解释？", "", "我从没保证过。你能给出原话吗？", "原话"),
        ("你听到有人声音发抖了吗？", "", "没听到4号的声音。", "文字"),
        ("你想让谁先把话说清楚？", "3号改了两次说法，我得听他说明白。", "我两次改口是因为情况变化。", "3号"),
        (
            "你提到先听4号，想问他的具体问题是什么？",
            "先听4号，昨天支持3号，今天为何改口？",
            "我昨天支持了3号，后来有了新线索。",
            "4号",
        ),
    ],
)
def test_grounded_followups_cannot_assign_others_actions_to_actor(question, prior, draft, needed):
    req = asked(question, *([talk(1, "id1", prior, day=2)] if prior else []))
    action, calls = play(req, draft, draft)
    assert len(calls) == 2
    assert needed in action.response["speech"]
    assert draft not in action.response["speech"]


def test_asking_for_concrete_evidence_and_tentative_new_opinion_remain_legal():
    req = asked("两个预言家如何判断？")
    line = "我想先听他们分别报验人顺序，再跟之前的发言对一遍。"
    assert play(req, line)[0].response["speech"] == line
    req = asked("你想让谁先把话说清楚？", talk(1, "id1", "4号改口，我要听他解释。", day=2))
    answer = "我改主意了，先听3号，比较完他们的动机再说。"
    assert play(req, answer)[0].response["speech"] == answer


@pytest.mark.parametrize(
    ("question", "prior", "draft", "needed"),
    [
        ("假设有人报验人结果相反，你如何判断？", "", "我验的是4号，结果是好人，请你报验人结果。", "查验"),
        ("你曾经保证保4号，真的？", "", "我没有明确说过保他，我的话需要有依据。", "原话"),
        ("你昨天投过放逐票吗？", "", "我没有投过放逐票。", "票据"),
        ("你想让谁先解释？", "先让4号解释一下。", "4号昨天晚上突然改口，第一轮说了‘坏人’。", "4号"),
        ("你想让谁先解释？", "3号两次指认不同的人。", "我会听3号，他第一天晚上盯着另一个人。", "3号"),
    ],
)
def test_do_not_turn_hypotheses_or_missing_context_into_history(question, prior, draft, needed):
    req = asked(question, *([talk(1, "id1", prior, day=2)] if prior else []))
    action, calls = play(req, draft, draft)
    assert len(calls) == 2 and draft not in action.response["speech"]
    assert needed in action.response["speech"]


def test_quoted_speaker_with_longer_particle_can_be_resolved():
    req = asked("说要先听4号解释的那个人是不是你？", talk(1, "id3", "我要先听4号解释。", day=2))
    assert "quote_source" in public_discussion(req, include_source=True)


def test_concrete_followup_cannot_deny_its_own_prior_or_swap_a_two_digit_subject():
    from backend.domains.werewolf import premises

    question = "你打算具体问他什么？"
    source = {"prior_reply": {"text": "先听3号，昨天说没见过这张票，今天又说见过。"}}
    assert premises.incomplete(question, source, "我只说3号前后矛盾，没提到他见没见过票。")
    assert not premises.incomplete(question, source, "我想问3号，到底在哪个时候看到了票？")
    assert "票" in premises.clarification(question, source)
    source = {"prior_reply": {"text": "我想先听2号自己的解释。"}}
    assert premises.incomplete(question, source, "我想问12号，之前为什么改口？")
    assert not premises.incomplete(question, source, "我改主意了，先问12号为什么改口。")


def test_observed_actor_may_not_be_misattributed_by_seat_suffix():
    from backend.domains.werewolf import premises

    source = {"quote_source": 1, "speeches": [{"speaker": "2号", "seq": 1}]}
    question = "刚才说先问预言家的人是不是你？"
    assert premises.incomplete(question, source, "是12号说的。")
    assert not premises.incomplete(question, source, "说这句的是2号，先听他解释。")


def test_responding_to_a_condition_requires_a_stance_under_that_condition():
    from backend.domains.werewolf import premises

    question = "要是他能解释清楚，你会坚持投他吗？"
    assert premises.incomplete(question, {}, "我打算投他，但如果他解释清楚，我会考虑有没有新信息。")
    assert not premises.incomplete(question, {}, "即使他说清楚，我也仍然投他。")
    assert not premises.incomplete(question, {}, "我会改票，前提是他把前后两句话讲明白。")
    assert not premises.incomplete(question, {}, "我还没决定。如果他能讲清楚，我就不投了。")
    assert not premises.incomplete(question, {}, "除非他能给出理由，不然我还是坚持原来的选择。")
