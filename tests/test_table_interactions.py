from types import SimpleNamespace

import pytest

from backend.eval.dialogue_quality import dialogue_learning_block
from backend.eval.dialogue_quality import score_public_dialogue
from tests.test_debate_quality import _decision
from tests.test_debate_quality import _public


@pytest.mark.parametrize(
    ("question", "reply", "expected"),
    [
        ("你会如何处理两边的分歧？", "我会先让两边各报一个票向，再听各自的理由。", True),
        ("你会先倾听还是先表态？", "我选先倾听，免得我的话影响其他人的判断。", True),
        ("你会先倾听还是先表态？", "我听到了。", False),
        ("你会如何处理两边的分歧？", "两边的分歧太多了。", False),
        ("你说过4号是狼，有什么依据？", "我没说过4号是狼，请你给出原话。", True),
        ("你是根据查验支持4号吗？", "公开票只能看出票向，不能证明我的查验动机。", True),
        ("你说过4号是狼，有什么依据？", "我没说过8号是狼。", False),
        ("你说过4号是狼，有什么依据？", "你说过4号是狼，有什么依据？", False),
        ("你是根据查验支持4号吗？", "我不能证明6号投过谁。", False),
    ],
)
def test_conversational_answer_does_not_imply_proven_fact(question, reply, expected):
    d = _decision(reply, history=[_public(1, "b", "1号，" + question)])
    metric = score_public_dialogue(d)
    assert metric["direct_answer"] is expected
    assert dialogue_learning_block(d, metric)


def test_only_public_committed_votes_follow_a_reply():
    from backend.eval.interactions import interactions

    players = [
        SimpleNamespace(id=pid, seat=i, name=pid, is_ai=True, agent_type="harness") for i, pid in enumerate("abc", 1)
    ]
    q = _public(1, "b", "1号，你为什么怀疑3号？")
    reply = _public(2, "a", "我收回对3号的怀疑。")
    q["phase"] = reply["phase"] = "DAY_SPEECH"
    votes = [
        {
            "id": f"v{i}",
            "seq": i,
            "day": 2,
            "phase": phase,
            "type": "VOTE_CAST",
            "visibility": "public",
            "payload": {"voter_id": "a", "target_id": "c"},
        }
        for i, phase in [(3, "DAY_BADGE_ELECTION"), (4, "DAY_VOTE")]
    ]

    def row(kind, event, **metadata):
        return {
            "id": event["id"],
            "player_id": "a",
            "day": 2,
            "phase": event["phase"],
            "action_type": kind,
            "target_id": event["payload"].get("target_id"),
            "evidence_event_ids": [event["id"]],
            "metadata": metadata,
        }

    ballot = row(
        "vote",
        votes[-1],
        policy_overridden=True,
        policy_original_option_id="vote:b",
        candidate_actions=[{"option_id": "vote:b", "target_id": "b"}, {"option_id": "vote:c", "target_id": "c"}],
    )
    speech = row("talk", reply)
    speech.update(raw_text=reply["payload"]["speech"], observation=_decision("", history=[q])["observation"])
    speech["observation"]["players"].append({"id": "c", "seat": 3})

    def summary(events):
        rows = [
            SimpleNamespace(id=d["id"], player_id="a", provider="local", metadata=d["metadata"])
            for d in (speech, ballot)
        ]
        return interactions(players, events, [speech, ballot], rows)

    assert summary([q, reply, votes[0]])["replies_with_vote"] == 0
    report = summary([q, reply, *votes])
    assert report["replies_with_vote"] == 1 and report["policy_changes"] == 1
    assert report["vote_changes"] == [{"day": 2, "seat": 1, "original": 2, "executed": 3, "pk": False}]
    before = {**_public(0, "a", "我怀疑3号。"), "phase": "DAY_SPEECH"}
    reply["payload"]["speech"] = speech["raw_text"] = "我改主意了，现在怀疑2号。"
    speech["observation"]["public_events"].insert(0, before)
    path = summary([before, q, reply, *votes])["reply_ballots"]
    assert path == [{"day": 2, "speaker": 1, "asker": 2, "before": 3, "after": 2, "executed": 3, "pk": False}]
    assert summary([{**before, "visibility": "private"}, q, reply, *votes])["reply_ballots"][0]["before"] is None
    ballot["metadata"]["candidate_actions"] = []
    assert summary([q, reply, *votes])["vote_changes"] == []
    assert summary([q, {**reply, "visibility": "private"}, *votes])["replies_with_vote"] == 0


@pytest.mark.parametrize(
    "line", ["我第2天放逐时确实投给了3号。我并没有投给3号。", "5号说那两票一样，我并没有投给3号。"]
)
def test_a_later_denial_is_not_hidden_by_an_earlier_quote(line):
    from backend.domains.werewolf.ballots import ballot_evidence

    event = {"id": "v", "day": 2, "phase": "DAY_VOTE", "payload": {"voter_id": "a", "target_id": "c"}}
    assert ballot_evidence(line, "a", {"3号": "c"}, [event], 2)[1] == ["v"]


