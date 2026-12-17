"""Follow independent source decisions through completion, claim and the final model payload."""

import json
from uuid import uuid4

import pytest
from sqlalchemy import create_engine

from backend.db.database import SessionLocal
from backend.db.database import init_db
from backend.db.models import AgentDecision
from backend.db.models import Base
from backend.db.models import Game
from backend.db.models import Player
from backend.db.models import PublishedReview
from backend.db.models import TrackCPostGameJob
from backend.domains.werewolf.lessons import advice_for


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/learning.sqlite")
    Base.metadata.create_all(engine)
    original = SessionLocal.kw["bind"]
    monkeypatch.delenv("TIER_EXPERIMENT_ID", raising=False)
    monkeypatch.setenv("TRACK_C_RECALL_ENABLED", "true")
    SessionLocal.configure(bind=engine)
    try:
        yield
    finally:
        SessionLocal.configure(bind=original)
        engine.dispose()


def _source(status="completed", provider="local"):
    init_db()
    mid, player, token = (str(uuid4()) for _ in range(3))
    with SessionLocal.begin() as db:
        db.add(Game(id=mid, status="finished"))
        db.flush()
        db.add(Player(id=player, game_id=mid, seat_no=1, name="示例", role="Villager"))
        db.flush()
        db.add(AgentDecision(game_id=mid, player_id=player, provider=provider, phase="DAY_VOTE"))
        db.add(PublishedReview(game_id=mid, status="approved", publish_allowed=True))
        db.add(
            TrackCPostGameJob(
                game_id=mid,
                status=status,
                claim_token=token if status == "running" else None,
                extra_metadata={"learning_status": status},
            )
        )
    return mid, token


def test_advice_survives_budget_only_when_it_can_fit_alongside_key_evidence():
    from backend.domains.werewolf.context_budget import ContextTokenBudgetManager

    tip = {"source": "track_c", "version": "advice-v2", "content": [advice_for("DAY_VOTE", "Villager", "vote")]}
    vote = {"kind": "vote", "seq": 1, "text": "1号投给3号"}
    payload = {
        "decision_context": {
            "external_knowledge": [tip],
            "public_timeline": [vote],
            "agent_state": {"recalled_episodes": [{"text": "旧的猜想" * 160}]},
        }
    }
    fit = ContextTokenBudgetManager().fit(payload, input_token_budget=900)
    assert fit["decision_context"]["external_knowledge"] == [tip]
    assert fit["decision_context"]["public_timeline"] == [vote]
    assert fit["context_manifest"]["context_budget"]["cross_episode_tips_in_prompt"] == 1
    tight = ContextTokenBudgetManager().fit(payload, input_token_budget=480)
    assert tight["decision_context"]["external_knowledge"] == []
    assert tight["decision_context"]["public_timeline"] == [vote]
    assert tight["context_manifest"]["context_budget"]["cross_episode_tips_in_prompt"] == 0


def _lesson(mid, quality, *, phase="DAY_VOTE", action="vote", dialogue_mode=""):
    from backend.eval.knowledge_abstractor import AbstractedLesson

    return AbstractedLesson(
        source_game_id=mid,
        source_player_id="private",
        source_step_id="step-" + mid,
        target_role="Villager",
        phase=phase,
        tags=["advice-v2"],
        quality_score=quality,
        recommended_action=advice_for(phase, "Villager", action, dialogue_mode=dialogue_mode),
    )


def test_batch_keeps_independent_sources_and_rejects_a_failed_origin(isolated):
    from backend.application.analysis.repository import AnalysisRepository
    from backend.db.models import StrategyKnowledgeDoc
    from backend.eval.knowledge_abstractor import store_lessons_to_db

    a, _ = _source()
    b, _ = _source(status="failed")
    batch = [_lesson(a, 0.8), _lesson(a, 0.8), _lesson(b, 0.9)]
    store_lessons_to_db(batch)
    assert store_lessons_to_db(batch) == 0
    with SessionLocal() as db:
        item = db.query(StrategyKnowledgeDoc).one()
        assert set(item.source_report_ids) == {a, b}
        assert item.quality_score == 0.85
    assert AnalysisRepository().promote_advice(a) == 0


