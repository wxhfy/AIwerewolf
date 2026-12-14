"""Rehearse loss of a worker between commits against a disposable local PostgreSQL database.

Run as a module with RELIABILITY_DATABASE_URL pointing to a local administrative database.
No model, Redis or Kafka connection is made. The relay ACK is simulated independently.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from contextlib import contextmanager

import httpx
import psycopg2
from psycopg2 import sql
from sqlalchemy.engine import make_url


@contextmanager
def isolated_database():
    url = make_url(os.environ["RELIABILITY_DATABASE_URL"])
    host = url.query.get("host", url.host)
    if (
        url.get_backend_name() != "postgresql"
        or not host
        or not (host in {"127.0.0.1", "localhost", "::1"} or host.startswith("/"))
    ):
        raise SystemExit("Use a local PostgreSQL URL with permission to create a test database")
    name = "werewolf_smoke_" + uuid.uuid4().hex
    connection = psycopg2.connect(
        url.set(drivername="postgresql").render_as_string(hide_password=False), connect_timeout=5
    )
    connection.autocommit = True
    try:
        with connection.cursor() as cur:
            cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            try:
                yield url.set(database=name).render_as_string(hide_password=False)
            finally:
                cur.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
    finally:
        connection.close()


@contextmanager
def api():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "backend.app:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--no-access-log",
            "--log-level",
            "warning",
        ]
    )
    try:
        url = f"http://127.0.0.1:{port}"
        with httpx.Client(base_url=url, timeout=25, trust_env=False) as client:
            for _ in range(150):
                if process.poll() is not None:
                    raise RuntimeError("Local API exited")
                try:
                    if client.get("/api/v1/health/ready").is_success:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(0.1)
            else:
                raise TimeoutError("Local API startup")
            yield url
    finally:
        process.terminate()
        try:
            process.wait(10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def crash(mid):
    from backend.application.matches import executor
    from backend.application.matches.repository import MatchJobRepository

    repo = MatchJobRepository()
    job = repo.claim_game(mid, "interrupted", lease_seconds=5)
    persist = executor.persist_snapshot

    def interrupt(state, **kwargs):
        persist(state, **kwargs)
        if len(state.decision_records) >= 12:
            os._exit(72)

    executor.persist_snapshot = interrupt
    executor.MatchExecutor(repo, worker_id="interrupted", lease_seconds=5).execute(job)
    raise AssertionError("Crash point was not reached")


def stream(client, url, mid, cursor, limit=None):
    ids = []
    with client.stream("GET", f"{url}/api/matches/{mid}/stream", headers={"Last-Event-ID": str(cursor)}) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if line.startswith("id: "):
                ids.append(int(line[4:]))
                if limit == len(ids):
                    break
            if line == "event: complete":
                break
    return ids


def exercise():
    from backend.application.matches.executor import MatchExecutor
    from backend.application.matches.repository import MatchJobRepository
    from backend.db.database import SessionLocal
    from backend.db.database import engine
    from backend.db.database import init_db
    from backend.db.models import GameEvent
    from backend.db.models import GameSnapshot
    from backend.db.models import MatchCommand
    from backend.db.models import OutboxEvent
    from backend.infrastructure.messaging.events import ANALYSIS_COMPLETED
    from backend.infrastructure.messaging.events import MATCH_COMPLETED
    from backend.infrastructure.persistence.match_state import get_match_checkpoint
    from backend.workers.analysis_worker import AnalysisWorker
    from backend.workers.kafka_relay import relay_one

    init_db()
    with ExitStack() as stack:
        stack.callback(engine.dispose)
        urls = [stack.enter_context(api()), stack.enter_context(api())]
        # One browser can reach either API on the same host through the load balancer.
        browser = stack.enter_context(httpx.Client(timeout=25, trust_env=False))
        pool = stack.enter_context(ThreadPoolExecutor(8))

        def race(path, body=None):
            return list(
                pool.map(lambda i: browser.post(urls[i % 2] + path, json=body).raise_for_status().json(), range(8))
            )

        room = (
            browser.post(urls[0] + "/api/rooms?name=exercise&seed=23&player_count=9&agent_type=llm")
            .raise_for_status()
            .json()["id"]
        )
        ids = {row["id"] for row in race(f"/api/rooms/{room}/prepare")}
        assert len(ids) == 1
        mid = ids.pop()
        assert all(row["match_id"] == mid for row in race(f"/api/rooms/{room}/start"))
        for kind in ("pause", "resume"):
            responses = race(f"/api/v1/matches/{mid}/commands", {"command_id": kind + mid, "type": kind})
            assert all(row == responses[0] and row["status"] == "completed" for row in responses)
        with SessionLocal() as db:
            assert db.query(MatchCommand).filter_by(match_id=mid).count() == 2
            assert db.query(OutboxEvent).filter_by(aggregate_id=mid, status="recorded").count() == 2
        child = subprocess.run([sys.executable, "-m", "scripts.reliability_smoke", "--interrupt", mid], timeout=60)
        assert child.returncode == 72
        cp = get_match_checkpoint(mid)
        prefix = cp["cursor"]["decision_ids"]
        with SessionLocal() as db:
            assert db.query(GameEvent).filter_by(game_id=mid).count() == cp["seq"]
            assert not db.query(GameEvent).filter_by(game_id=mid, event_type="GAME_END").first()
        first = stream(browser, urls[0], mid, 0, 5)
        remaining = pool.submit(stream, browser, urls[1], mid, first[-1])
        repo = MatchJobRepository()
        for _ in range(80):
            claimed = sum(pool.map(lambda _: repo.fail_expired_leases(), range(2)))
            if claimed:
                break
            time.sleep(0.1)
        assert claimed == 1
        jobs = list(pool.map(lambda i: repo.claim_game(mid, str(i)), range(2)))
        assert sum(bool(job) for job in jobs) == 1
        owner = next(i for i, job in enumerate(jobs) if job)
        state = MatchExecutor(repo, worker_id=str(owner)).execute(jobs[owner])
        assert prefix == [d.id for d in state.decision_records[: len(prefix)]]
        seq = first + remaining.result(30)
        assert seq == list(range(1, len(state.events) + 1))
        final = get_match_checkpoint(mid)
        assert final["status"] == "finished" and final["seq"] == seq[-1]
        assert final["cursor"]["decision_ids"] == [record.id for record in state.decision_records]
        # A partial restore can leave an internal event whose source match is absent.
        # It must not stop another game's scoring or cause a false broker notification.
        orphan_id = str(uuid.uuid4())
        with SessionLocal.begin() as db:
            db.add(
                OutboxEvent(
                    id=orphan_id,
                    aggregate_type="match",
                    aggregate_id=str(uuid.uuid4()),
                    event_type="match.analysis.requested",
                )
            )
        assert sum(pool.map(lambda _: AnalysisWorker().run_once(), range(2))) == 1
        with SessionLocal() as db:
            orphan = db.get(OutboxEvent, orphan_id)
            assert orphan.status == "failed" and orphan.attempts == 1 and not orphan.published_at
        summary = browser.get(f"{urls[0]}/api/v1/matches/{mid}/analysis").raise_for_status().json()
        assert summary["decision_count"] == summary["evaluated_decision_count"] > 0 and summary["trace_gaps"] == 0
        with SessionLocal() as db:
            assert seq == [
                s
                for (s,) in db.query(GameSnapshot.seq)
                .filter(GameSnapshot.game_id == mid, GameSnapshot.seq > 0)
                .order_by(GameSnapshot.seq)
            ]
        attempts = []

        def ack(key, event):
            assert key == mid
            attempts.append(event)
            if len(attempts) == 1:
                raise TimeoutError

        assert relay_one(ack)
        assert not relay_one(ack)
        time.sleep(2.1)
        # Concurrent relay instances compete after recovery. No analysis fact can overtake the match ACK.
        sent = sum(pool.map(lambda _: relay_one(ack), range(6)))
        # Contenders may all skip the first relay's row before its transaction commits.
        assert sent in (1, 2)
        if sent == 1:
            assert relay_one(ack)
        assert not relay_one(ack)
        assert attempts[0] == attempts[1]
        assert [e["event_type"] for e in attempts] == [MATCH_COMPLETED, MATCH_COMPLETED, ANALYSIS_COMPLETED]
        print(
            f"PASS 2 APIs, 1 owner, {len(prefix)} recovered decisions, {len(seq)} snapshots, {summary['decision_count']} scores, 2 ordered facts with 1 retry, 1 orphan isolated"
        )


def main():
    if sys.argv[1:]:
        if (
            len(sys.argv) != 3
            or sys.argv[1] != "--interrupt"
            or not make_url(os.environ["DATABASE_URL"]).database.startswith("werewolf_smoke_")
        ):
            raise SystemExit("Unexpected arguments")
        crash(sys.argv[2])
    else:
        with isolated_database() as database:
            os.environ.update(
                DATABASE_URL=database,
                APP_ENV="test",
                AUTH_MODE="disabled",
                AUTO_MIGRATE="true",
                AIWEREWOLF_SKIP_DOTENV="true",
                _TEST_ALLOW_FAKE_LLM="true",
                LLM_PROVIDER="fake",
                MODEL_POOL="fake:fake-llm",
                REDIS_URL="",
                KAFKA_EVENTS_ENABLED="true",
                KAFKA_BOOTSTRAP_SERVERS="",
                SERVICE_EVENT_LOG="",
                AIWEREWOLF_STRICT_MODE="true",
                ALLOW_FALLBACK="false",
                RATE_LIMIT_START_REQUESTS="100",
                RATE_LIMIT_WRITE_REQUESTS="100",
                RATE_LIMIT_REQUESTS="200",
                STRATEGY_EMBEDDING_PROVIDER="hashing",
                STRATEGY_RERANK_PROVIDER="off",
            )
            exercise()


if __name__ == "__main__":
    main()
