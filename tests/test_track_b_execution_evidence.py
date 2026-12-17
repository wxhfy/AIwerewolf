"""Execution evidence should be reproducible from the visible turn, not a prior draft."""

from types import SimpleNamespace

import pytest

from backend.engine.game import WerewolfGame
from backend.engine.models import ActionType
from backend.engine.models import Alignment
from backend.engine.models import Decision
from backend.engine.models import EventType
from backend.engine.models import GameEvent
from backend.engine.models import Phase
from backend.engine.models import Player
from backend.engine.models import Role
from backend.eval.per_step_scorer import PerStepScorer
from backend.eval.post_game import _build_state_dict
from backend.eval.post_game import build_learning_reviews
from backend.eval.post_game import build_scoring_inputs
from backend.eval.post_game import build_speech_acts_from_decisions
from backend.eval.track_b import SpeechActAnalyzer
from backend.eval.track_b import SuspicionMatrixBuilder


@pytest.fixture
def game():
    match = WerewolfGame(
        players=[
            Player("a", 1, "林岚", Role.SEER, Alignment.VILLAGE),
            Player("b", 2, "许舟", Role.WEREWOLF, Alignment.WOLF),
            Player("c", 3, "宋雨", Role.VILLAGER, Alignment.VILLAGE),
        ],
        seed=2,
    )
    for player, name in zip(match.state.players, ("林岚", "许舟", "宋雨"), strict=True):
        player.name = name
    match.state.phase = Phase.DAY_SPEECH
    match.state.day = 3
    return match


def emit(game, text, **metadata):
    state = game.state
    record = SimpleNamespace(
        id=f"d{len(state.decision_records)}",
        player_id="a",
        day=state.day,
        phase=state.phase.value,
        is_valid=True,
        parsed_action={"action_type": "talk", "speech": text, "metadata": metadata},
        observation={
            "player_id": "a",
            "players": [p.public_dict() for p in state.players],
            "public_events": [e.to_dict() for e in state.events if e.visibility == "public"],
        },
    )
    state.decision_records.append(record)
    game._emit_speech(state.players[0], Decision("a", ActionType.TALK, speech=text, metadata=metadata), {})


def ballot(game, target, day=2, *, badge=False, pk=False):
    e = GameEvent.create(
        seq=len(game.state.events) + 1,
        day=day,
        phase=Phase.DAY_BADGE_ELECTION if badge else Phase.DAY_VOTE,
        type=EventType.VOTE_CAST,
        visibility="public",
        payload={"voter_id": "b", "target_id": target, "badge_election": badge, "is_pk_vote": pk},
    )
    game.state.events.append(e)
    return e.id


def score(state):
    data = build_scoring_inputs(state.decision_records, state)
    acts = build_speech_acts_from_decisions(data)
    scores = PerStepScorer().score_all(data, _build_state_dict(state), acts)
    reviews = build_learning_reviews(state.id, scores, data)
    return data, acts, scores, {s.step_id for r in reviews for s in r.scored_steps}


@pytest.mark.parametrize("metadata", [{}, {"segments": ["许舟投了宋雨。", "我保林岚。"]}])
def test_replay_joins_one_turn_and_removes_neither_the_next_turn_nor_its_evidence(game, metadata):
    emit(game, "分析：隐藏推理。\n\n许舟投了宋雨。\n\n我保林岚。", **metadata)
    emit(game, "现在请许舟解释。")
    state = game.state
    data, _, scores, _ = score(state)
    assert [s.metadata.get("evidence_event_ids") for s in scores] == [
        [e.id for e in state.events[:2]],
        [state.events[2].id],
    ]
    assert "隐藏推理" not in data[0]["raw_text"]
    assert "我保林岚" in data[0]["raw_text"]


def test_loaded_harness_skills_are_preserved_in_track_b_scoring_input(game):
    emit(
        game,
        "二号，你上一轮的票型和刚才的说法对不上，能解释一下吗？",
        harness_loaded_skills=["werewolf.challenge_and_reply"],
    )
    decision = build_scoring_inputs(game.state.decision_records, game.state)[0]
    assert decision["metadata"]["harness_loaded_skills"] == ["werewolf.challenge_and_reply"]


@pytest.mark.parametrize("damage", ["missing", "order", "count", "text", "private"])
def test_broken_group_cannot_steal_the_next_turn(game, damage):
    emit(game, "我怀疑许舟。\n\n我保宋雨。")
    emit(game, "接着听。")
    state = game.state
    if damage == "missing":
        del state.events[1]
    elif damage == "order":
        state.events[1].payload["segment_index"] = 3
    elif damage == "count":
        state.events[1].payload["segment_total"] = 3
    elif damage == "text":
        state.events[1].payload["speech"] = "不一致"
    else:
        state.events[1].visibility = "private"
    _, _, scores, admitted = score(state)
    assert scores[0].metadata.get("learning_block_reason") == "unmatched_speech"
    assert scores[1].metadata.get("evidence_event_ids") == [state.events[-1].id]
    assert admitted == {"d1"}


