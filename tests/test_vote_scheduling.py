"""Provider capacity must be allocated before the harness starts its per-seat budget."""

from threading import Barrier
from threading import Event
from threading import Lock
from time import sleep

import pytest

from backend.agent_harness import AgentHarness
from backend.application.matches.executor import build_game
from backend.db.persist import save_game_start
from backend.engine.models import Phase


@pytest.mark.parametrize("kind", ["VOTE", "BADGE_ELECTION"])
def test_batch_limits_running_harnesses_and_seals_ballots_until_every_seat_finishes(monkeypatch, kind):
    monkeypatch.setenv("LLM_MAX_CONCURRENT_REQUESTS", "2")
    game = build_game(seed=23, player_count=7)
    save_game_start(game.state)
    game.state.day = 1
    voters = game.state.players
    game.state.phase = Phase.DAY_VOTE
    if kind == "BADGE_ELECTION":
        game.state.phase = Phase.DAY_BADGE_ELECTION
        game.state.badge.candidates = [player.id for player in voters[:2]]
        voters = voters[2:]
    running = peak = 0
    lock = Lock()
    first_two = Event()
    other_finished = Event()
    starts = []
    done = []
    original = AgentHarness.run

    def delayed(self, request):
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
            starts.append(request)
            if running == 2:
                first_two.set()
        assert first_two.wait(3)
        if request.actor.actor_id == voters[0].id:
            assert other_finished.wait(5)
        assert not game.state.votes and not game.state.decision_records
        result = original(self, request)
        with lock:
            running -= 1
            done.append(request.actor.actor_id)
            other_finished.set()
        return result

    monkeypatch.setattr(AgentHarness, "run", delayed)
    decisions = game._batch_ask_harness(voters, kind)
    assert peak == 2
    assert len(starts) == len(voters)
    assert len({r.decision_point.simultaneous_group_id for r in starts}) == 1
    assert [d.actor_id for d in decisions] == [player.id for player in voters]
    assert [r.player_id for r in game.state.decision_records] == [player.id for player in voters]
    assert done[0] != voters[0].id


def test_independent_endpoints_can_each_start_a_vote(monkeypatch):
    monkeypatch.setenv("LLM_MAX_CONCURRENT_REQUESTS", "1")
    game = build_game(seed=23, player_count=7)
    save_game_start(game.state)
    game.state.day = 1
    game.state.phase = Phase.DAY_VOTE
    voters = game.state.players[:2]
    game.decision_runtime.endpoints[voters[0].id] = "http://first.invalid"
    game.decision_runtime.endpoints[voters[1].id] = "http://second.invalid"
    starting = Barrier(2, timeout=5)
    original = AgentHarness.run

    def concurrent(self, request):
        starting.wait()
        return original(self, request)

    monkeypatch.setattr(AgentHarness, "run", concurrent)
    decisions = game._batch_ask_harness(voters, "VOTE")
    assert [d.actor_id for d in decisions] == [v.id for v in voters]


def test_sealed_batch_can_outlast_one_turn_and_lease(monkeypatch):
    from fastapi.testclient import TestClient

    from backend.app import app
    from backend.application.matches.executor import MatchExecutor
    from backend.application.matches.repository import MatchJobRepository

    monkeypatch.setenv("LLM_MAX_CONCURRENT_REQUESTS", "1")
    monkeypatch.setenv("AGENT_DECISION_DEADLINE_MS", "500")
    with TestClient(app) as client:
        room = client.post("/api/rooms?seed=23&player_count=9&agent_type=llm").raise_for_status().json()["id"]
        mid = client.post(f"/api/rooms/{room}/start").raise_for_status().json()["match_id"]
    repo = MatchJobRepository()
    job = repo.claim_game(mid, "serial", lease_seconds=1)
    original = AgentHarness.run
    votes = []

    def delay_votes(self, request):
        if request.decision_point.kind == "werewolf.vote" and len(votes) < 8:
            votes.append(request.request_id)
            sleep(0.19)
        return original(self, request)

    monkeypatch.setattr(AgentHarness, "run", delay_votes)
    result = MatchExecutor(repo, worker_id="serial", lease_seconds=1).execute(job)
    assert len(votes) >= 6
    assert result.winner and repo.get_by_game_id(mid)["attempts"] == 1