def test_only_approved_finished_matches_expose_the_interaction_summary(tmp_path, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from backend.application.analysis import repository
    from backend.application.analysis.contracts import MatchAnalysisResponse
    from backend.db.models import Base
    from backend.db.models import Game
    from backend.db.models import PublishedReview

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    monkeypatch.setattr(repository, "SessionLocal", sessions)
    repo = repository.AnalysisRepository()
    with sessions.begin() as db:
        db.add(Game(id="g", status="running"))
        db.add(
            PublishedReview(
                game_id="g",
                status="approved",
                publish_allowed=True,
                report_json={"metadata": {"interactions": {"model_actions": 42, "private_notes": "hidden"}}},
            )
        )

    def read():
        return MatchAnalysisResponse.model_validate(repo.get_summary("g")).model_dump()["interactions"]

    assert read() is None
    with sessions.begin() as db:
        db.get(Game, "g").status = "finished"
        db.query(PublishedReview).one().publish_allowed = False
    assert read() is None
    with sessions.begin() as db:
        db.query(PublishedReview).one().publish_allowed = True
    assert read()["model_actions"] == 42 and "hidden" not in str(read())
    engine.dispose()


def test_vote_reconsiders_only_current_public_turn_and_later_replies():
    from backend.domains.werewolf.context import _decision_frame
    from tests.test_public_discussion import request
    from tests.test_public_discussion import talk

    history = (
        talk(1, "id1", "昨天的信息无关。"),
        talk(2, "id1", "我怀疑3号。", day=2),
        talk(3, "id3", "这张明票不是我投的。", day=2),
        talk(4, "id2", "内部绝密", day=2, visibility="private"),
    )
    frame = _decision_frame(request(*history, kind="vote"))
    assert frame["last_public_position"] == {"seq": 2, "text": "我怀疑3号。"}
    assert frame["later_speeches"] == [{"seq": 3, "seat": 3, "text": "这张明票不是我投的。"}]
    assert "内部绝密" not in str(frame)
    assert "last_public_position" not in _decision_frame(request(*history, kind="badge_election"))
    assert "last_public_position" not in _decision_frame(request(history[0], kind="vote"))


def test_pack_comparison_measures_switches_without_credit_for_an_existing_choice():
    from dataclasses import replace

    from backend.agent_harness import ActionOption
    from backend.agent_harness import ActionSpace
    from scripts.experiments.pack_ab import compare
    from tests.test_public_discussion import request

    req = request(kind="wolf_team_vote", role="Werewolf")
    info = req.information_state
    req = replace(
        req,
        action_space=ActionSpace(
            tuple(ActionOption(f"attack:id{i}", "attack", {"target_id": f"id{i}"}) for i in [3, 4])
        ),
        information_state=replace(
            info, observation={**info.observation, "pack_proposals": [{"from_seat": 2, "target_seat": 3}]}
        ),
    )
    result = compare([req, req], lambda r, reveal: 3)
    assert result["matched_shown"] == 2 and result["towards_proposal"] == 0
    result = compare([req, req], lambda r, reveal: 3 if reveal else 4)
    assert result["changed"] == result["towards_proposal"] == 2 and result["matched_hidden"] == 0


def test_pack_ab_changes_only_proposals_after_context_pruning():
    from dataclasses import replace

    from backend.agent_harness import PlannerContext
    from scripts.experiments.pack_ab import PackPlanner
    from tests.test_public_discussion import request

    req = request(kind="wolf_team_vote", role="Werewolf")
    info = req.information_state
    proposals = [{"from_seat": 2, "target_seat": 3}]
    req = replace(req, information_state=replace(info, observation={**info.observation, "pack_proposals": proposals}))
    ctx = PlannerContext(1, 28000, (), (), (), (), ())
    shown = PackPlanner(None, reveal=True)._prompt_payload(req, ctx, input_token_budget=6000)
    hidden = PackPlanner(None, reveal=False)._prompt_payload(
        req, replace(ctx, remaining_ms=27999), input_token_budget=6000
    )
    frame = shown["decision_context"]["current_task"]["decision_frame"]
    assert frame["proposals"] == proposals
    frame["proposals"] = []
    assert shown == hidden
    assert req.information_state.observation["pack_proposals"] == proposals


@pytest.mark.parametrize(
    "text,expected",
    [
        ("我怀疑2号。", "b"),
        ("我要投给3号。", "c"),
        ("你为什么怀疑3号？", None),
        ("他说自己怀疑2号。", None),
        ("如果要投3号，我还需要证据。", None),
        ("昨天我投给2号。", None),
        ("我不怀疑3号。", None),
        ("我收回对3号的怀疑。现在怀疑2号。", "b"),
        ("我怀疑2号，也怀疑3号。", None),
    ],
)
def test_public_position_ignores_quotes_questions_and_past_ballots(text, expected):
    from backend.eval.interactions import _single_suspect

    roster = [{"id": pid, "seat": i, "name": pid} for i, pid in enumerate("abc", 1)]
    assert _single_suspect(text, "a", roster, 2) == expected


@pytest.mark.parametrize("day", ["第1天", "第一天", "第１天"])
def test_ballot_with_explicit_day_before_phase(day):
    from backend.domains.werewolf.ballots import ballot_evidence
    from tests.test_public_discussion import ballot

    votes = [
        dict(ballot(1, "id1", "id3"), id="exile"),
        dict(ballot(2, "id1", "id4", phase="DAY_BADGE_ELECTION"), id="election"),
    ]
    aliases = {"3号": "id3", "4号": "id4"}
    assert ballot_evidence(f"我{day}放逐时投给了3号。", "id1", aliases, votes, 2) == (["exile"], [], False)
    assert ballot_evidence(f"我{day}警长选举时投给了3号。", "id1", aliases, votes, 2) == ([], ["election"], False)
    assert ballot_evidence(f"我{day}投给了3号。", "id1", aliases, votes, 2) == ([], [], True)


def test_option_order_probe_keeps_the_same_proposal_and_stable_actor_view():
    from dataclasses import replace

    from backend.agent_harness import ActionOption
    from backend.agent_harness import ActionSpace
    from backend.agent_harness import PlannerContext
    from scripts.experiments.pack_ab import PackPlanner
    from scripts.experiments.pack_ab import compare_order
    from tests.test_public_discussion import request

    req = request(kind="wolf_team_vote", role="Werewolf")
    info = req.information_state
    req = replace(
        req,
        action_space=ActionSpace(
            tuple(ActionOption(f"attack:id{i}", "attack", {"target_id": f"id{i}"}) for i in [3, 4])
        ),
        information_state=replace(
            info, observation={**info.observation, "pack_proposals": [{"from_seat": 2, "target_seat": 3}]}
        ),
    )
    ctx = PlannerContext(1, 28000, (), (), (), (), ())
    normal = PackPlanner(None, reveal=True)._prompt_payload(req, ctx, input_token_budget=6000)
    flipped = PackPlanner(None, reveal=True, reverse_options=True)._prompt_payload(req, ctx, input_token_budget=6000)
    assert normal["action_options"][0]["option_id"] != flipped["action_options"][0]["option_id"]
    normal["action_options"].reverse()
    assert normal == flipped
    stats = compare_order(
        [req], lambda r, reverse_options: normal["action_options"][0 if reverse_options else -1]["target_seat"]
    )
    assert stats["followed_first_both"] == 1 and stats["changed"] == 1
    stats = compare_order([req], lambda r, reverse_options: 3)
    assert stats["followed_first_both"] == 0 and stats["changed"] == 0


def test_wolf_option_seats_are_stable_across_retries_and_varied_across_nights():
    from dataclasses import replace

    from backend.agent_harness import ActionOption
    from backend.agent_harness import ActionSpace
    from backend.domains.werewolf.planner import LLMActionPlanner
    from tests.test_public_discussion import CTX
    from tests.test_public_discussion import request

    req = request(kind="wolf_team_vote", role="Werewolf")
    original = tuple(ActionOption(f"attack:id{i}", "attack", {"target_id": f"id{i}"}) for i in [2, 3, 4])
    req = replace(req, action_space=ActionSpace(original))
    orders = set()
    for day in range(1, 9):
        view = req.information_state.observation
        view["day"] = day
        shown = LLMActionPlanner._prompt_payload(req, CTX)["action_options"]
        assert {o["target_seat"] for o in shown} == {2, 3, 4}
        assert all(o["parameters"] == {"target_id": f"id{o['target_seat']}"} for o in shown)
        ids = [o["option_id"] for o in shown]
        orders.add(tuple(ids))
        assert req.action_space.options == original
        assert LLMActionPlanner._repair_context(req, "", "")["legal_options"] == ids
        assert (
            LLMActionPlanner._submit_action_tool(req)["function"]["parameters"]["properties"]["option_id"]["enum"]
            == ids
        )
        retry = replace(
            req,
            request_id="different-attempt",
            episode_id="mirrored-game",
            memory_scope=replace(req.memory_scope, episode_id="mirrored-game"),
        )
        assert LLMActionPlanner._prompt_payload(retry, CTX)["action_options"] == shown
        # A fresh seeded game issues new actor and target IDs, even with the same roster.
        roster = [dict(p, id=p["id"] + "-new") for p in view["players"]]
        fresh = replace(
            retry,
            actor=replace(req.actor, actor_id="id1-new"),
            memory_scope=replace(retry.memory_scope, actor_id="id1-new"),
            information_state=replace(
                req.information_state, observation={**view, "players": roster, "self_player": roster[0]}
            ),
            action_space=ActionSpace(
                tuple(ActionOption(f"attack:id{i}-new", "attack", {"target_id": f"id{i}-new"}) for i in [2, 3, 4])
            ),
        )
        next_order = LLMActionPlanner._prompt_payload(fresh, CTX)["action_options"]
        assert [o["target_seat"] for o in next_order] == [o["target_seat"] for o in shown]
    assert len(orders) >= 2
    day_request = replace(req, decision_point=replace(req.decision_point, kind="werewolf.vote"))
    options = LLMActionPlanner._prompt_payload(day_request, CTX)["action_options"]
    assert [x["option_id"] for x in options] == [o.option_id for o in original]
    assert all("target_seat" not in x for x in options)
