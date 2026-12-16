"""Speech should draw from attributed statements and real, already public ballots."""

import json
from dataclasses import replace

import pytest

from backend.agent_harness import ActionOption
from backend.agent_harness import ActionSpace
from backend.agent_harness import ActorRef
from backend.agent_harness import DecisionPoint
from backend.agent_harness import DecisionRequest
from backend.agent_harness import InformationState
from backend.agent_harness import MemoryScope
from backend.agent_harness import PlannerContext
from backend.agent_memory import ActorMemoryService
from backend.domains.werewolf.communication import audit_public_speech
from backend.domains.werewolf.context_budget import ContextTokenBudgetManager
from backend.domains.werewolf.decision_adapter import WerewolfDecisionAdapter
from backend.domains.werewolf.planner import LLMActionPlanner


def event(seq, kind, phase, *, day=1, visibility="public", **payload):
    return WerewolfDecisionAdapter._compact_event(
        {"seq": seq, "type": kind, "phase": phase, "day": day, "visibility": visibility, "payload": payload}
    )


def talk(seq, actor, speech, **kwargs):
    return event(seq, "CHAT_MESSAGE", "DAY_SPEECH", actor_id=actor, speech=speech, **kwargs)


def ballot(seq, voter, target, phase="DAY_VOTE", **kwargs):
    return event(seq, "VOTE_CAST", phase, voter_id=voter, target_id=target, **kwargs)


def request(*events, kind="talk", role="Villager"):
    players = [
        {"id": f"id{i}", "name": name, "seat": i, "alive": True} for i, name in enumerate(["春", "夏", "秋", "冬"], 1)
    ]
    return DecisionRequest(
        request_id="discussion",
        environment_id="werewolf",
        episode_id="test",
        actor=ActorRef(actor_id="id1", agent_definition_id="test"),
        decision_point=DecisionPoint(kind=f"werewolf.{kind}", sequence=1),
        information_state=InformationState(
            schema_id="test",
            schema_version="1",
            observation={"self_player": players[0], "players": players, "day": 2, "phase": "DAY_SPEECH"},
            visible_history=events,
        ),
        action_space=ActionSpace(
            options=(
                ActionOption(
                    option_id="talk",
                    action_type="talk",
                    response_schema={
                        "type": "object",
                        "properties": {"speech": {"type": "string"}},
                        "required": ["speech"],
                    },
                ),
            )
        ),
        memory_scope=MemoryScope(namespace="match", episode_id="test", actor_id="id1"),
        domain_metadata={"role": role, "day": 2},
    )


CTX = PlannerContext(1, 20000, (), (), (), (), ())


def focus(req):
    prepared = ActorMemoryService().prepare(req)
    payload = LLMActionPlanner._prompt_payload(prepared, CTX, input_token_budget=6000)
    assert ContextTokenBudgetManager.estimate(payload) <= 6000
    return payload["decision_context"]["current_task"]["discussion"]


def test_prioritizes_addressed_question_and_latest_speaker_with_visible_pk_ballots():
    req = request(
        ballot(1, "id2", "id3", phase="DAY_BADGE_ELECTION", badge_election=True),
        ballot(2, "id2", "id3"),
        ballot(3, "id2", "id4", is_pk_vote=True, vote_weight=1.5),
        talk(4, "id2", "1号，怎么解释你刚才的站边？", day=2),
        talk(5, "id3", "这轮我先听听大家的理由。", day=2),
        talk(6, "id4", "私聊不能上桌", visibility="private"),
        ballot(7, "id4", "id2", visibility="private"),
    )
    hints = focus(req)
    assert [x["seq"] for x in hints["speeches"]] == [4, 5]
    assert "1号" in hints["speeches"][0]["text"]
    assert hints["ballots"] == [{"seq": 3, "day": 1, "round": "放逐加赛", "fact": "2号投给了4号", "weight": 1.5}]
    assert "私聊" not in str(hints) and "id2" not in str(hints)


def test_recovers_election_even_when_recent_window_contains_only_speeches():
    history = [ballot(1, "id2", "id4", phase="DAY_BADGE_ELECTION", badge_election=True)]
    history += [talk(i, "id3", f"第{i}次公开讨论，" + "听听理由" * 40) for i in range(2, 19)]
    hints = focus(request(*history))
    assert hints["ballots"] == [{"seq": 1, "day": 1, "round": "警长选举", "fact": "2号投给了4号", "weight": 1}]
    assert hints["speeches"][-1]["seq"] == 18


