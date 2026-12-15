"""Regression cases for evidence flowing from replay to scoring and advice."""

import json
from types import SimpleNamespace

import pytest

from backend.domains.werewolf.lessons import advice_for
from backend.engine.models import Alignment
from backend.engine.models import EventType
from backend.engine.models import GameEvent
from backend.engine.models import GameState
from backend.engine.models import Phase
from backend.engine.models import Player
from backend.engine.models import Role
from backend.eval.knowledge_abstractor import KnowledgeAbstractor
from backend.eval.per_step_scorer import PerStepScorer
from backend.eval.per_step_scorer import PlayerReviewReport
from backend.eval.per_step_scorer import ScoredStep
from backend.eval.per_step_scorer import _visible_context
from backend.eval.post_game import build_speech_acts_from_decisions
from backend.eval.track_b import ReplayBundleBuilder
from backend.eval.track_b import SpeechActAnalyzer
from backend.eval.track_b import SuspicionMatrixBuilder


@pytest.fixture
def state():
    return GameState(
        id="game",
        phase=Phase.DAY_SPEECH,
        day=1,
        players=[
            Player("a", 1, "林岚", Role.SEER, Alignment.VILLAGE),
            Player("b", 2, "许舟", Role.WEREWOLF, Alignment.WOLF),
            Player("c", 12, "宋雨", Role.VILLAGER, Alignment.VILLAGE),
        ],
    )


def vote(seq=1, *, voter="a", target="b", phase=Phase.DAY_VOTE, visibility="public", **payload):
    return GameEvent.create(
        seq=seq,
        day=1,
        phase=phase,
        type=EventType.VOTE_CAST,
        visibility=visibility,
        payload={"voter_id": voter, "target_id": target, **payload},
    )


def talk(text, seq=4):
    return GameEvent.create(
        seq=seq,
        day=1,
        phase=Phase.DAY_SPEECH,
        type=EventType.CHAT_MESSAGE,
        visibility="public",
        payload={"actor_id": "a", "speech": text},
    )


@pytest.mark.parametrize(
    "text,suspects,defended,claim",
    [
        ("女巫先别救，我不投许舟。我保十二号，怀疑２号。", ["b"], ["c"], None),
        ("我不怀疑许舟，也不投12号。我不是预言家。", [], [], None),
        ("我是预言家，我投宋雨，许舟不像狼。", ["c"], ["b"], "Seer"),
        ("许舟投了宋雨，我先听宋雨解释。", [], [], None),
        ("许舟投宋雨，我保持观望。", [], [], None),
        ("许舟有点可疑，我还没想好。", ["b"], [], None),
        ("许舟怀疑宋雨，我等宋雨回应。", [], [], None),
        ("我觉得十二号是狼，二号是好人。", ["c"], ["b"], None),
        ("许舟提到宋雨。I vote 宋雨", ["c"], [], None),
    ],
)
def test_review_and_scoring_share_target_resolution(state, text, suspects, defended, claim):
    state.events = [talk(text)]
    review = SpeechActAnalyzer().analyze(state)[0]
    score = build_speech_acts_from_decisions(
        [
            {
                "id": "step",
                "player_id": "a",
                "phase": "DAY_SPEECH",
                "raw_text": text,
                "observation": {"player_id": "a", "players": [p.public_dict() for p in state.players]},
            }
        ]
    )[0]
    assert review.suspected_players == score["suspected_players"] == suspects
    assert review.defended_players == score["defended_players"] == defended
    assert score["claimed_role"] == claim
    assert review.stance == score["stance"]


def test_vote_grounding_requires_public_prior_exact_pair(state):
    events = [
        vote(voter="b", target="c"),
        vote(2, voter="c", target="b", visibility="private"),
        vote(3, voter="a", target="c"),
        talk("许舟投了宋雨，宋雨投了许舟。"),
        vote(5, voter="c", target="b"),
    ]
    state.events = events
    assert SpeechActAnalyzer().analyze(state)[0].grounded_event_ids == [events[0].id]
    acts = build_speech_acts_from_decisions(
        [
            {
                "player_id": "a",
                "phase": "DAY_SPEECH",
                "raw_text": events[3].payload["speech"],
                "observation": {
                    "player_id": "a",
                    "players": [p.public_dict() for p in state.players],
                    "public_events": [e.to_dict() for e in events[:3]],
                },
            }
        ]
    )
    assert acts[0]["grounded_event_ids"] == [events[0].id]
    assert ReplayBundleBuilder()._event_payload(events[0])["seq"] == 1