def test_cited_exile_cannot_borrow_support_from_badge_or_an_older_round(game):
    ballot(game, "c", day=1)
    ballot(game, "c", badge=True)
    current = ballot(game, "a")
    emit(game, "许舟昨天投了宋雨，所以我怀疑许舟，先请他解释改票原因。")
    _, acts, scores, admitted = score(game.state)
    review = SpeechActAnalyzer().analyze(game.state)[0]
    assert acts[0]["grounded_event_ids"] == review.grounded_event_ids == []
    assert scores[0].metadata["conflicting_event_ids"] == [current]
    assert scores[0].metadata["learning_block_reason"] == "vote_record_conflict"
    assert "vote_record_conflict" in review.risk_flags
    assert not admitted


def test_last_round_follows_pk_and_citations_remain_auditable(game):
    ballot(game, "c")
    pk = ballot(game, "a", pk=True)
    emit(game, "许舟上轮投了林岚，所以我怀疑许舟，请说明你的理由。")
    _, acts, scores, admitted = score(game.state)
    assert acts[0]["grounded_event_ids"] == [pk]
    assert scores[0].metadata["grounded_event_ids"] == [pk]
    assert scores[0].metadata["evidence_event_ids"] == [game.state.events[-1].id]
    assert admitted == {"d0"}


def test_badge_requires_explicit_election_and_a_question_is_not_a_lie(game):
    badge = ballot(game, "c", badge=True)
    emit(game, "许舟投了宋雨，我先听发言。")
    emit(game, "警长竞选时，许舟投了宋雨。")
    emit(game, "许舟昨天投了林岚吗？")
    _, acts, _, _ = score(game.state)
    assert [a["grounded_event_ids"] for a in acts] == [[], [badge], []]
    assert all("vote_record_conflict" not in a["risk_flags"] for a in acts)


def test_public_team_discussion_and_hedging_do_not_create_violation_pressure(game):
    emit(game, "狼队不一定会保队友，这个判断我还需要再听一轮。")
    state = game.state
    acts = SpeechActAnalyzer().analyze(state)
    snap = SuspicionMatrixBuilder().build(state, acts)[-1]
    assert not {"private_info_leak_risk", "fabrication_risk"}.intersection(acts[0].risk_flags)
    assert snap.target_scores["a"] == 0.5


def test_event_side_intervention_alone_blocks_learning_without_publishing_the_reason(game):
    emit(game, "请先看公开票型。")
    game.state.events[0].payload.update(agent_speech_rewritten=True, agent_speech_policy_violations=["内部原始标签"])
    _, _, scores, admitted = score(game.state)
    assert not admitted
    assert scores[0].metadata["learning_block_reason"] == "speech_rewritten"
    assert "内部原始标签" not in str(scores)


def test_human_speech_and_invalid_weight_never_become_autonomous_evidence(game):
    game.state.players[0].is_ai = False
    emit(game, "我怀疑许舟，所以请大家重新核对上一轮的投票。")
    _, _, scores, admitted = score(game.state)
    assert not admitted
    assert scores[0].metadata["learning_block_reason"] == "non_model"
    game.state.players[0].is_ai = True
    ballot(game, "a", day=3)
    game.state.events[-1].payload["vote_weight"] = 4
    row = SimpleNamespace(
        id="x",
        day=3,
        phase="DAY_VOTE",
        player_id="b",
        is_valid=True,
        parsed_action={"action_type": "vote", "target_id": "a"},
        observation={"player_id": "b"},
    )
    game.state.decision_records = [row]
    _, _, scores, admitted = score(game.state)
    assert scores[0].metadata["learning_block_reason"] == "invalid_vote_weight"
    assert not admitted


def test_vote_padding_and_unsourced_seat_number_cannot_promote_a_decision(game):
    scorer = PerStepScorer()

    def vote(text):
        return scorer.score_vote(
            {"player_id": "a", "target_id": "b", "day": 1, "raw_text": text}, _build_state_dict(game.state)
        )

    short, padded, random_seat = vote("看一看。"), vote("看一看。" * 60), vote("看一看。99号")
    assert short.overall_score == padded.overall_score == random_seat.overall_score < 0.75


