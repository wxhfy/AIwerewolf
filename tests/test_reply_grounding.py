"""A challenge is an allegation, not the answering player's public record."""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from backend.domains.werewolf.capabilities import CHALLENGE_SKILL
from backend.domains.werewolf.capabilities import build_skill_registry
from backend.domains.werewolf.planner import LLMActionPlanner
from backend.eval.post_game import _intervention
from tests.test_public_discussion import CTX
from tests.test_public_discussion import ballot
from tests.test_public_discussion import request
from tests.test_public_discussion import talk


def play(req, *lines):
    req = replace(req, policy_tags=frozenset({"role-safe-view"}), skill_scope=frozenset({CHALLENGE_SKILL}))
    skill = build_skill_registry().load(CHALLENGE_SKILL, req)
    messages_sent = []

    class Client:
        def complete(self, messages, **kwargs):
            messages_sent.append(messages)
            line = lines[len(messages_sent) - 1]
            body = {"option_id": "talk", "response": {"speech": line}} if len(messages_sent) == 1 else {"speech": line}
            return {"choices": [{"message": {"content": json.dumps(body)}}]}

    result = LLMActionPlanner(Client()).next_step(req, replace(CTX, loaded_skills=(skill,)))
    return result.action_selection, messages_sent


@pytest.mark.parametrize(
    ("prior", "question", "bad", "issue"),
    [
        ("", "你之前说3号改口，依据呢？", "我之前确实说过3号改口。", "unsupported_self_quote"),
        ("", "你说你怀疑4号，为什么？", "我之前确实怀疑过4号。", "unsupported_self_quote"),
        ("", "你会怎样处理分歧？", "春岚在第一天的发言中明确表示支持4号。", "unsupported_self_quote"),
        (
            "你怀疑3号，有依据吗？",
            "我怀疑3号是因为她前后说法矛盾。你的证据呢？",
            "我之前确实提到过3号前后说法矛盾。",
            "unsupported_self_quote",
        ),
        ("", "你凭什么怀疑4号？", "4号一直低头看手机，显然很紧张。", "unseen_observation"),
        ("", "你怎么判断4号？", "我注意到4号眼神闪躲。", "unseen_observation"),
        ("", "你为何不支持竞选中的我？", "2号，你为何不支持竞选中的我？", "unanswered_question"),
    ],
)
def test_reply_gets_one_public_rewrite_and_exclusion_from_learning(prior, question, bad, issue):
    req = request(
        talk(1, "id1", prior, day=2),
        talk(2, "id1", "私下信息", visibility="private", day=2),
        talk(3, "id2", "1号，" + question, day=2),
        talk(4, "id3", "与质疑无关的旁白。", day=2),
    )
    req.information_state.observation["self_player"]["name"] = "春岚"
    good = "2号，我只看公开表态。要是说法和最后投票对不上，我会重新判断。"
    chosen, calls = play(req, bad, good)
    assert len(calls) == 2
    assert chosen.response["speech"] == good
    assert chosen.metadata["speech_reply_issue"] == issue
    assert chosen.metadata["speech_reply_repaired"]
    assert _intervention(SimpleNamespace(is_valid=True), {"metadata": chosen.metadata}) == "speech_rewritten"
    assert question in str(calls[1]) and "与质疑无关" not in str(calls[1]) and "私下信息" not in str(calls[1])


@pytest.mark.parametrize("bad", ["我支持3号基于占卜结果。", "我根据占卜结果支持3号。", "我支持3号是因为查验结果。"])
def test_ballot_confirms_target_but_never_motive_even_after_retry(bad):
    req = request(
        ballot(1, "id1", "id3", phase="DAY_BADGE_ELECTION"),
        talk(2, "id1", "我想知道4号为什么信2号。", day=2),
        talk(3, "id2", "1号，你根据占卜结果支持3号，但这绝对可信吗？", day=2),
    )
    chosen, calls = play(req, bad, "我之前确实说过3号是金水。")
    assert len(calls) == 2
    assert chosen.metadata["speech_reply_issue"] == "unsupported_check_reason"
    assert not chosen.metadata["speech_reply_repaired"]
    assert chosen.metadata["speech_rewritten"]
    speech = chosen.response["speech"]
    assert "警长选举" in speech and "3号" in speech and "金水" not in speech