def test_public_pressure_is_invariant_to_hidden_identity_and_ignores_election(state):
    state.events = [vote(phase=Phase.DAY_BADGE_ELECTION), vote(2, vote_weight=1.5)]
    before = SuspicionMatrixBuilder().build(state, [])
    state.players[1].alignment = Alignment.VILLAGE
    assert before == SuspicionMatrixBuilder().build(state, [])
    assert before[0].target_scores == dict.fromkeys("abc", 0.5)
    assert before[1].target_scores == {"a": 0.5, "b": 0.62, "c": 0.5}
    assert before[1].evidence_event_ids["b"] == [state.events[1].id]


def row(key, target="b", events=(), **metadata):
    return SimpleNamespace(
        id=key,
        phase="DAY_VOTE",
        day=1,
        player_id="a",
        is_valid=True,
        observation={"player_id": "a", "public_events": [e.to_dict() for e in events]},
        parsed_action={"target_id": target, "action_type": "vote", "vote_weight": 9, "metadata": metadata},
    )


def test_repeated_vote_uses_persisted_ballot_only_once_and_in_order(state):
    from backend.eval.post_game import _build_state_dict
    from backend.eval.post_game import build_scoring_inputs

    state.events = [vote(vote_weight=1.5), vote(3, is_pk_vote=True, vote_weight=1.5)]
    inputs = build_scoring_inputs([row("x"), row("y", events=state.events[:1]), row("z")], state)
    first, pk, extra = PerStepScorer().score_all(inputs, _build_state_dict(state), [])
    for idx, step in enumerate([first, pk]):
        assert step.impact == pytest.approx(0.9)
        assert step.metadata["evidence_event_ids"] == [state.events[idx].id]
        assert step.metadata["is_pk_vote"] is bool(idx)
    assert extra.metadata["learning_block_reason"] == "unmatched_vote"
    assert extra.correctness == 0.5
    for bad in (row("wrong", "c"), row("past", events=state.events)):
        inputs = build_scoring_inputs([bad], state)
        assert (
            PerStepScorer().score_all(inputs, _build_state_dict(state), [])[0].metadata["learning_block_reason"]
            == "unmatched_vote"
        )


@pytest.mark.parametrize("key", ["policy_overridden", "speech_rewritten", "fallback_used", "safe_degradation_used"])
def test_interventions_remain_auditable_without_teaching_them(state, key):
    from backend.eval.post_game import _build_state_dict
    from backend.eval.post_game import build_learning_reviews
    from backend.eval.post_game import build_scoring_inputs

    state.events = [vote(vote_weight=1.5)]
    inputs = build_scoring_inputs([row("x", **{key: True})], state)
    scores = PerStepScorer().score_all(inputs, _build_state_dict(state), [])
    assert len(scores) == 1 and scores[0].metadata["learning_block_reason"] == key
    assert build_learning_reviews(state.id, scores, inputs) == []


def test_judge_context_maps_names_without_roles_and_stays_valid_json(state):
    view = {
        "player_id": "a",
        "players": [dict(p.public_dict(), role="秘密", persona="私密") for p in state.players],
        "public_events": [talk("测试" * 150).to_dict() for _ in range(8)],
    }
    context = _visible_context({"player_id": "a", "observation": view})
    assert json.loads(context)
    assert len(context) <= 2400 and "宋雨" in context and "秘密" not in context and "私密" not in context


def test_split_panel_preserves_median_but_is_not_a_learning_signal(monkeypatch):
    from backend.eval.llm_judge import LLMJudgePanel
    from backend.eval.post_game import build_learning_reviews

    votes = iter([8, 9, 1, 10])

    def verdict(*args, **kwargs):
        value = next(votes)
        return json.dumps({"T1_score": value, "T2_score": value})

    monkeypatch.setattr(LLMJudgePanel, "_call_llm", verdict)
    d = {"id": "x", "player_id": "a", "phase": "DAY_VOTE", "action_type": "vote", "player_role": "Seer"}
    scores = PerStepScorer(object()).score_all([d], {}, [], light_llm=True, heavy_llm=True)
    assert scores[0].overall_score == 0.9
    assert scores[0].metadata["learning_block_reason"] == "judge_disagreement"
    assert build_learning_reviews("game", scores, [d]) == []