def test_provider_wait_is_outside_each_seats_http_budget(monkeypatch):
    import httpx

    from backend.llm.fake import FakeLLMClient

    monkeypatch.setenv("LLM_MAX_CONCURRENT_REQUESTS", "1")
    monkeypatch.setenv("AGENT_DECISION_DEADLINE_MS", "500")
    monkeypatch.setenv("LLM_MAX_RETRIES", "0")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "1")
    reads = []

    def respond(client, url, *, headers, json, timeout):
        assert url == "http://test.invalid/v1/chat/completions"
        reads.append(timeout.read)
        sleep(0.12)
        data = FakeLLMClient().chat_sync(json["messages"])
        return httpx.Response(200, json=data, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.Client, "post", respond)
    game = build_game(seed=23, player_count=7, llm_config={"provider": "mimo", "base_url": "http://test.invalid/v1/"})
    save_game_start(game.state)
    game.state.day = 1
    game.state.phase = Phase.DAY_VOTE
    decisions = game._batch_ask_harness(game.state.players, "VOTE")
    assert len(reads) == len(decisions) == 7
    assert all(0.3 <= budget <= 0.5 for budget in reads)
    assert all(d.target_id and not d.metadata.get("fallback_used") for d in decisions)


def test_provider_defaults_and_zero_override(monkeypatch):
    from backend.llm.deepseek import provider_concurrency_limit

    monkeypatch.delenv("LLM_MAX_CONCURRENT_REQUESTS", raising=False)
    assert provider_concurrency_limit("https://open.bigmodel.cn/v4") == 1
    assert provider_concurrency_limit("http://test.invalid/local") == 4
    monkeypatch.setenv("LLM_MAX_CONCURRENT_REQUESTS", "0")
    assert provider_concurrency_limit("https://open.bigmodel.cn/v4") == 0


def test_interrupted_vote_replays_only_committed_ballots_after_concurrency_change(monkeypatch):
    from fastapi.testclient import TestClient

    from backend.app import app
    from backend.application.matches.decisions import MatchDecisionWriter
    from backend.application.matches.executor import MatchExecutor
    from backend.application.matches.repository import MatchJobRepository
    from backend.db.database import SessionLocal
    from backend.db.models import MatchJob

    monkeypatch.setenv("LLM_MAX_CONCURRENT_REQUESTS", "2")
    with TestClient(app) as client:
        room = client.post("/api/rooms?seed=23&player_count=9&agent_type=llm").raise_for_status().json()["id"]
        mid = client.post(f"/api/rooms/{room}/start").raise_for_status().json()["match_id"]
    repo = MatchJobRepository()
    job = repo.claim_game(mid, "first")
    original = MatchDecisionWriter.save
    confirmed = {}

    def interrupt(self, rows):
        result = original(self, rows)
        for row in rows:
            if row["phase"] == "DAY_VOTE":
                confirmed[row["request_id"]] = row["id"]
                if len(confirmed) == 3:
                    raise RuntimeError("interrupted vote")
        return result

    with monkeypatch.context() as patch:
        patch.setattr(MatchDecisionWriter, "save", interrupt)
        with pytest.raises(RuntimeError, match="interrupted vote"):
            MatchExecutor(repo, worker_id="first").execute(job)
    repo.fail(job.id, "first", "RuntimeError", attempt=job.attempts)
    with SessionLocal.begin() as db:
        db.get(MatchJob, job.id).retry_at = None

    run = AgentHarness.run
    fresh = []

    def resumed(self, request):
        assert request.request_id not in confirmed
        fresh.append(request.request_id)
        return run(self, request)

    monkeypatch.setenv("LLM_MAX_CONCURRENT_REQUESTS", "1")
    monkeypatch.setattr(AgentHarness, "run", resumed)
    replacement = repo.claim_game(mid, "next")
    result = MatchExecutor(repo, worker_id="next").execute(replacement)
    votes = [d for d in result.decision_records if d.phase == "DAY_VOTE"]
    assert [d.id for d in votes[:3]] == list(confirmed.values())
    assert votes[3].metadata["harness_request_id"] in fresh
    assert result.winner and replacement.attempts == 2