def test_no_future_tallies_or_fictitious_votes_at_opening():
    req = request(talk(1, "id2", "我打算投给3号。"), ballot(2, "id4", "id3", day=3), kind="badge_speech")
    assert not focus(req)["ballots"]
    assert not focus(request())["speeches"]
    assert (
        "discussion"
        not in LLMActionPlanner._prompt_payload(
            replace(req, decision_point=DecisionPoint(kind="werewolf.vote", sequence=2)), CTX
        )["decision_context"]["current_task"]
    )


@pytest.mark.parametrize(
    "text",
    [
        "根据狼人团队的内部讨论，我们决定先处理掉3号。",
        "我们狼人团队已经达成共识，今晚先处理3号。",
        "狼队的最终目标是3号，我们要配合行动。",
    ],
)
def test_wolf_internal_plan_is_not_a_public_statement(text):
    assert "wolf_private_perspective" in audit_public_speech(request(role="Werewolf"), text).violations


def test_public_speculation_and_strategic_claim_are_still_allowed():
    for text in ("我猜狼队的目标是3号，你觉得呢？", "2号说我像狼，那他为什么改票？", "我是预言家，3号金水。"):
        assert audit_public_speech(request(role="Werewolf"), text).accepted


def test_repeat_repair_gets_only_the_public_discussion():
    repeated = "我想再问问各位，谁愿意把上一轮支持警长的理由再说得清楚一点，这件事关系到我今天的投票。"
    req = request(
        talk(1, "id1", repeated),
        talk(2, "id2", "1号，你把票投给了谁？"),
        event(3, "PRIVATE_INFO", "NIGHT_SEER_ACTION", visibility="private", message="private-marker"),
    )
    prompts = []

    class Client:
        def complete(self, messages, **kwargs):
            prompts.append(messages)
            out = (
                {"option_id": "talk", "response": {"speech": repeated}, "reasoning": "a"}
                if len(prompts) == 1
                else {"speech": "2号，我还没投过票。你追问的是竞选时的站边吗？"}
            )
            return {"choices": [{"message": {"content": json.dumps(out)}}]}

    step = LLMActionPlanner(Client()).next_step(req, CTX)
    assert len(prompts) == 2
    assert "private-marker" not in str(prompts[1])
    assert "1号，你把票投给了谁" in str(prompts[1])
    assert step.action_selection.metadata["speech_repetition_repaired"]


@pytest.mark.parametrize("label", ["一号", "１号", "1 号"])
def test_direct_question_is_not_confused_with_another_seat(label):
    req = request(
        talk(1, "id2", label + "你怎么看？"),
        talk(2, "id3", "十一号和11号说的都是我。"),
        talk(3, "id4", "我等后面的人。"),
    )
    assert [s["seq"] for s in focus(req)["speeches"]] == [1, 3]


@pytest.mark.parametrize("reply", ["id1", "id2"])
def test_do_not_resurface_a_question_after_reply_or_retraction(reply):
    req = request(
        talk(1, "id2", "1号你为什么这么判断？"),
        talk(2, reply, "这件事已经说清楚了。"),
        talk(3, "id3", "现在讨论另一件事。"),
    )
    assert [s["seq"] for s in focus(req)["speeches"]] == [3]


def test_unknown_visibility_and_unrelated_fields_do_not_become_public_evidence():
    req = request(
        event(
            1, "CHAT_MESSAGE", "DAY_VOTE", actor_id="id2", speech="我只是打算投票。", voter_id="id2", target_id="id3"
        ),
        talk(2, "id4", "visibility-marker", visibility="team"),
        ballot(3, "id3", "id4", visibility=None),
    )
    hints = focus(req)
    assert [s["seq"] for s in hints["speeches"]] == [1]
    assert hints["ballots"] == []
    context = LLMActionPlanner._prompt_payload(ActorMemoryService().prepare(req), CTX)["decision_context"]
    assert [x["seq"] for x in context["public_timeline"]] == [1]
    assert "visibility-marker" not in str(context["public_phase_summaries"])


def test_limited_budget_drops_extra_references_before_last_vote_and_identity():
    manager = ContextTokenBudgetManager()
    discussion = focus(
        request(
            ballot(1, "id2", "id1"),
            ballot(2, "id3", "id2"),
            ballot(3, "id1", "id4"),
            talk(4, "id2", "1号为什么投给4号？" + "理由" * 60),
            talk(5, "id4", "我想听3号说明。" + "理由" * 60),
        )
    )
    payload = {"decision_context": {"current_task": {"discussion": discussion}, "identity": {"seat": 1}}}
    budget = manager.MANIFEST_RESERVE_TOKENS + 200
    fitted = manager.fit(payload, input_token_budget=budget)
    assert manager.estimate(fitted) <= budget
    context = fitted["decision_context"]
    assert context["identity"] == {"seat": 1}
    assert context["current_task"]["discussion"]["ballots"][0] == discussion["ballots"][0]
    assert context["current_task"]["discussion"]["speeches"] == []
    assert len(discussion["speeches"]) == 2