@pytest.mark.parametrize(
    ("prior", "reply"),
    [
        ("", "我是预言家，昨晚验了3号，他是金水。"),
        ("", "你说我根据占卜结果支持3号，这个前提我不认。"),
        ("", "我支持3号不是因为占卜，而是他的表态。"),
        ("", "如果他紧张，我也不会单凭这一点定人。"),
        ("", "我没说过3号可疑。"),
        ("", "11号刚才说过的观点，我还想再听听。"),
        ("", "3号指控我说过这话，请他把原句找出来。"),
        ("", "我不认为3号眼神闪躲就能定罪。"),
        ("", "我无法观察3号的眼神闪躲。"),
        ("", "你提到的“我说过3号可疑”缺少依据。"),
        ("我根据查验支持3号。", "我支持3号是因为查验。"),
        ("我觉得3号说法矛盾。", "我刚才确实说过3号说法矛盾。"),
    ],
)
def test_dont_censor_denials_bluffs_or_grounded_replies(prior, reply):
    req = request(
        talk(1, "id1", prior, day=2),
        talk(2, "id2", "1号，你依据查验支持3号吗？", day=2),
        role="Werewolf",
    )
    chosen, calls = play(req, reply)
    assert len(calls) == 1
    assert chosen.response["speech"] == reply and not chosen.metadata["speech_rewritten"]


def test_campaign_reply_does_not_invite_counter_question_or_assume_first_ever_turn():
    req = replace(
        request(talk(1, "id2", "1号，你刚才说3号没改口，凭什么？", day=2), kind="badge_speech"),
        agent_profile={"persona": {"style_label": "温和", "pressure_style": "用反问向对方施压"}},
    )
    _, calls = play(req, "2号，我只认能核实的原话。")
    wire = json.loads(calls[0][1]["content"].split("\n", 1)[1])
    assert "向另一位候选人追问" not in str(wire) and "用反问向对方施压" not in str(wire)
    assert "温和" in str(wire)
    assert "缺少本人原话" in wire["speaking_turn"] and "从未说过" not in wire["speaking_turn"]


@pytest.mark.parametrize(
    ("prior", "question", "retry"),
    [
        ("", "你说4号值得怀疑，有证据吗？", "我的发言集中在讨论4号的问题。"),
        ("", "你先前说3号值得怀疑，理由呢？", "我现在怀疑3号是基于他的行为模式。"),
        ("", "你为何信任4号？", "我依据4号之前的发言做的判断。"),
        (
            "3号，你刚才说会观察2号的站边，怎么判断？",
            "你质疑3号的做法，依据呢？",
            "我刚才确实提到会观察2号的站边。",
        ),
        (
            "你说4号可疑，凭什么？",
            "我认为4号可疑。你有证据证明他清白吗？",
            "我认为4号可疑。3号，你有证据证明他清白吗？",
        ),
    ],
)
def test_failed_rewrite_cannot_add_imaginary_evidence_or_relay_a_question(prior, question, retry):
    req = request(talk(1, "id1", prior, day=2), talk(2, "id2", "1号，" + question, day=2))
    chosen, calls = play(req, "他的眼神闪躲，显然心虚。", retry)
    assert len(calls) == 2
    assert chosen.metadata["speech_rewritten"] and not chosen.metadata["speech_reply_repaired"]
    assert chosen.response["speech"] != retry


