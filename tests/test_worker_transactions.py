"""Model results, projections and lifecycle messages must survive or roll back as units."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from datetime import timedelta
from datetime import timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from backend.agent_harness import AgentHarness
from backend.app import app
from backend.application.matches import executor
from backend.application.matches.repository import MatchJobRepository
from backend.db.database import SessionLocal
from backend.db.models import ActorMemory
from backend.db.models import AgentDecision
from backend.db.models import AgentHarnessEvent
from backend.db.models import GameEvent
from backend.db.models import GameSnapshot
from backend.db.models import MatchCheckpoint
from backend.db.models import MatchJob
from backend.db.models import OutboxEvent
from backend.db.models import TrackCPostGameJob


def _start():
    with TestClient(app) as client:
        room = client.post("/api/rooms?seed=9&player_count=7&agent_type=llm").raise_for_status().json()["id"]
        return client.post(f"/api/rooms/{room}/start").raise_for_status().json()["match_id"]


def _expire(job):
    with SessionLocal.begin() as db:
        db.get(MatchJob, job.id).lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)


def test_job_can_recover_after_claim_before_first_event():
    mid = _start()
    repo = MatchJobRepository()
    dropped = repo.claim_game(mid, "first")
    _expire(dropped)
    repo.fail_expired_leases()
    assert repo.get_by_game_id(mid)["status"] == "queued"
    next_job = repo.claim_game(mid, "second")
    assert next_job.payload == dropped.payload
    assert executor.MatchExecutor(repo, worker_id="second").execute(next_job).winner


def test_only_one_worker_can_claim_same_sqlite_room():
    mid = _start()
    repo = MatchJobRepository()
    with ThreadPoolExecutor(8) as pool:
        jobs = list(pool.map(lambda i: repo.claim_game(mid, str(i)), range(8)))
    assert len([job for job in jobs if job]) == 1


def test_model_return_after_worker_takeover_cannot_write(monkeypatch):
    mid = _start()
    repo = MatchJobRepository()
    first = repo.claim_game(mid, "first")
    run = AgentHarness.run

    def late(self, request):
        result = run(self, request)
        _expire(first)
        assert repo.fail_expired_leases() == 1
        assert repo.claim_game(mid, "replacement")
        return result

    monkeypatch.setattr(AgentHarness, "run", late)
    with pytest.raises(RuntimeError):
        executor.MatchExecutor(repo, worker_id="first").execute(first)
    with SessionLocal() as db:
        for model in (AgentDecision, AgentHarnessEvent, ActorMemory):
            assert not db.query(model).filter_by(game_id=mid).first(), model.__name__
        cp = db.query(MatchCheckpoint).filter_by(game_id=mid).one()
        assert db.query(GameEvent).filter_by(game_id=mid).count() == cp.seq


def test_decision_and_harness_memory_rollback_together():
    mid = _start()
    repo = MatchJobRepository()
    job = repo.claim_game(mid, "writer")

    def fail_memory(mapper, connection, row):
        if row.game_id == mid:
            raise RuntimeError("interrupt memory")

    event.listen(ActorMemory, "before_insert", fail_memory)
    try:
        with pytest.raises(RuntimeError, match="interrupt memory"):
            executor.MatchExecutor(repo, worker_id="writer").execute(job)
    finally:
        event.remove(ActorMemory, "before_insert", fail_memory)
    with SessionLocal() as db:
        for model in (AgentDecision, AgentHarnessEvent, ActorMemory):
            assert not db.query(model).filter_by(game_id=mid).first(), model.__name__


def test_snapshot_failure_does_not_expose_unconfirmed_event():
    mid = _start()
    repo = MatchJobRepository()
    job = repo.claim_game(mid, "writer")

    def fail_snapshot(mapper, connection, row):
        if row.game_id == mid and row.seq == 4:
            raise RuntimeError("interrupt snapshot")

    event.listen(GameSnapshot, "before_insert", fail_snapshot)
    try:
        with pytest.raises(RuntimeError, match="interrupt snapshot"):
            executor.MatchExecutor(repo, worker_id="writer").execute(job)
    finally:
        event.remove(GameSnapshot, "before_insert", fail_snapshot)
    with SessionLocal() as db:
        cp = db.query(MatchCheckpoint).filter_by(game_id=mid).one()
        assert db.query(GameEvent).filter_by(game_id=mid).count() == cp.seq == 3


def test_winner_is_invisible_until_completion_and_analysis_commit():
    mid = _start()
    repo = MatchJobRepository()
    job = repo.claim_game(mid, "first")

    def fail_completion(mapper, connection, row):
        if row.aggregate_id == mid:
            raise RuntimeError("interrupt completion")

    event.listen(OutboxEvent, "before_insert", fail_completion)
    try:
        with pytest.raises(RuntimeError, match="interrupt completion"):
            executor.MatchExecutor(repo, worker_id="first").execute(job)
    finally:
        event.remove(OutboxEvent, "before_insert", fail_completion)

    with SessionLocal() as db:
        assert not db.query(TrackCPostGameJob).filter_by(game_id=mid).first()
        assert not db.query(OutboxEvent).filter_by(aggregate_id=mid).first()
        assert not db.query(GameEvent).filter_by(game_id=mid, event_type="GAME_END").first()
        assert not any(s.truth_state.get("winner") for s in db.query(GameSnapshot).filter_by(game_id=mid))
        confirmed = {r.id: r.created_at for r in db.query(AgentDecision).filter_by(game_id=mid)}
        projected = {(e.seq, e.id, e.actor_id, e.target_id) for e in db.query(GameEvent).filter_by(game_id=mid)}
    _expire(job)
    repo.fail_expired_leases()
    second = repo.claim_game(mid, "second")
    result = executor.MatchExecutor(repo, worker_id="second").execute(second)
    assert set(confirmed) == {d.id for d in result.decision_records}
    with SessionLocal() as db:
        final = db.query(MatchCheckpoint).filter_by(game_id=mid).one()
        assert final.status == "finished"
        assert confirmed == {r.id: r.created_at for r in db.query(AgentDecision).filter_by(game_id=mid)}
        assert projected <= {(e.seq, e.id, e.actor_id, e.target_id) for e in db.query(GameEvent).filter_by(game_id=mid)}
        assert db.get(MatchJob, job.id).checkpoint_seq == final.seq == len(result.events)
        snapshots = db.query(GameSnapshot).filter_by(game_id=mid).order_by(GameSnapshot.seq).all()
        assert [s.seq for s in snapshots] == list(range(final.seq + 1))
        assert snapshots[-1].truth_state["winner"] == result.winner.value
        assert db.query(GameEvent).filter_by(game_id=mid, event_type="GAME_END").count() == 1
        assert db.query(TrackCPostGameJob).filter_by(game_id=mid).count() == 1


def test_only_one_analysis_owner_can_claim_same_sqlite_job():
    from backend.db.database import init_db
    from backend.db.models import Game
    from backend.infrastructure.persistence.analysis_jobs import claim_track_c_post_game_job

    init_db()
    mid = "concurrent-review"
    with SessionLocal.begin() as db:
        db.add(Game(id=mid, status="finished"))
        db.add(TrackCPostGameJob(game_id=mid, status="pending"))
    with ThreadPoolExecutor(8) as pool:
        claims = list(pool.map(lambda _: claim_track_c_post_game_job(mid), range(8)))
    assert len([c for c in claims if c]) == 1


def test_reused_worker_id_cannot_resume_or_abort_previous_attempt():
    mid = _start()
    repo = MatchJobRepository()
    first = repo.claim_game(mid, "worker")
    _expire(first)
    repo.fail_expired_leases()
    second = repo.claim_game(mid, "worker")
    assert second.attempts == first.attempts + 1
    with pytest.raises(RuntimeError, match="no longer owns"):
        executor.MatchExecutor(repo, worker_id="worker").execute(first)
    repo.fail(first.id, "worker", "RuntimeError", attempt=first.attempts)
    assert repo.get_by_game_id(mid)["status"] == "running"
    with pytest.raises(RuntimeError, match="no longer owns"):
        repo.heartbeat(first.id, "worker", attempt=first.attempts)


def test_slow_but_live_model_turn_does_not_lose_short_lease(monkeypatch):
    from time import sleep

    mid = _start()
    repo = MatchJobRepository()
    job = repo.claim_game(mid, "waiting", lease_seconds=1)
    run = AgentHarness.run
    waited = []

    def slow_once(self, request):
        if not waited:
            waited.append(True)
            sleep(1.1)
            repo.fail_expired_leases()
            assert repo.get_by_game_id(mid)["status"] == "running"
        return run(self, request)

    monkeypatch.setattr(AgentHarness, "run", slow_once)
    result = executor.MatchExecutor(repo, worker_id="waiting", lease_seconds=1).execute(job)
    assert waited and result.winner