@pytest.mark.parametrize("other,expected", [("夏夜", [1, 2]), ("春风", [2]), ("春风里", [2])])
def test_only_unambiguous_long_names_are_used_as_mentions(other, expected):
    req = request(talk(1, "id2", "春风，你对这轮投票怎么看？"), talk(2, "id3", "我同意。"))
    players = req.information_state.observation["players"]
    players[0]["name"], players[3]["name"] = "春风", other
    assert [s["seq"] for s in focus(req)["speeches"]] == expected


@pytest.mark.parametrize(
    "kind,objective",
    [
        ("badge_speech", "竞选"),
        ("talk", "发言"),
        ("pk_speech", "加赛"),
        ("sheriff_closing", "归票"),
        ("last_words", "遗言"),
    ],
)
def test_speaking_task_reaches_client_with_phase_specific_goal_and_no_extra_call(kind, objective):
    prompts = []

    class Client:
        def complete(self, messages, **kwargs):
            prompts.append(messages)
            result = {"option_id": "talk", "response": {"speech": "2号，你为什么坚持这种说法？"}, "reasoning": "a"}
            return {"choices": [{"message": {"content": json.dumps(result)}}]}

    req = request(talk(1, "id2", "我坚持之前的判断。"), kind=kind)
    step = LLMActionPlanner(Client()).next_step(req, CTX)
    assert not step.action_selection.metadata["fallback_used"]
    assert len(prompts) == 1
    system, user = prompts[0]
    assert "放逐是反对票" in system["content"]
    task = json.loads(user["content"].split("\n", 1)[1])["decision_context"]["current_task"]
    assert objective in task["decision_frame"]["objective"]
    assert task["discussion"]["speeches"][0]["text"] == "我坚持之前的判断。"


@pytest.mark.parametrize("role", ["Werewolf", "WhiteWolfKing"])
def test_public_wolf_speech_omits_night_log_and_its_memory_copies(role):
    marker = "private attack target"
    req = request(
        event(2, "PRIVATE_INFO", "NIGHT_WOLF_ACTION", visibility="private", message=marker),
        talk(3, "id3", "先讨论警徽。"),
        role=role,
    )
    memory = {
        "working_memory": [marker],
        "retrieved_episodes": [{"source": "private", "phase": "NIGHT_WOLF_ACTION", "content": marker}],
        "confirmed_private_facts": [{"event_seq": 1, "summary": marker}],
        "last_action": {"phase": "NIGHT_WOLF_ACTION", "response": {"speech": marker}},
    }
    req = replace(req, information_state=replace(req.information_state, private_memory=(memory,)))
    public = LLMActionPlanner._prompt_payload(req, CTX)
    assert marker not in str(public["decision_context"])
    assert "先讨论警徽" in str(public["decision_context"])
    assert public["decision_context"]["confirmed_private_facts"][0]["role"] == role
    night = replace(req, decision_point=DecisionPoint(kind="werewolf.attack", sequence=3))
    assert marker in str(LLMActionPlanner._prompt_payload(night, CTX)["decision_context"])
    for text in ("根据昨晚的投票，2号选择了1号作为目标。", "狼人团队的选择是基于昨晚的投票结果。"):
        assert "wolf_private_perspective" in audit_public_speech(req, text).violations
    assert audit_public_speech(req, "2号所谓的昨晚投票根本不是公开事实。").accepted


def test_recovered_speech_does_not_display_unfinished_json_punctuation():
    result = LLMActionPlanner._partial_selection(
        '{"option_id":"talk","response":{"speech":"我更怀疑3号。”}, "reasoning'
    )
    assert result.response["speech"] == "我更怀疑3号。"


@pytest.mark.parametrize("round_name", ["警长选举", "选举警长", "警徽竞选"])
def test_election_wording_is_grounded_only_in_public_election_ballots(round_name):
    from backend.eval.speech_signals import speech_signals

    players = [{"id": "p1", "seat": 1}, {"id": "p2", "seat": 2}]
    ticket = {
        "id": "public",
        "phase": "DAY_BADGE_ELECTION",
        "day": 1,
        "payload": {"voter_id": "p1", "target_id": "p2"},
    }
    text = f"{round_name}时，1号投给了2号"
    assert speech_signals(text + "。", "p1", players, [ticket], day=1)["grounded_event_ids"] == ["public"]
    assert not speech_signals(text + "吗？", "p1", players, [ticket], day=1)["grounded_event_ids"]
    assert not speech_signals(text, "p1", players, [{**ticket, "phase": "DAY_VOTE"}], day=1)["grounded_event_ids"]