@pytest.mark.parametrize("provider", ["fake", " Fake ", None, " "])
def test_invalid_source_never_promotes_even_at_high_quality(isolated, provider):
    from backend.application.analysis.repository import AnalysisRepository
    from backend.eval.knowledge_abstractor import store_lessons_to_db

    a, _ = _source()
    b, _ = _source(provider=provider)
    for mid in [a, b]:
        assert store_lessons_to_db([_lesson(mid, 0.9)]) == 1
    assert AnalysisRepository().promote_advice(a) == 0
    summary = AnalysisRepository().get_summary(b)
    assert summary["learning_status"] == "blocked"
    assert summary["learning_block_reason"] == (
        "simulated_model" if provider and provider.strip() else "missing_provider"
    )


@pytest.mark.parametrize(
    "phase,action,dialogue_mode",
    [("DAY_VOTE", "vote", ""), ("DAY_SPEECH", "talk", "challenge"), ("DAY_SPEECH", "talk", "reply")],
)
def test_commit_is_atomic_and_next_match_receives_the_tip(isolated, monkeypatch, phase, action, dialogue_mode):
    from fastapi.testclient import TestClient

    from backend.app import app
    from backend.application.matches.executor import MatchExecutor
    from backend.application.matches.repository import MatchJobRepository
    from backend.db.models import StrategyKnowledgeDoc
    from backend.eval.knowledge_abstractor import lesson_documents
    from backend.infrastructure.persistence import analysis_jobs
    from backend.llm.fake import FakeLLMClient

    tip = advice_for(phase, "Villager", action, dialogue_mode=dialogue_mode)
    source_ids = []
    for i in range(2):
        mid, token = _source("running")
        source_ids.append(mid)

        def finish(owner):
            return analysis_jobs.complete_track_c_post_game_job(
                mid,
                claim_token=owner,
                advice_docs=lesson_documents(
                    [_lesson(mid, 0.85, phase=phase, action=action, dialogue_mode=dialogue_mode)]
                ),
                metadata={"learning_status": "completed"},
            )

        assert finish("wrong-owner") is None
        if i:

            def interrupt(*args):
                raise RuntimeError("commit interrupted")

            with monkeypatch.context() as patch:
                patch.setattr(analysis_jobs.broker_events, "enqueue", interrupt)
                with pytest.raises(RuntimeError, match="commit interrupted"):
                    finish(token)
            with SessionLocal() as db:
                row = db.query(StrategyKnowledgeDoc).one()
                assert row.status == "candidate" and row.source_report_ids == source_ids[:1]
                assert db.query(TrackCPostGameJob).filter_by(game_id=mid).one().status == "running"

        saved = finish(token)
        assert saved["lessons_stored"] == 1
        assert saved["promoted_count"] == i
        assert finish(token) is None

    monkeypatch.setenv("AGENT_CONTEXT_INPUT_TOKENS", "6000")
    calls = []
    original = FakeLLMClient.chat_sync

    def capture(self, messages, **kwargs):
        for msg in messages:
            text = msg.get("content", "")
            if not text.startswith("AIWEREWOLF_HARNESS_DECISION\n"):
                continue
            body = json.loads(text.partition("\n")[2])
            ctx = body["decision_context"]
            assert not any(mid in text for mid in source_ids)
            advice = ctx["external_knowledge"]
            if advice:
                assert ctx["identity"]["role"] == "Villager"
                assert ctx["situation"]["phase"] == phase
                assert [x["content"] for x in advice] == [[tip]]
                calls.append(tip)
        return original(self, messages, **kwargs)

    monkeypatch.setattr(FakeLLMClient, "chat_sync", capture)
    repo = MatchJobRepository()
    with TestClient(app) as client:
        room = client.post("/api/rooms?seed=23&player_count=9&agent_type=llm").raise_for_status().json()["id"]
        game = client.post(f"/api/rooms/{room}/start").raise_for_status().json()["match_id"]
    job = repo.claim_game(game, "worker")
    assert job.payload["recall_by_role"] == {"Villager": {phase: [tip]}}
    result = MatchExecutor(repo, worker_id="worker").execute(job)
    assert result.winner and calls
    delivered = sum(
        (d.metadata.get("context_budget") or {}).get("cross_episode_tips_in_prompt", 0) for d in result.decision_records
    )
    assert delivered == len(calls)
    with SessionLocal() as db:
        assert db.query(StrategyKnowledgeDoc).one().usage_count == 0