def test_close_restatement_of_own_plan_is_not_misattribution():
    req = request(
        talk(1, "id1", "我会先观察大家的互动。举例说，如果3号活跃，我会听他发言。", day=2),
        talk(2, "id2", "1号，你说会观察大家的互动，真的打算听他发言吗？", day=2),
    )
    line = "2号，我确实提到会观察大家的互动。"
    chosen, calls = play(req, line)
    assert len(calls) == 1 and chosen.response["speech"] == line


@pytest.mark.parametrize(
    ("reply", "expect_repair"),
    [
        ("我的确信任3号，因为他一直表现很好。", True),
        ("我现在倾向信任3号，他肯把理由摆出来。", False),
        ("3号信任我，不代表我也信任他。", False),
    ],
)
def test_generic_trust_is_not_a_reciprocal_commitment(reply, expect_repair):
    req = request(
        talk(1, "id1", "我想在村里建立更多信任，遇到分歧先讨论。", day=2),
        talk(2, "id3", "我是出于对1号的信任。", day=2),
        talk(3, "id2", "1号，你为何信任3号？", day=2),
    )
    good = "3号信任我，不代表我也信任他。"
    chosen, calls = play(req, reply, good)
    assert len(calls) == 1 + expect_repair
    assert chosen.response["speech"] == (good if expect_repair else reply)


def test_an_observation_plan_can_be_shortened_without_repeating_the_example():
    req = request(
        talk(1, "id1", "我会先观察每位玩家。比如3号如果换票，我会请他解释。", day=2),
        talk(2, "id2", "1号，你说会观察3号的行动，怎么判断？", day=2),
    )
    line = "我确实提到会观察3号的行动。他换票我就会先听原因。"
    chosen, calls = play(req, line)
    assert len(calls) == 1 and chosen.response["speech"] == line


def test_an_answer_cannot_claim_the_whole_round_was_secret_when_ballots_are_visible():
    req = request(
        ballot(1, "id2", "id4", phase="DAY_BADGE_ELECTION"),
        talk(2, "id2", "1号，你为什么没在警长选举投我？", day=2),
    )
    chosen, calls = play(req, "警长选举的投票是私下进行的。", "这轮我的票无法核对，我不拿它作证。")
    assert len(calls) == 2 and chosen.metadata["speech_reply_issue"] == "hidden_ballot_claim"


@pytest.mark.parametrize(
    "candidate",
    [
        "我的判断是，怀疑4号基于他的行为模式，但没有具体证据。",
        "我怀疑4号是因为他的说法前后不一。3号，你有没有证据证明他是清白的？",
    ],
)
def test_source_including_replay_cannot_launder_assertions_during_rewrite(candidate):
    req = request(talk(2, "id2", "1号，我怀疑4号是因为他的说法前后不一。你怎么看？", day=2))
    decision, calls = play(req, "我确实说过4号值得怀疑。", candidate)
    assert len(calls) == 2
    assert not decision.metadata["speech_reply_repaired"]
    assert decision.response["speech"] != candidate


def test_a_new_opinion_or_an_attributed_quote_remains_possible():
    req = request(talk(2, "id2", "1号，我怀疑4号是因为他的说法前后不一。你怎么看？", day=2))
    for answer in [
        "你说你怀疑4号是因为他的说法前后不一。我还没看到证据。",
        "我也怀疑4号，但理由是他没有回答我的问题。",
    ]:
        decision, calls = play(req, answer)
        assert len(calls) == 1
        assert decision.response["speech"] == answer


@pytest.mark.parametrize(
    ("question", "first", "issue"),
    [
        ("你上轮说3号在撒谎，证据呢？", "我昨天确实提到3号前后矛盾。", "unsupported_self_quote"),
        ("你之前提过担保2号吧？", "看来我之前的说法需要修正。", "unsupported_self_quote"),
        ("下一次你会怎么组织大家发言？", "我并没有明确表态过该怎么安排。", "unanswered_plan"),
        ("什么证据会让你换票？", "我怀疑2号，他表现得很反常。", "unanswered_plan"),
        ("接下来出现什么信息你会重新考虑票向？", "我没有投过2号。", "unanswered_plan"),
        ("上轮你保证4号是好人？", "这事我没有说过。", "unsupported_self_quote"),
    ],
)
def test_missing_quote_and_plans_are_different_requests(question, first, issue):
    req = request(talk(2, "id2", "1号，" + question, day=2))
    chosen, calls = play(req, first, first)
    assert len(calls) == 2
    assert chosen.metadata["speech_reply_issue"] == issue
    assert chosen.response["speech"] != first
    if issue == "unanswered_plan":
        assert "我会" in chosen.response["speech"]
        assert "缺少本人原话" not in str(calls[0])