def test_a_followup_keeps_the_actors_own_prior_words_beside_the_public_challenge():
    exchange = focus(
        request(
            talk(1, "id1", "我投3号。"),
            talk(2, "id2", "一号，昨天说投3号，现在怎么改了？", day=2),
            talk(3, "id4", "我先听这两个人解释。", day=2),
            talk(4, "id1", "私人信息", day=2, visibility="private"),
        )
    )
    assert exchange["prior_reply"]["text"] == "我投3号。"
    assert exchange["prior_reply"]["seq"] == 1
    assert [v["seq"] for v in exchange["speeches"]] == [2, 3]
    assert "私人信息" not in str(exchange)
    assert "prior_reply" not in focus(request(talk(1, "id1", "我投3号。"), talk(2, "id2", "3号你怎么看？")))


def test_model_wolves_can_compare_tonights_actual_proposals_without_shipping_night_logs_to_speech():
    from backend.engine.game import WerewolfGame
    from backend.engine.models import Alignment
    from backend.engine.models import EventType
    from backend.engine.models import Phase

    game = WerewolfGame(seed=8, player_count=9)
    game.initialize()
    pack = [p for p in game.state.players if p.alignment == Alignment.WOLF]
    target = next(p for p in game.state.players if p.alignment == Alignment.VILLAGE)
    assert len(pack) > 1
    game.state.day = 2
    game.state.phase = Phase.NIGHT_WOLF_ACTION
    game._log(
        EventType.NIGHT_ACTION,
        "private",
        {"kind": "wolf_attack_vote", "actor_id": pack[0].id, "target_id": target.id, "reasoning": "不应复述的内部推理"},
        visible_to=[p.id for p in pack],
    )

    def task(actor, kind):
        view = game.visibility.for_player(game.state, actor.id)
        req = game.decision_adapter.build_request(game.state, actor, view, kind, agent_definition_id="test")
        payload = LLMActionPlanner._prompt_payload(ActorMemoryService().prepare(req), CTX, input_token_budget=6000)
        assert "不应复述的内部推理" not in str(payload)
        return payload["decision_context"]["current_task"]["decision_frame"]

    night = task(pack[1], "WOLF_TEAM_VOTE")
    assert night["proposals"] == [{"from_seat": pack[0].seat, "target_seat": target.seat}]
    game.state.phase = Phase.DAY_SPEECH
    frames = [task(w, "TALK") for w in pack]
    assert all("proposals" not in f for f in frames)
    assert sum("可尝试悍跳" in f["coordination"] for f in frames) == 1
    assert "coordination" not in task(target, "TALK")
    game.state.day = 3
    game.state.phase = Phase.NIGHT_WOLF_ACTION
    assert not task(pack[1], "WOLF_TEAM_VOTE")["proposals"]


def test_engine_pk_round_reaches_harness_with_tiebreak_goal_and_stable_request_ids(monkeypatch):
    from backend.application.matches.executor import build_game
    from backend.domains.werewolf.capabilities import CHALLENGE_SKILL
    from backend.engine.models import Phase
    from backend.llm.fake import FakeLLMClient

    prompts = []
    original = FakeLLMClient._harness_response

    def observe(self, text):
        prompts.append(json.loads(text.split("AIWEREWOLF_HARNESS_DECISION", 1)[1]))
        return original(self, text)

    monkeypatch.setattr(FakeLLMClient, "_harness_response", observe)
    game = build_game(seed=7, player_count=7, llm_config={"provider": "fake"})
    game.pace_phases = False
    game._emit_game_start()
    game.initialize()
    game.state.day = 1
    game.state.pk_targets = [player.id for player in game.state.players[:2]]
    game._pk_speech_phase(game.state.pk_targets)
    assert game.state.phase == Phase.DAY_PK_SPEECH
    assert len(prompts) == 2
    for prompt in prompts:
        context = prompt["decision_context"]
        assert context["situation"]["decision_kind"] == "werewolf.pk_speech"
        assert "加赛" in context["current_task"]["decision_frame"]["objective"]
        assert CHALLENGE_SKILL in {item["name"] for item in prompt["capabilities"]["loaded_skills"]}
    assert all(row.metadata["harness_request_id"].endswith(":TALK") for row in game.state.decision_records)