def test_analysis_service_retries_completion_without_leaking_advice(isolated, monkeypatch):
    from backend.application.analysis import service
    from backend.db.models import StrategyKnowledgeDoc
    from backend.eval.knowledge_abstractor import lesson_documents
    from backend.infrastructure.persistence import analysis_jobs

    mid, _ = _source("pending")
    monkeypatch.setattr(
        service,
        "save_post_game_artifacts",
        lambda state: {"status": "approved", "validation_result": {"publish_allowed": True}},
    )
    monkeypatch.setattr(service, "run_agent_reflections", lambda state: 0)

    def scores(state, game_id, *, return_details, allow_learning):
        assert allow_learning and return_details and state.id == game_id == mid
        return {"advice_docs": lesson_documents([_lesson(mid, 0.88)]), "decisions_scored": 1}

    def offline(*args):
        raise RuntimeError("temporary outbox failure")

    monkeypatch.setattr(service, "run_post_game_scoring", scores)
    worker = service.PostGameAnalysisService()
    with monkeypatch.context() as patch:
        patch.setattr(analysis_jobs.broker_events, "enqueue", offline)
        with pytest.raises(RuntimeError, match="temporary outbox failure"):
            worker.execute(mid)
    with SessionLocal.begin() as db:
        row = db.query(TrackCPostGameJob).filter_by(game_id=mid).one()
        assert row.status == "pending" and row.retry_at and row.attempts == 1
        assert db.query(StrategyKnowledgeDoc).count() == 0
        row.retry_at = None
    result = worker.execute(mid)
    assert result["attempts"] == 2 and result["lessons_stored"] == 1
    assert worker.execute(mid) is None


def test_audit_only_entries_never_vote_in_promotion_or_recall(isolated):
    from backend.application.analysis.repository import AnalysisRepository
    from backend.application.matches.recall import snapshot_advice
    from backend.db.models import StrategyKnowledgeDoc
    from backend.eval.evolution import StrategyKnowledgeDoc as Document
    from backend.eval.knowledge_abstractor import store_lessons_to_db
    from backend.infrastructure.persistence.knowledge import _upsert_strategy_knowledge_rows

    a, _ = _source()
    b, _ = _source()

    def record(mid):
        return _lesson(mid, 0.92, phase="DAY_SPEECH", action="talk", dialogue_mode="reply")

    blocked = record(b)
    blocked.tags.append("audit-only")
    assert store_lessons_to_db([record(a)]) == 1
    assert store_lessons_to_db([blocked]) == 0
    with SessionLocal.begin() as db:
        assert not _upsert_strategy_knowledge_rows(db, [Document(**blocked.to_pg_dict())])
        row = db.query(StrategyKnowledgeDoc).one()
        assert row.source_report_ids == [a]
        row.source_report_ids = [a, b]
        row.tags = blocked.tags
    assert AnalysisRepository().promote_advice(a) == 0
    with SessionLocal.begin() as db:
        row = db.query(StrategyKnowledgeDoc).one()
        row.status = "active"
        db.flush()
        assert not snapshot_advice(db, "new", ["Villager"], 9)


def test_retired_last_words_do_not_promote_or_merge_into_new_advice(isolated):
    from backend.application.analysis.repository import AnalysisRepository
    from backend.application.matches.recall import snapshot_advice
    from backend.db.models import StrategyKnowledgeDoc
    from backend.eval.knowledge_abstractor import store_lessons_to_db

    old = "先说明一条可以核对的公开事实，再解释怀疑对象和改变判断的条件。"
    a, _ = _source()
    b, _ = _source()

    def record(mid):
        return _lesson(mid, 0.89, phase="DAY_LAST_WORDS", action="talk")

    lesson = record(a)
    lesson.recommended_action = old
    assert store_lessons_to_db([lesson]) == 1
    with SessionLocal.begin() as db:
        row = db.query(StrategyKnowledgeDoc).one()
        row.source_report_ids = [a, b]
    assert AnalysisRepository().promote_advice(a) == 0
    with SessionLocal.begin() as db:
        row = db.query(StrategyKnowledgeDoc).one()
        row.status = "active"
        db.flush()
        assert snapshot_advice(db, "next", ["Villager"], 9) == {}
    assert store_lessons_to_db([record(a), record(b)]) == 2
    assert store_lessons_to_db([record(b), record(a)]) == 0
    assert AnalysisRepository().promote_advice(b) == 1
    with SessionLocal() as db:
        assert db.query(StrategyKnowledgeDoc).count() == 2
        assert snapshot_advice(db, "next", ["Villager"], 9) == {
            "Villager": {"DAY_LAST_WORDS": [record(a).recommended_action]}
        }
