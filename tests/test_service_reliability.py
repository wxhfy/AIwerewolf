import asyncio
import json
from dataclasses import replace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.core.middleware import RedisRateLimitMiddleware
from backend.core.middleware import install_middleware


def test_pressure_isolated_and_redis_outage_bounded(monkeypatch):
    api = FastAPI()
    install_middleware(
        api,
        replace(
            settings,
            redis_url="redis://unused",
            rate_limit_requests=2,
            rate_limit_start_requests=1,
            rate_limit_write_requests=1,
            rate_limit_window_seconds=60,
        ),
    )
    calls = []

    def offline(self, key):
        calls.append(key)
        raise ConnectionError("private reason")

    monkeypatch.setattr(RedisRateLimitMiddleware, "_consume", offline)
    with TestClient(api) as client:
        assert client.post("/api/rooms/1/start").status_code == 404
        denied = client.post("/api/rooms/2/start")
        assert denied.status_code == 429
        assert 1 <= int(denied.headers["retry-after"]) <= 60
        assert denied.headers["x-request-id"]
        assert "private reason" not in denied.text
        assert client.post("/api/v1/tables/1/branches").status_code == 429
        assert client.post("/api/v1/tables/1/moves").status_code == 404
        assert client.post("/api/v1/tables/1/moves").status_code == 429
        for _ in range(3):
            assert client.get("/api/health").status_code == 404
        assert [client.get("/api/games").status_code for _ in range(3)] == [404, 404, 429]
    assert len(calls) == 1


def test_stream_capacity_released_even_on_cancel():
    async def work():
        from backend.core.middleware import StreamCapacity

        started = asyncio.Event()

        async def app(scope, receive, send):
            started.set()
            await asyncio.Event().wait()

        responses = []

        async def send(message):
            responses.append(message)

        limit = StreamCapacity(app, maximum=1)
        scope = {"type": "http", "method": "GET", "path": "/api/matches/id/stream"}
        task = asyncio.create_task(limit(scope, None, send))
        await started.wait()
        await limit(scope, None, send)
        assert responses[0]["status"] == 429
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert limit.active == 0

    asyncio.run(work())


def test_metrics_and_json_logs_are_low_cardinality_and_do_not_copy_requests(monkeypatch, tmp_path):
    from backend.core.telemetry import metrics_response
    from backend.db.database import init_db

    init_db()
    monkeypatch.setenv("SERVICE_EVENT_LOG", str(tmp_path / "events.jsonl"))
    api = FastAPI()
    install_middleware(api, settings)
    api.get("/api/games/{game_id}")(lambda game_id: {"ok": True})
    with TestClient(api) as client:
        client.get("/api/games/private-session-id?test=private-key", headers={"authorization": "Bearer private-token"})
    metrics = metrics_response().body.decode()
    rows = (tmp_path / "events.jsonl").read_text()
    assert 'route="/api/games/{game_id}"' in metrics
    assert "werewolf_queue_jobs" in metrics
    assert "private-" not in metrics + rows
    assert json.loads(rows.splitlines()[-1])["event"] == "http.completed"