@pytest.mark.parametrize(
    ("question", "line"),
    [
        ("你上轮说4号可信吗？", "你说我昨天提到过4号，这句我得核实。"),
        ("什么条件下你会改票？", "只要他能解释两次说法的矛盾，我就换票。"),
        ("你准备怎么安排发言？", "让犹豫的人先开口，带票的人最后讲，免得大家跟风。"),
        ("你担保3号吗？", "我愿意保3号，他是我的金水。"),
    ],
)
def test_defense_and_future_plans_are_not_unsupported_attributions(question, line):
    chosen, calls = play(request(talk(2, "id2", "1号，" + question, day=2)), line)
    assert len(calls) == 1
    assert chosen.response["speech"] == line


def test_reply_cannot_redirect_a_request_for_a_quote_to_a_bystander():
    q = request(talk(1, "id2", "1号，3号说4号在带票，你认为具体是哪句话？", day=2))
    redirected = "3号，你能把原句找出来吗？我得先听完再判断。"
    chosen, calls = play(q, redirected, redirected)
    assert len(calls) == 2 and chosen.metadata["speech_reply_issue"] == "unanswered_question"
    assert "原话" in chosen.response["speech"]
    assert "3号，你" not in chosen.response["speech"]


def test_referencing_another_seat_in_a_reply_is_allowed():
    q = request(talk(1, "id2", "1号，3号说4号在带票，你怎么看？", day=2))
    answer = "2号，你说的是3号的判断。我想先听4号解释，再决定信不信。"
    chosen, calls = play(q, answer)
    assert len(calls) == 1
    assert chosen.response["speech"] == answer


def test_follow_up_preserves_a_prior_preference_without_turning_it_into_a_rule():
    req = request(
        talk(1, "id1", "我想先听4号解释。", day=2),
        talk(2, "id2", "1号，你更愿意听谁先解释，为什么？", day=2),
    )
    change = "我现在想先听3号，得知道争议从哪开始，再听4号回应。"
    chosen, calls = play(req, change)
    cue = json.loads(calls[0][1]["content"].split("\n", 1)[1])["speaking_turn"]
    assert "改主意" in cue and "4号" not in cue
    assert len(calls) == 1 and chosen.response["speech"] == change


def test_a_request_for_a_plan_does_not_ask_for_a_recorded_vote():
    req = request(talk(2, "id2", "1号，什么情况你才会改票？", day=2))
    _, calls = play(req, "只要他能把改口的原因说清，我就重新考虑。")
    cue = json.loads(calls[0][1]["content"].split("\n", 1)[1])["speaking_turn"]
    assert "条件" in cue and "对照明票" not in cue


def test_two_public_rounds_can_be_answered_without_conflating_their_meaning():
    req = request(
        dict(ballot(1, "id1", "id4", phase="DAY_BADGE_ELECTION"), id="election"),
        dict(ballot(2, "id1", "id3"), id="exile"),
        ballot(3, "id1", "id2", day=1, visibility="private"),
        talk(4, "id2", "1号，你昨天投了4号，放逐和警长选举都给了他吗？", day=2),
        ballot(5, "id1", "id2"),
    )
    answer = "我第1天警长选举投给了4号。我第1天放逐投给了3号。"
    chosen, calls = play(req, answer)
    cue = json.loads(calls[0][1]["content"].split("\n", 1)[1])["speaking_turn"]
    assert "1号投给了4号" in cue and "1号投给了3号" in cue
    assert "1号投给了2号" not in cue and "缺少本人原话" not in cue
    assert "没有你的明票" not in cue
    assert chosen.response["speech"] == answer