@pytest.mark.parametrize("damage", ["target", "id", "phase", "day", "seq", "weight", "owner"])
def test_observed_votes_must_be_authentic_before_credit_or_learning(game, damage):
    ballot(game, "a")
    emit(game, "许舟昨天投了宋雨，所以我怀疑许舟，先请他解释改票原因。")
    row = game.state.decision_records[0]
    observed = row.observation["public_events"][0]
    if damage == "target":
        observed["payload"] = {**observed["payload"], "target_id": "c"}
    elif damage == "weight":
        observed["payload"] = {**observed["payload"], "vote_weight": 1.5}
    elif damage == "owner":
        row.observation["player_id"] = "b"
    else:
        observed[damage] = {"id": "missing", "phase": "DAY_BADGE_ELECTION", "day": 1, "seq": 0}[damage]
    _, acts, scores, admitted = score(game.state)
    assert not admitted
    assert not acts[0]["grounded_event_ids"] and not acts[0]["conflicting_event_ids"]
    assert scores[0].metadata["learning_block_reason"] in {"unverified_view", "unverified_vote_history"}
    assert not scores[0].needs_light_llm


def test_explicit_private_source_gets_audited_without_treating_it_as_public_fact(game):
    emit(game, "private_reason 写着这个结果，所以我怀疑许舟。")
    _, _, scores, admitted = score(game.state)
    assert scores[0].metadata["learning_block_reason"] == "private_info_leak_risk"
    assert not admitted


@pytest.mark.parametrize("damage", ["text", "actor", "id", "visibility", "duplicate"])
def test_mismatched_public_challenge_cannot_supply_learning_evidence(game, damage):
    original = GameEvent.create(
        seq=1,
        day=3,
        phase=Phase.DAY_SPEECH,
        type=EventType.CHAT_MESSAGE,
        visibility="public",
        payload={"actor_id": "b", "speech": "一号，你为什么说三号不可信？"},
    )
    game.state.events.append(original)
    emit(game, "二号，因为三号不肯解释自己的判断，所以我说三号不可信。")
    import copy

    record = game.state.decision_records[0]
    history = copy.deepcopy(record.observation["public_events"])
    record.observation["public_events"] = history
    if damage == "text":
        history[0]["payload"]["speech"] = "一号，你为什么要保三号？"
    elif damage == "actor":
        history[0]["payload"]["actor_id"] = "c"
    elif damage == "id":
        history[0]["id"] = "missing"
    elif damage == "visibility":
        history[0]["visibility"] = "private"
    else:
        history.append(history[0])
    data, _, scores, admitted = score(game.state)
    assert data[0]["view_error"] == "unverified_speech_history"
    assert not scores[0].metadata.get("dialogue_quality")
    assert not admitted


@pytest.mark.parametrize(
    "line,unverified",
    [
        ("警长选举我的票确实给了1号，但这不代表我会信任他的所有判断。", True),
        ("警长选举时，我把票投给了宋雨。", True),
        ("我的票给了3号。", True),
        ("我没投给3号。", False),
        ("要是我的票给了3号，你会怀疑我吗？", False),
        ("我打算投给3号。", False),
        ("我相信3号的判断。", False),
        ("警长选举时，许舟把票投给了3号。", False),
    ],
)
def test_missing_public_vote_cannot_supply_a_lesson_or_prove_a_lie(game, line, unverified):
    ballot(game, "c", badge=True)
    emit(game, line)
    _, acts, scores, admitted = score(game.state)
    assert not acts[0]["conflicting_event_ids"]
    assert (scores[0].metadata.get("learning_block_reason") == "unverified_ballot_claim") == unverified
    assert ("d0" in admitted) != unverified


@pytest.mark.parametrize("reference", [1, 2, 99])
def test_added_reply_has_to_match_its_public_question_not_a_later_mention(game, reference):
    game._log(EventType.CHAT_MESSAGE, "public", {"actor_id": "b", "speech": "1号，你为什么坚持要听改票理由？"})
    game._log(EventType.CHAT_MESSAGE, "public", {"actor_id": "c", "speech": "2号，你怎么理解1号的改票理由？"})
    emit(game, "因为只有知道改票理由，才能看出谁在跟票，所以我坚持先听解释。")
    game.state.events[-1].payload.update(kind="hearing_reply", reply_to_seq=reference)
    data, _, scores, admitted = score(game.state)
    if reference == 1:
        assert scores[0].metadata["dialogue_quality"]["evidence_event_ids"] == [game.state.events[0].id]
        assert "d0" in admitted
    else:
        assert data[0]["learning_block_reason"] == "unverified_reply_source"
        assert not admitted and not scores[0].metadata.get("dialogue_quality")