def test_hunter_and_role_specific_advice(state):
    from backend.eval.post_game import _build_state_dict

    d = {"phase": "HUNTER_SHOOT", "action_type": "shoot"}
    hit, miss = PerStepScorer().score_all([dict(d, target_id=t) for t in ("b", "c")], _build_state_dict(state), [])
    assert hit.correctness > miss.correctness
    assert advice_for("HUNTER_SHOOT", "Hunter", "shoot")
    assert not advice_for("NIGHT_SEER_ACTION", "Seer", "witch_poison")
    assert not advice_for("NIGHT_WITCH_ACTION", "Seer", "witch_poison")
    assert not advice_for("NIGHT_SEER_ACTION", "Witch", "witch_poison")
    assert not advice_for("DAY_VOTE", "Seer", "skip")


def test_single_game_contributes_once_per_tip_independent_of_player_order():
    reviews = [
        PlayerReviewReport(
            game_id="g",
            player_id=pid,
            role="Villager",
            scored_steps=[
                ScoredStep(
                    step_id=pid,
                    phase="DAY_VOTE",
                    role="Villager",
                    step_type="vote",
                    step_score=value,
                    is_highlight=True,
                    lesson_tags=["advice-v2"],
                    lesson_abstract="核对票型",
                )
            ],
        )
        for pid, value in (("a", 0.76), ("b", 0.94))
    ]
    for ordering in (reviews, reviews[::-1]):
        lessons = KnowledgeAbstractor().abstract_from_game(ordering)["Villager"]
        assert [(x.source_player_id, x.quality_score) for x in lessons] == [("b", 0.94)]


def test_badge_transfer_reuses_vote_action_but_is_not_an_exile_ballot(state):
    from backend.eval.post_game import build_scoring_inputs

    transfer = row("transfer")
    transfer.phase = "BADGE_TRANSFER"
    inputs = build_scoring_inputs([transfer], state)
    assert "learning_block_reason" not in inputs[0]
    assert "vote_weight" not in inputs[0]
    assert PerStepScorer().score_all(inputs, {}, [])[0].scoring_tier == "deterministic_generic"


def test_private_night_action_requires_an_exact_event_but_keeps_payload_out_of_advice(state):
    from backend.eval.post_game import _build_state_dict
    from backend.eval.post_game import build_learning_reviews
    from backend.eval.post_game import build_scoring_inputs

    action = row("check")
    action.phase = "NIGHT_SEER_ACTION"
    action.parsed_action = {"action_type": "divine", "target_id": "b"}
    e = GameEvent.create(
        day=1,
        phase=Phase.NIGHT_SEER_ACTION,
        type=EventType.NIGHT_ACTION,
        visibility="private",
        visible_to=["a"],
        payload={"actor_id": "a", "target_id": "b", "action_type": "divine", "reasoning": "隐私字段"},
    )
    state.events = [e]
    inputs = build_scoring_inputs([action], state)
    scores = PerStepScorer().score_all(inputs, _build_state_dict(state), [])
    reviews = build_learning_reviews(state.id, scores, inputs)
    assert reviews[0].scored_steps[0].evidence_event_ids == [e.id]
    assert "隐私字段" not in str(reviews)
    e.payload["target_id"] = "c"
    inputs = build_scoring_inputs([action], state)
    scores = PerStepScorer().score_all(inputs, _build_state_dict(state), [])
    assert scores[0].metadata["learning_block_reason"] == "unmatched_action"
    assert build_learning_reviews(state.id, scores, inputs) == []