def test_a_single_round_prompt_does_not_ask_for_unrelated_hypotheticals():
    req = request(dict(ballot(1, "id1", "id4"), id="public-vote"), talk(2, "id2", "1号，你昨天投的是3号吗？", day=2))
    chosen, calls = play(req, "2号，我没改变主意，昨天放逐确实没有投4号。", "我昨天投给了4号。")
    cue = json.loads(calls[0][1]["content"].split("\n", 1)[1])["speaking_turn"]
    assert "缺少本人原话" not in cue and "举例请用假设" not in cue
    assert len(calls) == 2 and chosen.response["speech"] == "我昨天投给了4号。"


@pytest.mark.parametrize(
    "text",
    [
        "2号昨天放逐确实没有投4号。",
        "你说昨天放逐没有投4号，我还要核对。",
        "昨天放逐没有投4号吗？",
        "如果昨天放逐没有投4号，结果会不同。",
    ],
)
def test_dont_borrow_a_bystanders_denial(text):
    from backend.domains.werewolf.ballots import check_spoken_ballots

    req = request(dict(ballot(1, "id1", "id4"), id="public-vote"), talk(2, "id2", "1号，你昨天投的是3号吗？", day=2))
    assert check_spoken_ballots(req, text) == ({}, False)


def test_compressed_ballot_is_available_to_the_same_speech_guard_as_the_question():
    from backend.agent_memory import ActorMemoryService
    from backend.domains.werewolf.ballots import check_spoken_ballots

    req = ActorMemoryService().prepare(
        request(
            dict(ballot(1, "id1", "id4"), id="old-ticket"),
            dict(ballot(2, "id1", "id2", visibility="private"), id="private-ticket"),
            *(talk(i, "id3", "我先听其他人解释。", day=2) for i in range(3, 40)),
            talk(40, "id2", "1号，昨天放逐你投给了谁？", day=2),
        )
    )
    assert not any(e["type"] == "VOTE_CAST" for e in req.information_state.visible_history)
    answer = "我昨天放逐投给了4号。"
    assert check_spoken_ballots(req, answer) == ({}, False)
    chosen, calls = play(req, "我昨天放逐投给了2号。", answer)
    assert len(calls) == 2 and chosen.response["speech"] == answer
    assert "private-ticket" not in str(calls) and "1号投给了2号" not in str(calls)
    assert "1号投给了4号" in str(calls[1])
    assert chosen.metadata["speech_vote_conflicts"] == ["public-seq:1"]


def test_recent_and_summarized_copy_are_one_ballot_and_prefer_event_id():
    from backend.agent_memory import ActorMemoryService
    from backend.domains.werewolf.ballots import check_spoken_ballots

    req = ActorMemoryService().prepare(request(dict(ballot(1, "id1", "id4"), id="recent")))
    assert check_spoken_ballots(req, "我昨天放逐投给了3号。") == ({"recent": "第1天放逐，1号投给了4号"}, False)


@pytest.mark.parametrize("weight", [True, 0, 1.5, "1"])
def test_invalid_election_weight_is_never_evidence_in_chat_or_replay(weight):
    from backend.domains.werewolf.ballots import check_spoken_ballots
    from backend.eval.speech_signals import speech_signals

    ticket = dict(ballot(1, "id1", "id4", phase="DAY_BADGE_ELECTION", vote_weight=weight), id="malformed")
    req = request(ticket)
    text = "我昨天警长选举投给了4号。"
    assert check_spoken_ballots(req, text) == ({}, True)
    signals = speech_signals(text, "id1", req.information_state.observation["players"], [ticket], day=2)
    assert not signals["grounded_event_ids"] and signals["unverified_ballot_claim"]