def test_outbox_waits_for_ack_and_retries_with_the_same_public_envelope(monkeypatch):
    from datetime import datetime
    from datetime import timezone
    from uuid import uuid4

    from backend.db.database import SessionLocal
    from backend.db.database import init_db
    from backend.db.models import OutboxEvent
    from backend.infrastructure.messaging.events import MATCH_COMPLETED
    from backend.infrastructure.messaging.events import enqueue
    from backend.workers.kafka_relay import relay_one

    init_db()
    game_id = str(uuid4())
    with SessionLocal.begin() as db:
        monkeypatch.delenv("KAFKA_EVENTS_ENABLED", raising=False)
        assert enqueue(db, MATCH_COMPLETED, game_id) is None
        monkeypatch.setenv("KAFKA_EVENTS_ENABLED", "true")
        event_id = enqueue(db, MATCH_COMPLETED, game_id)
        assert enqueue(db, MATCH_COMPLETED, game_id) == event_id
    sent = []

    def send(key, value):
        sent.append((key, value))
        if len(sent) == 1:
            raise TimeoutError("do not persist raw error")

    assert relay_one(send)
    with SessionLocal.begin() as db:
        event = db.get(OutboxEvent, event_id)
        assert event.status == "pending" and not event.published_at
        assert event.last_error == "TimeoutError"
        assert event.attempts == 1
        assert event.available_at.replace(tzinfo=timezone.utc) > datetime.now(timezone.utc)
        event.available_at = datetime.now(timezone.utc)
    assert relay_one(send)
    assert sent[0] == sent[1]
    assert sent[0][0] == game_id
    assert set(sent[0][1]) == {"event_id", "event_type", "match_id", "created_at"}
    assert not relay_one(send)
    with SessionLocal() as db:
        event = db.get(OutboxEvent, event_id)
        assert event.status == "published" and event.published_at
        assert event.attempts == 2 and not event.last_error


def test_redis_disconnect_after_subscribe_drains_durable_stream(monkeypatch):
    from backend.interfaces.http import match_stream

    class BrokenSubscription:
        closed = False

        async def wait(self, timeout):
            raise ConnectionError

        async def close(self):
            self.closed = True

    subscription = BrokenSubscription()

    async def subscribe(match_id):
        return subscription

    monkeypatch.setattr(match_stream.match_notifications, "subscribe", subscribe)
    pages = iter([[], [{"seq": 2}, {"seq": 3}], []])
    monkeypatch.setattr(
        match_stream.repository,
        "stream_page",
        lambda *a, **kw: ("finished" if subscription.closed else "running", next(pages)),
    )
    monkeypatch.setattr(
        match_stream.repository, "match_status", lambda *a: "finished" if subscription.closed else "running"
    )
    api = FastAPI()
    api.include_router(match_stream.router)
    result = TestClient(api).get("/api/matches/m/stream", headers={"Last-Event-ID": "2"})
    assert result.text.count("event: snapshot") == 1
    assert "id: 3" in result.text and "event: complete" in result.text and subscription.closed


def test_harness_milliseconds_are_64_bit_on_postgres():
    from sqlalchemy.dialects.postgresql import dialect

    from backend.db.models import AgentHarnessEvent

    assert AgentHarnessEvent.timestamp_ms.type.compile(dialect=dialect()) == "BIGINT"


def test_prepare_rolls_back_room_game_and_snapshot_if_spec_fails(monkeypatch):
    from backend.app import app
    from backend.application.matches.spec import MatchExecutionSpec
    from backend.db.database import SessionLocal
    from backend.db.models import Game
    from backend.db.models import GameRoom
    from backend.db.models import GameSnapshot

    with TestClient(app, raise_server_exceptions=False) as client:
        room = client.post("/api/rooms?seed=25&player_count=7").json()["id"]
        with SessionLocal() as db:
            counts = db.query(Game).count(), db.query(GameSnapshot).count()

        def fail(*args, **kwargs):
            raise ValueError("failed before preparing")

        monkeypatch.setattr(MatchExecutionSpec, "from_game", fail)
        assert client.post(f"/api/rooms/{room}/prepare").status_code == 500
        with SessionLocal() as db:
            assert db.get(GameRoom, room).current_game_id is None
            assert counts == (db.query(Game).count(), db.query(GameSnapshot).count())


