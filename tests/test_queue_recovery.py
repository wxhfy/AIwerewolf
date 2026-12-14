"""Isolation at worker handoff, internal post-game dispatch and broker delivery."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from threading import Barrier
from time import sleep

import pytest
from sqlalchemy import create_engine
from sqlalchemy import event
from sqlalchemy.orm import sessionmaker

from backend.application.matches import repository
from backend.db.models import Base
from backend.db.models import Game
from backend.db.models import GameRoom
from backend.db.models import MatchCheckpoint
from backend.db.models import MatchJob
from backend.db.models import OutboxEvent
from backend.db.models import TrackCPostGameJob
from backend.infrastructure.messaging import events
from backend.infrastructure.persistence import completion
from backend.workers import kafka_relay


@pytest.fixture
def sessions(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/queues.db")

    @event.listens_for(engine, "connect")
    def configure(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False)
    for module in (repository, completion, kafka_relay):
        monkeypatch.setattr(module, "SessionLocal", factory)
    monkeypatch.setattr(completion, "init_db", lambda: None)
    monkeypatch.setenv("KAFKA_EVENTS_ENABLED", "true")
    yield factory
    engine.dispose()


@pytest.mark.parametrize("missing_lease", [True, False])
def test_inactive_owner_cannot_abort_a_recoverable_game_before_the_next_sweep(sessions, missing_lease):
    now = datetime.now(timezone.utc)
    with sessions.begin() as db:
        db.add(Game(id="game", status="running"))
        db.add(GameRoom(id="room", current_game_id="game", name="room", status="running"))
        db.flush()
        db.add(
            MatchJob(
                id="job",
                game_id="game",
                room_id="room",
                worker_id="first",
                attempts=1,
                max_attempts=3,
                lease_expires_at=None if missing_lease else now - timedelta(seconds=1),
                status="running",
            )
        )
        db.flush()
        db.add(MatchCheckpoint(game_id="game", job_id="job", seq=3))

    jobs = repository.MatchJobRepository()
    jobs.fail("job", "first", "ValueError", retryable=False, attempt=1)
    with sessions() as db:
        assert db.get(MatchJob, "job").status == "running"
        assert db.get(Game, "game").status == "running"
        assert db.get(GameRoom, "room").status == "running"
    assert jobs.fail_expired_leases() == 1
    assert jobs.claim_next("replacement").attempts == 2


def test_invalid_analysis_requests_do_not_abort_other_games_and_remain_inspectable(sessions):
    with sessions.begin() as db:
        db.add(Game(id="unfinished", status="running"))
        db.add(Game(id="completed", status="finished"))
        for mid in ("missing", "unfinished", "completed"):
            db.add(OutboxEvent(id=mid, aggregate_type="match", aggregate_id=mid, event_type="match.analysis.requested"))

    assert completion.dispatch_match_analysis_outbox() == 1
    assert completion.dispatch_match_analysis_outbox() == 0
    with sessions() as db:
        assert db.query(TrackCPostGameJob).one().game_id == "completed"
        assert db.get(OutboxEvent, "completed").status == "published"
        for mid in ("missing", "unfinished"):
            row = db.get(OutboxEvent, mid)
            assert row.status == "failed" and row.attempts == 1 and not row.published_at and row.last_error

    # A recovered source should be reconciled once, without a second outbox entry.
    with sessions.begin() as db:
        db.add(Game(id="missing", status="finished"))
    assert completion.reconcile_finished_match_analysis() == 1
    assert completion.dispatch_match_analysis_outbox() == 1
    with sessions() as db:
        assert db.query(OutboxEvent).count() == 3
        assert db.get(OutboxEvent, "missing").status == "published"
        assert db.get(OutboxEvent, "missing").last_error == ""


def test_competing_sqlite_relays_publish_each_fact_once_in_order(sessions):
    with sessions.begin() as db:
        for kind in events.EVENT_TYPES:
            events.enqueue(db, kind, "game")
    deliveries = []
    gate = Barrier(6, timeout=10)

    def send(mid, envelope):
        deliveries.append((mid, envelope["event_type"]))
        sleep(0.05)

    def compete(_):
        gate.wait()
        return kafka_relay.relay_one(send)

    with ThreadPoolExecutor(6) as pool:
        delivered = list(pool.map(compete, range(6)))
    assert deliveries == [("game", kind) for kind in events.EVENT_TYPES]
    assert sum(delivered) == 2
    with sessions() as db:
        assert db.query(OutboxEvent).filter_by(status="published", attempts=1).count() == 2


@pytest.mark.parametrize(
    "bad_payload", [{"players": [{"name": "role missing"}]}, ["legacy"], {"players": 1}, {"players": []}]
)
def test_unreadable_roster_fails_its_own_job_without_starving_the_queue(sessions, monkeypatch, bad_payload):
    from backend.workers import match_worker

    if isinstance(bad_payload, dict):
        bad_payload = {"match_id": "malformed", "room_id": "malformed", **bad_payload}
    with sessions.begin() as db:
        for mid in ("malformed", "valid"):
            db.add(Game(id=mid, status="queued"))
            db.add(GameRoom(id=mid, current_game_id=mid, name=mid, status="queued"))
        db.flush()
        db.add(
            MatchJob(
                id="first",
                game_id="malformed",
                room_id="malformed",
                payload=bad_payload,
                max_attempts=3,
                created_at=datetime.now(timezone.utc) - timedelta(hours=1),
            )
        )
        db.add(
            MatchJob(
                id="second",
                game_id="valid",
                room_id="valid",
                payload={"match_id": "valid", "room_id": "valid", "players": [{"role": "Villager"}]},
            )
        )
        db.flush()
        db.add(MatchCheckpoint(game_id="malformed", job_id="first", seq=0))

    worker = match_worker.MatchWorker()
    execute = worker.executor.execute
    received = []

    def watch(job):
        if job.game_id == "malformed":
            return execute(job)
        assert job.payload["recall_by_role"] == {}
        received.append(job.game_id)

    def two_polls(stop, poll, seconds, role):
        poll()
        poll()

    monkeypatch.setenv("TRACK_C_RECALL_ENABLED", "true")
    monkeypatch.delenv("TIER_EXPERIMENT_ID", raising=False)
    monkeypatch.setattr(match_worker, "init_db", lambda: None)
    monkeypatch.setattr(match_worker, "run_loop", two_polls)
    monkeypatch.setattr(worker.executor, "execute", watch)
    worker.run_forever()

    assert received == ["valid"]
    with sessions() as db:
        first = db.get(MatchJob, "first")
        assert first.status == "failed" and first.attempts == 1 and first.last_error == "ValueError"
        assert first.payload == bad_payload
        assert db.get(Game, "malformed").status == db.get(GameRoom, "malformed").status == "failed"


def test_reconciliation_does_not_reopen_an_unrelated_terminal_dispatch_failure(sessions):
    with sessions.begin() as db:
        db.add(Game(id="closed", status="finished"))
        db.flush()
        db.add(TrackCPostGameJob(game_id="closed", status="completed"))
        db.add(
            OutboxEvent(
                id="archived",
                aggregate_id="closed",
                aggregate_type="match",
                event_type="match.analysis.requested",
                status="failed",
                last_error="OtherFailure",
            )
        )
    assert completion.reconcile_finished_match_analysis() == 0
    with sessions() as db:
        row = db.get(OutboxEvent, "archived")
        assert row.status == "failed" and row.last_error == "OtherFailure"