def test_election_yesterday_and_exile_today_do_not_reuse_yesterdays_exile_vote():
    req = request(
        dict(ballot(1, "id1", "id4", phase="DAY_BADGE_ELECTION"), id="election"),
        dict(ballot(2, "id1", "id3"), id="exile"),
        talk(3, "id2", "1号，昨天警长选举和今天放逐你都投了4号吗？", day=2),
    )
    _, calls = play(req, "我得先核实这两轮的记录。")
    assert "分两句核对两张明票" not in str(calls[0])


def test_skilled_day_turn_speaks_to_one_live_seat_without_serializing_the_entire_memory():
    req = request(talk(1, "id2", "我支持3号，因为他说话很稳。", day=2))
    req = replace(req, agent_profile={"persona": {"style_label": "谨慎", "basic_info": "长篇背景"}})
    line = "2号，你说他“说话很稳”，除了语气，你还看好他哪一步？"
    chosen, calls = play(req, line)
    wire = json.loads(calls[0][1]["content"].split("\n", 1)[1])
    assert "放逐" in calls[0][0]["content"] and "长篇背景" not in str(wire)
    assert "agent_state" not in wire["decision_context"] and "谨慎" in str(wire)
    assert "2号" in wire["speaking_turn"] and "我支持3号" not in calls[0][0]["content"]
    assert "我支持3号" in str(wire)
    assert chosen.response["speech"] == line and len(calls) == 1


@pytest.mark.parametrize(
    "earlier,echo",
    [
        ("我同意司南的观点。直接询问更直接，避免猜测。", "我同意司南的观点。直接询问更直接，避免猜测。"),
        (
            "大家别急着给站队扣帽子。我想请最先表态的玩家再说明一次，刚才他到底听到了什么，为什么突然改了主意。关键是要把疑点说清楚。",
            "大家别急着给站队扣帽子。我想请最先表态的玩家再说明一次，刚才他到底听到了什么，为什么突然改了主意。关键是要把疑点说清",
        ),
    ],
)
def test_duplicate_detection_covers_terse_agreement_and_truncated_long_echo(earlier, echo):
    req = request(talk(1, "id2", earlier, day=2))
    assert LLMActionPlanner._is_recent_speech_duplicate(req, echo)
    assert not LLMActionPlanner._is_recent_speech_duplicate(req, echo + "但我不赞同。")


def test_echo_truncation_does_not_override_a_negative_or_a_new_target():
    start = "我想先听大家说说昨天投票时的考虑，尤其是警长的选择，不能因为一个人暂时没有回答，就认为他和另一位玩家一定是同伴。"
    req = request(talk(1, "id2", start + "我不投4号。", day=2))
    assert not LLMActionPlanner._is_recent_speech_duplicate(req, start)
    assert not LLMActionPlanner._is_recent_speech_duplicate(req, start + "我不投3号。")


def test_short_echo_strips_no_meaningful_disagreement():
    req = request(talk(1, "id2", "我同意司南的观点。直接询问更直接，避免猜测。", day=2))
    better = "2号，直接询问能核实哪条线索？"
    chosen, calls = play(req, "我同意司南的观点。直接询问更直接，避免猜测。", better)
    assert len(calls) == 2 and chosen.metadata["speech_repetition_repaired"]
    assert chosen.response["speech"] == better


@pytest.mark.parametrize(
    "bad",
    [
        "2号，你说3号是狼人，你凭什么这样说？",
        "2号，你说“明票投给3号”，当时怎么想的？",
        "2号，你说你不信4号，能说说理由吗？",
        "3号，你说我信4号，你能解释吗？",
    ],
)
def test_challenger_cannot_forge_a_quote_or_change_its_author(bad):
    req = request(
        talk(1, "id3", "明票投给3号。", day=2, visibility="private"),
        talk(2, "id2", "我信4号，他敢第一个表态。", day=2),
    )
    correction = "2号，你说“敢第一个表态”，还有哪句话让你相信他？"
    chosen, calls = play(req, bad, correction)
    assert len(calls) == 2 and chosen.response["speech"] == correction
    assert chosen.metadata["speech_rewritten"] and chosen.metadata["speech_unsupported_quote"]
    assert "我信4号" in str(calls[1])
    assert _intervention(SimpleNamespace(is_valid=True), {"metadata": chosen.metadata}) == "speech_rewritten"
    failed, calls = play(req, bad, bad)
    assert len(calls) == 2 and bad != failed.response["speech"]
    assert "狼人" not in failed.response["speech"]