def test_an_unavailable_panel_cannot_turn_one_high_judgment_into_a_lesson(monkeypatch):
    from backend.eval.llm_judge import LLMJudgePanel
    from backend.eval.post_game import build_learning_reviews

    answers = iter(['{"T1_score":10,"T2_score":10}', "{}", "{}", "{}"])
    monkeypatch.setattr(LLMJudgePanel, "_call_llm", lambda *args, **kwargs: next(answers))
    d = {"id": "u", "player_id": "a", "phase": "DAY_VOTE", "action_type": "vote", "player_role": "Seer"}
    scores = PerStepScorer(object()).score_all([d], {}, [], light_llm=True, heavy_llm=True)
    assert scores[0].overall_score == 1
    assert scores[0].metadata["learning_block_reason"] == "panel_unavailable"
    assert build_learning_reviews("g", scores, [d]) == []


def test_repeating_empty_speech_does_not_increase_reasoning_quality():
    base = {"phase": "DAY_SPEECH", "action_type": "talk", "player_id": "a", "id": "step"}

    def quality(text):
        d = dict(base, raw_text=text)
        return PerStepScorer().score_all([d], {}, build_speech_acts_from_decisions([d]))[0].reasoning_quality

    assert quality("再想想。" * 60) == quality("再想想。")
    assert quality("因为前两轮改票，所以我怀疑二号。") > quality("再想想。" * 60)


def test_two_games_produce_one_recallable_tip_and_retries_do_not_count_twice(state, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from backend.application.analysis import repository
    from backend.application.matches.recall import snapshot_advice
    from backend.db import database
    from backend.db.models import AgentDecision
    from backend.db.models import Base
    from backend.db.models import Game
    from backend.db.models import Player as PlayerRow
    from backend.db.models import PublishedReview
    from backend.db.models import StrategyKnowledgeDoc
    from backend.db.models import TrackCPostGameJob
    from backend.eval.knowledge_abstractor import store_lessons_to_db
    from backend.eval.post_game import _build_state_dict
    from backend.eval.post_game import build_learning_reviews
    from backend.eval.post_game import build_scoring_inputs

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    monkeypatch.setattr(repository, "SessionLocal", sessions)
    monkeypatch.setattr(database, "SessionLocal", sessions)
    monkeypatch.delenv("TIER_EXPERIMENT_ID", raising=False)

    def snapshot():
        with sessions() as db:
            return snapshot_advice(db, "next", ["Seer"], 9)

    event_ids = set()
    for index, gid in enumerate(["g1", "g2"]):
        with sessions.begin() as db:
            db.add(Game(id=gid, status="finished"))
            player = PlayerRow(game_id=gid, name="示例", seat_no=1, role="Seer")
            db.add(player)
            db.flush()
            db.add(AgentDecision(id="decision-" + gid, game_id=gid, player_id=player.id, provider="local"))
            db.add(PublishedReview(game_id=gid, status="approved", publish_allowed=True))
            db.add(TrackCPostGameJob(game_id=gid, status="running"))
        state.id = gid
        state.events = [vote(vote_weight=1.5)]
        event_ids.add(state.events[0].id)
        d = row("decision-" + gid)
        d.parsed_action["reasoning"] = "因为公开发言发生了变化，所以先看投票。"
        inputs = build_scoring_inputs([d], state)
        scores = PerStepScorer().score_all(inputs, _build_state_dict(state), [])
        reviews = build_learning_reviews(gid, scores, inputs)
        lessons = KnowledgeAbstractor().abstract_from_game(reviews)["Seer"]
        assert store_lessons_to_db(lessons) == 1
        assert store_lessons_to_db(lessons) == 0
        assert repository.AnalysisRepository().promote_advice(gid) == 0
        assert snapshot() == {}  # Promotion also requires successful completion.
        with sessions.begin() as db:
            job = db.query(TrackCPostGameJob).filter_by(game_id=gid).one()
            job.status = "completed"
            job.extra_metadata = {"learning_status": "completed"}
        assert repository.AnalysisRepository().promote_advice(gid) == index
        if index == 0:
            assert snapshot() == {}
    assert snapshot() == {"Seer": {"DAY_VOTE": [advice_for("DAY_VOTE", "Seer", "vote")]}}
    with sessions.begin() as db:
        doc = db.query(StrategyKnowledgeDoc).one()
        assert set(doc.source_event_ids) == event_ids
        assert set(doc.source_report_ids) == {"g1", "g2"}
        assert doc.usage_count == 0
        db.query(TrackCPostGameJob).filter_by(game_id="g1").one().status = "failed"
    assert snapshot() == {}