def test_analysis_retry_timer_fencing_and_exhaustion(monkeypatch):
    from datetime import datetime
    from datetime import timedelta
    from datetime import timezone

    from backend.db.database import SessionLocal
    from backend.db.database import init_db
    from backend.db.models import Game
    from backend.infrastructure.persistence import analysis_jobs as persist

    init_db()
    mid = "analysis-timed-retry"
    with SessionLocal.begin() as db:
        db.add(Game(id=mid, status="finished"))
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(persist, "_now", lambda: now)
    old = persist.claim_track_c_post_game_job(mid)
    failed = persist.fail_track_c_post_game_job(mid, "transient error with payload", claim_token=old["claim_token"])
    assert failed["retry_at"] and "payload" not in failed["last_error"]
    assert not persist.claim_track_c_post_game_job(mid)
    assert not any(j["game_id"] == mid for j in persist.list_recoverable_track_c_post_game_jobs(limit=10000))
    now += timedelta(minutes=1)
    second = persist.claim_track_c_post_game_job(mid)
    assert second["attempts"] == 2
    now += timedelta(hours=1)
    last = persist.claim_track_c_post_game_job(mid)
    assert last["attempts"] == 3
    assert not persist.complete_track_c_post_game_job(mid, claim_token=second["claim_token"])
    assert not persist.fail_track_c_post_game_job(mid, "RuntimeError", claim_token=second["claim_token"])
    now += timedelta(hours=1)
    persist.list_recoverable_track_c_post_game_jobs()
    assert persist.ensure_track_c_post_game_job(mid)["status"] == "failed"
    assert not persist.claim_track_c_post_game_job(mid)


def test_retry_does_not_revive_terminal_match():
    from backend.application.matches.repository import MatchJobRepository
    from backend.db.database import SessionLocal
    from backend.db.database import init_db
    from backend.db.models import Game
    from backend.db.models import GameRoom
    from backend.db.models import MatchJob

    init_db()
    mid = "no-budget-match"
    with SessionLocal.begin() as db:
        db.add(Game(id=mid, status="failed"))
        db.add(GameRoom(id=mid, name="retry", current_game_id=mid))
        db.add(MatchJob(game_id=mid, room_id=mid, status="failed", attempts=3, max_attempts=3, payload={}))
    repo = MatchJobRepository()
    assert repo.enqueue(game_id=mid, room_id=mid)["status"] == "failed"
    assert not repo.claim_game(mid, "other")


def test_control_command_result_and_effect_share_one_commit(monkeypatch):
    from sqlalchemy import event

    from backend.app import app
    from backend.db.database import SessionLocal
    from backend.db.models import MatchCommand
    from backend.db.models import MatchJob
    from backend.db.models import OutboxEvent

    with TestClient(app, raise_server_exceptions=False) as client:
        room = client.post("/api/rooms?seed=88&player_count=7").json()["id"]
        mid = client.post(f"/api/rooms/{room}/prepare").json()["id"]
        url = f"/api/v1/matches/{mid}/commands"
        data = {"type": "pause", "command_id": f"pause-{mid}", "payload": {"reason": "first"}}

        def fail(mapper, connection, row):
            if row.aggregate_id == mid:
                raise RuntimeError("stop before event")

        event.listen(OutboxEvent, "before_insert", fail)
        try:
            assert client.post(url, json=data).status_code == 500
        finally:
            event.remove(OutboxEvent, "before_insert", fail)
        with SessionLocal() as db:
            assert db.query(MatchJob).filter_by(game_id=mid).one().control_state == "running"
            assert db.get(MatchCommand, data["command_id"]) is None
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(6) as pool:
            responses = list(pool.map(lambda _: client.post(url, json=data), range(6)))
        assert all(x.status_code == 200 and x.json()["status"] == "completed" for x in responses)
        assert client.post(url, json={**data, "payload": {}}).status_code == 409
        with SessionLocal() as db:
            assert db.query(OutboxEvent).filter_by(aggregate_id=mid).count() == 1


def test_public_progress_excludes_recovery_state():
    from backend.app import app
    from backend.db.persist import save_match_checkpoint

    with TestClient(app) as client:
        room = client.post("/api/rooms?seed=85&player_count=7").json()["id"]
        mid = client.post(f"/api/rooms/{room}/prepare").json()["id"]
        save_match_checkpoint(
            mid, job_id=None, seq=1, day=1, phase="DAY_SPEECH", truth={"internal": "private"}, public={}
        )
        checkpoint = client.get(f"/api/v1/matches/{mid}").json()["checkpoint"]
        assert "truth_state" not in checkpoint and "cursor" not in checkpoint
        assert checkpoint["seq"] == 1