@pytest.mark.parametrize(
    "answer",
    [
        "2号，你说你信4号，为什么？",
        "2号，你说“我信4号”，那他哪里值得信？",
        "我想自己先听4号的解释。2号，你怎么看？",
        "2号，如果你说3号是狼，你会拿出哪条证据？",
        "2号，你说说你会怎么选？",
    ],
)
def test_unquoted_opinion_or_faithful_question_is_not_blocked(answer):
    req = request(talk(2, "id2", "我信4号，他敢第一个表态。", day=2))
    chosen, calls = play(req, answer)
    assert len(calls) == 1 and chosen.response["speech"] == answer


def test_day_echo_cannot_evade_repair_by_replacing_the_last_character_with_punctuation():
    line = "我认为双方都得把昨天的想法讲一遍，尤其是那些在最后时刻改了主意的人，我更想知道谁的发言让他们改变了决定。"
    req = request(talk(1, "id2", line, day=2))
    assert LLMActionPlanner._is_recent_speech_duplicate(req, line[:-2] + "。")


def test_second_try_should_not_reprime_the_model_with_two_copies_of_the_same_line():
    line = "我想先听过大家的看法再去考虑如何投票，这样能避免过度猜测，也有助于我们更直接地了解其他人的真实想法。我宁愿后说。"
    req = request(talk(1, "id2", line, day=2))
    fresh = "2号，最后表态的人怎么证明自己没有跟票？"
    result, calls = play(req, line, fresh)
    assert len(calls) == 2 and str(calls[1]).count(line) == 1
    assert result.response["speech"] == fresh
    similar = line.replace("我想", "我同意，我想").replace("真实想法", "实际想法")
    assert LLMActionPlanner._is_recent_speech_duplicate(req, similar)
    assert not LLMActionPlanner._is_recent_speech_duplicate(req, similar + "我反对。")


def test_copying_a_short_vote_question_from_the_same_day_prompts_one_repair():
    prior = "你说，鲁西门，为什么你投给了3号？"
    req = request(talk(1, "id2", prior, day=2))
    for echo in (prior, "你说，鲁西门，你为什么投给了3号？"):
        chosen, calls = play(req, echo, "我先等他解释清楚。如果只是跟票，我就不会信他。")
        assert len(calls) == 2 and chosen.metadata["speech_repetition_repaired"]
    for fresh in (
        "你说，鲁西门，为什么你投给了4号？",
        "你说，鲁西门，为什么你没投给3号？",
        "你说，鲁西门，为什么你投给了3号？我记得你投的可是7号。",
    ):
        assert not LLMActionPlanner._is_recent_speech_duplicate(req, fresh)


def test_repair_cannot_read_back_the_correction_for_a_missing_quote():
    req = request(talk(1, "id2", "1号，你说你怀疑4号，为什么？", day=2))
    instruction = "不要认领这句没有出处的发言。只说自己现在的判断，或指出对方缺少哪条原话。"
    chosen, calls = play(req, "我之前确实怀疑过4号。", "2号，" + instruction)
    assert len(calls) == 2 and instruction in str(calls[1])
    assert instruction not in chosen.response["speech"]
    assert not chosen.metadata["speech_reply_repaired"]


def test_editorial_instruction_cannot_be_spoken_in_a_turn_or_its_repair():
    from backend.domains.werewolf.communication import audit_public_speech

    leaked = "3号，我刚才的话与之前的发言重复了，去掉附和与复述，换成一个能核实的问题或判断，说明什么会让你改票。"
    repeated = "现在我最想知道的是，没说过自己怀疑谁的人准备怎么投？要是一直不说理由，我就会怀疑他在跟票。"
    req = request(talk(2, "id2", repeated, day=2))
    assert "rewrite_instruction" in audit_public_speech(req, leaked).violations
    assert audit_public_speech(req, "你又重复了2号的说法，能不能给出自己的理由？").accepted
    for first in (leaked, repeated):
        chosen, calls = play(req, first, leaked)
        assert len(calls) <= 2 and chosen.response["speech"] not in (leaked, repeated)
        assert chosen.metadata["speech_rewritten"]
        assert "去掉附和与复述" not in str(calls[-1])
        assert _intervention(SimpleNamespace(is_valid=True), {"metadata": chosen.metadata}) == "speech_rewritten"


@pytest.mark.parametrize(
    "bad, issue",
    [
        ("我投4号。3号质疑我改口。", "wrong_accusation_target"),
        ("我投4号。他说话时眼神闪烁。", "unseen_observation"),
        ("我投4号。他的目光很坚定。", "unseen_observation"),
        ("我投4号。因为4号昨晚验了3号，结果对不上。", "unsupported_check_reason"),
        ("我投4号。4号昨晚查验出的3号是好人。", "unsupported_check_reason"),
        ("我投4号。当时他神色慌张。", "unseen_observation"),
    ],
)
def test_pledge_does_not_validate_misattributed_or_invisible_reasons(bad, issue):
    req = request(
        talk(1, "id3", "4号先保2号，现在又说不信他。", day=2),
        talk(2, "id1", "我投4号。3号提的改口，这一点我没听到解释。", day=2),
        talk(3, "id2", "1号，现在就落票，你投谁？", day=2),
    )
    chosen, calls = play(req, bad, "我投4号。3号质疑4号改口，这一点还没解释。")
    assert len(calls) == 2
    assert chosen.metadata["speech_reply_issue"] == issue
    assert chosen.response["speech"] == "我投4号。3号质疑4号改口，这一点还没解释。"
    assert "3号" in calls[0][0]["content"] and "4号" in calls[0][0]["content"]


def test_accusation_against_me_and_disclaimer_remain_legal():
    req = request(
        talk(1, "id3", "1号先保2号，现在又说不信他。", day=2),
        talk(2, "id1", "我投4号。", day=2),
        talk(3, "id2", "1号，现在就落票，你投谁？", day=2),
    )
    reply = "3号质疑我改口。我看不到4号的眼神是否坚定。我投4号。"
    chosen, calls = play(req, reply)
    assert len(calls) == 1 and chosen.response["speech"] == reply


@pytest.mark.parametrize(
    "answer,conflict",
    [
        ("我投4号。4号之前的发言很一致，我认为他没问题。", True),
        ("我投4号。我认为4号是好人。", True),
        ("我投4号。我认为3号是好人。", False),
        ("我投4号。3号认为4号是好人。", False),
        ("我投4号。我之前认为4号是好人，现在不信了。", False),
        ("我投4号。你说4号是好人，我可没这么说。", False),
        ("我投4号。4号是好人吗？", False),
        ("我投4号。我认为4号是好人才怪。", False),
        ("我投4号。4号是好人，但我想逼他翻牌。", False),
        ("我投4号。我认为14号是好人。", False),
    ],
)
def test_detect_unqualified_defense_of_own_exile_target_only(answer, conflict):
    req = request(talk(1, "id2", "1号，现在就落票，你投谁？", day=2))
    chosen, calls = play(req, answer, "我投4号。我还在等他回应。")
    assert len(calls) == 1 + int(conflict)
    if conflict:
        assert chosen.metadata["speech_reply_issue"] == "conflicting_vote_reason"
    else:
        assert chosen.response["speech"] == answer
