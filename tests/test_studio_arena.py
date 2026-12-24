import json
import time
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from scripts.experiments.benchmark_studio import create_app
from scripts.experiments.studio_arena import Scenario
from scripts.experiments.studio_arena import Tournament
from scripts.experiments.studio_arena import leaderboard
from scripts.experiments.studio_arena import one_game
from scripts.experiments.studio_arena import schedule

URL = "http://127.0.0.1:18791"
SET = Scenario(name="换边", seeds=[441], weights=[25, 20, 20, 35], players=7)


def test_mirror_and_scores():
    task = Tournament(scenario=SET, names=["v6", "v7"])
    jobs = schedule(task)
    assert jobs[0]["teams"] == {"wolf": "v6", "village": "v7"}
    assert jobs[1]["teams"] == {"wolf": "v7", "village": "v6"}
    games = [
        {**job, "lineup": [1], "issues": [], "winner": "wolf", "rounds": [{"total": 4, "hits": 2, "focus": 2}]}
        for job in jobs
    ]
    assert leaderboard(task, games[:1])["eligible"] == 0
    row = leaderboard(task, games)["rows"][0]
    assert row["score"] == 1 and row["losses"] == 1
    assert row["wolf_wins"] == 1 and row["village_wins"] == 0
    task.scenario.weights = [100, 0, 0, 0]
    assert [r["score"] for r in leaderboard(task, games)["rows"]] == [1, 1]
    games[1]["winner"] = "village"
    assert [r["score"] for r in leaderboard(task, games)["rows"]] == [2, 0]
    games[0]["issues"] = ["fallback"]
    assert leaderboard(task, games)["eligible"] == 0
    games[0]["issues"] = []
    games[0]["lineup"] = [2]
    assert leaderboard(task, games)["eligible"] == 0
    assert len(schedule(Tournament(scenario=SET, names=["a", "b", "c"]))) == 6
    with pytest.raises(HTTPException):
        schedule(Tournament(scenario=SET, names=["a", "a"]))


def test_studio_run(tmp_path, monkeypatch):
    monkeypatch.delenv("SILICONFLOW_API_KEY", raising=False)
    monkeypatch.delenv("STUDIO_AGENTS", raising=False)
    with TestClient(create_app(tmp_path), base_url=URL, headers={"origin": URL}) as api:
        scenario = SET.model_dump()
        for bad in ({"weights": [5] * 4}, {"seeds": [1, 1]}, {"seeds": [-1]}, {"players": 8}):
            assert api.post("/scenarios", json={**scenario, **bad}).status_code == 422
        key = api.post("/scenarios", json=scenario).json()["id"]
        assert api.get("/arena").json()["scenarios"][0]["name"] == SET.name
        task = {"scenario": scenario, "names": ["v6", "v7"]}
        assert api.post("/arena", json={**task, "cloud": True}).status_code == 422
        assert api.post("/arena", json={**task, "names": ["v6", "agent:unknown"]}).status_code == 422
        rid = api.post("/arena", json=task).json()["id"]
        assert api.post("/arena", json=task).status_code == 409
        for _ in range(600):
            if not api.get("/arena").json()["busy"]:
                break
            time.sleep(0.1)
        result = api.get("/arena/" + rid).json()
        assert result["eligible"] == 2
        assert result["games"][0]["branches"][0]["runs"] == 3
        assert api.delete("/scenarios/" + key).status_code == 200
        assert api.get("/arena/" + rid).json()["task"] == {**task, "cloud": False, "token_limit": 200000}


def test_external_agent_seat(monkeypatch):
    path = Path("scripts/experiments/sample_studio_agent.py").resolve()
    monkeypatch.setenv("STUDIO_AGENTS", json.dumps({"example": str(path)}))
    from scripts.experiments.studio_plugin import fingerprint

    result = one_game(
        {
            "revisions": {"agent:example": fingerprint("agent:example")},
            "seed": 105,
            "players": 7,
            "teams": {"wolf": "agent:example", "village": "v6"},
        },
        False,
    )
    assert not result["issues"] and result["actions"]["agent:example"] > 0


def test_cloud_mirror_routes_and_receipts(monkeypatch):
    from backend.llm.deepseek import DeepSeekClient
    from backend.llm.fake import FakeLLMClient
    from scripts.experiments.studio_match import play
    from scripts.experiments.track_b_model_pair import CLOUD_MODELS

    monkeypatch.setenv("SILICONFLOW_API_KEY", "mock-no-network")

    def complete(client, messages, **kwargs):
        assert client.base_url == "https://api.siliconflow.cn/v1"
        return {**FakeLLMClient().complete(messages, **kwargs), "model": client.model, "usage": {"total_tokens": 300}}

    monkeypatch.setattr(DeepSeekClient, "complete", complete)
    task = Tournament(scenario=SET, names=[CLOUD_MODELS[0], CLOUD_MODELS[-1]], cloud=True)
    games = [play(job) for job in schedule(task)]
    for game in games:
        assert not game["issues"]
        assert set(game["receipts"]) == set(task.names)
        assert all(r["completed"] > 0 and not r["unconfirmed"] for r in game["receipts"].values())
        assert "mock-no-network" not in json.dumps(game)
    assert leaderboard(task, games)["eligible"] == 2
    games[0]["receipts"].clear()
    assert leaderboard(task, games)["eligible"] == 0


def test_skip_ineligible_votes_and_wrong_swap():
    task = Tournament(scenario=SET, names=["v6", "v7"])
    games = [
        {
            **job,
            "lineup": [1],
            "issues": [],
            "winner": "wolf",
            "rounds": [{"wolf_available": False, "total": 3, "hits": 0, "focus": 0}],
        }
        for job in schedule(task)
    ]
    result = leaderboard(task, games)
    assert result["rows"][0]["score"] == 1
    assert result["rows"][0]["games"] == 2
    assert not leaderboard(task, [games[0], games[0]])["eligible"]


def test_stop_after_game(tmp_path, monkeypatch):
    from threading import Event

    from scripts.experiments import studio_arena

    entered = Event()
    finish = Event()

    def play(job, cloud):
        entered.set()
        assert finish.wait(5)
        return {**job, "issues": [], "winner": "wolf", "rounds": [], "lineup": []}

    monkeypatch.setattr(studio_arena, "one_game", play)
    with TestClient(create_app(tmp_path), base_url=URL, headers={"origin": URL}) as api:
        key = api.post("/arena", json={"scenario": SET.model_dump(), "names": ["v6", "v7"]}).json()["id"]
        assert entered.wait(5)
        try:
            assert api.post("/arena/other/stop").status_code == 409
            assert api.post("/arena/" + key + "/stop").status_code == 200
        finally:
            finish.set()
        for _ in range(100):
            if not api.get("/arena").json()["busy"]:
                break
            time.sleep(0.02)
        data = api.get("/arena/" + key).json()
        assert len(data["games"]) == 1 and not data["eligible"]


def test_pair_evidence_counts_seeds_and_requires_consistency():
    task = Tournament(scenario=SET.model_copy(update={"seeds": list(range(10))}), names=["v6", "v7"])
    games = [
        dict(
            job,
            lineup=[1],
            issues=[],
            winner=next(t for t, n in job["teams"].items() if n == "v6"),
            rounds=[{"total": 3, "hits": 1, "focus": 1}],
        )
        for job in schedule(task)
    ]
    measured = leaderboard(task, games)["evidence"]
    assert measured["ranked"] and measured["seeds"] == 10
    pair = measured["pairs"][0]
    assert (pair["wins"], pair["ties"], pair["losses"]) == (10, 0, 0)
    assert pair["adjusted_p"] == 2 / 1024
    assert not leaderboard(task, games[:-1])["evidence"]["ranked"]
    games[0]["issues"] = ["fallback"]
    assert leaderboard(task, games)["evidence"]["seeds"] == 9
    games[0]["issues"] = []
    for g in games:
        g["winner"] = "wolf"
    measured = leaderboard(task, games)["evidence"]
    assert not measured["ranked"]
    assert measured["pairs"][0]["ties"] == 10
    assert measured["pairs"][0]["adjusted_p"] == 1


def test_series_is_fixed_before_scoring_and_deduplicates():
    from scripts.experiments.studio_arena import model_series

    def batch(seed, *, flip=False, limit=200000):
        task = Tournament(
            scenario=SET.model_copy(update={"seeds": [seed]}), names=["left", "right"], cloud=True, token_limit=limit
        )
        games = [
            dict(
                job,
                lineup=[1],
                issues=[],
                winner=next(side for side, n in job["teams"].items() if n == ("right" if flip else "left")),
                rounds=[{"total": 3, "hits": 1, "focus": 1}],
                receipts={n: {"completed": 2, "missing_receipts": 0} for n in task.names},
            )
            for job in schedule(task)
        ]
        return {
            "protocol": "mirror-v1",
            "version": 2,
            "execution": "cloud",
            "task": task.model_dump(),
            "games": games,
            "total": 2,
        }

    data = [batch(i) for i in range(10)]
    result = model_series([*data, batch(0, flip=True), batch(11), batch(0, limit=5000)])
    assert len(result) == 2
    assert result[0]["evidence"]["ranked"] and result[0]["seeds"] == list(range(10))
    assert result[0]["duplicates"] == 1
    assert not result[1]["evidence"]["ranked"]
    data[0]["games"][0]["receipts"] = {}
    assert not model_series(data)[0]["evidence"]["ranked"]
    assert not model_series([{**data[1], "execution": "local"}])


def test_round_robin_uses_only_winners_and_rejects_partial_seed():
    task = Tournament(scenario=Scenario(name="三方赛", players=7, seeds=[11, 12]), names=["A", "B", "C"])
    games = []
    for job in schedule(task):
        teams = job["teams"]
        # A beats B and C, B beats C. There are no ballots in this fixture.
        winner = min(teams, key=teams.get)
        games.append(dict(job, lineup=[1], issues=[], winner=winner))
    games[-1]["issues"] = ["fallback"]
    result = leaderboard(task, games)
    assert result["score_rule"] == "wins-v1"
    assert result["eligible"] == 6
    assert [(r["name"], r["score"], r["losses"]) for r in result["rows"]] == [("A", 4, 0), ("B", 2, 2), ("C", 0, 4)]
    assert all(r["wolf_wins"] + r["village_wins"] == r["wins"] == r["score"] for r in result["rows"])
    assert not result["evidence"]["ranked"]
    assert all(r["score"] is None for r in leaderboard(task, games[:5])["rows"])


def test_pair_elo_counts_mirror_once_and_separates_camp_sweeps():
    task = Tournament(scenario=Scenario(name="换边", players=9, seeds=[11, 12, 13]), names=["A", "B"])
    games = [
        dict(job, lineup=[1], issues=[], winner=side)
        for job, side in zip(schedule(task), ["wolf", "wolf", "village", "village", "wolf", "village"], strict=True)
    ]
    split = leaderboard(task, games[:4])
    assert [r["elo"] for r in split["rows"]] == [1500, 1500]
    pair = split["evidence"]["pairs"][0]
    assert (pair["wolf_sweeps"], pair["village_sweeps"]) == (1, 1)
    report = leaderboard(task, games)
    assert [(r["elo"], r["score"]) for r in report["rows"]] == [(1516, 4), (1484, 2)]
    assert leaderboard(task, games[:1])["rows"][0]["elo"] is None
    games[-1]["issues"] = ["fallback"]
    assert leaderboard(task, games)["rows"] == split["rows"]


def test_elo_updates_opponents_simultaneously():
    def calculate(names):
        task = Tournament(scenario=Scenario(name="循环赛", players=9, seeds=[1, 2]), names=names)
        games = [
            dict(job, lineup=[1], issues=[], winner=min(job["teams"], key=job["teams"].get)) for job in schedule(task)
        ]
        return {r["name"]: r["elo"] for r in leaderboard(task, games)["rows"]}

    result = calculate(["A", "B", "C"])
    assert calculate(["C", "B", "A"]) == result
    assert result["B"] == 1500 and result["A"] > result["B"] > result["C"]
    assert sum(result.values()) == pytest.approx(4500)


def test_compound_witch_move_is_one_choice_and_two_actions():
    from types import SimpleNamespace

    from scripts.experiments.studio_match import decision_counts

    def move(request, option):
        return SimpleNamespace(player_id="1", metadata={"harness_request_id": request, "harness_option_id": option})

    double = move("night-1", "witch:save:3:poison:4")
    hold = move("night-2", "witch:hold")
    assert decision_counts([double, double, hold], {"1": "A"}) == ({"A": 2}, {"A": 3})


def wait_for_result(api, key):
    for _ in range(300):
        if not api.get("/arena").json()["busy"]:
            return api.get("/arena/" + key).json()
        time.sleep(0.01)
    pytest.fail("Worker did not finish")


def test_repeat_request_and_resume_after_restart(tmp_path, monkeypatch):
    from scripts.experiments import studio_arena

    calls = []

    def game(job, cloud):
        calls.append(job["teams"]["wolf"])
        if len(calls) == 2:
            raise RuntimeError("private")
        return dict(job, issues=[], rounds=[], winner="wolf", lineup=[1])

    monkeypatch.setattr(studio_arena, "one_game", game)
    headers = {"origin": URL, "Idempotency-Key": "a" * 32}
    task = {"scenario": SET.model_dump(), "names": ["v6", "v7"]}
    with TestClient(create_app(tmp_path), base_url=URL, headers=headers) as api:
        key = api.post("/arena", json=task).json()["id"]
        report = wait_for_result(api, key)
        assert report["status"] == "interrupted" and report["eligible"] == 0
        assert "private" not in json.dumps(report)
    with TestClient(create_app(tmp_path), base_url=URL, headers=headers) as api:
        assert api.post("/arena", json=task).json()["id"] == key
        assert api.post("/arena", json={**task, "names": ["v7", "v6"]}).status_code == 409
        assert api.post(f"/arena/{key}/resume").status_code == 202
        result = wait_for_result(api, key)
        assert result["status"] == "completed" and result["eligible"] == 2
        assert [r["score"] for r in result["rows"]] == [1, 1]
        assert api.post(f"/arena/{key}/resume").status_code == 409
        assert len(api.get("/arena").json()["history"]) == 1
        assert calls == ["v6", "v7", "v7"]


def test_invalid_diagnostic_does_not_block_settlement():
    task = Tournament(scenario=SET, names=["v6", "v7"])
    games = [dict(job, lineup=[1], winner="wolf", issues=[], skills=None) for job in schedule(task)]
    report = leaderboard(task, games)
    assert report["diagnostic_error"] and report["skills"] is None
    assert [r["score"] for r in report["rows"]] == [1, 1]


def test_completed_match_survives_broken_counterfactual(monkeypatch):
    from scripts.experiments.ballot_futures import BallotStudy
    from scripts.experiments.studio_match import play

    def fail(self):
        raise ValueError("diagnostic failure")

    monkeypatch.setattr(BallotStudy, "futures", fail)
    task = Tournament(scenario=SET, names=["v6", "v7"])
    games = [play(job) for job in schedule(task)]
    report = leaderboard(task, games)
    assert report["diagnostic_error"] and report["skills"] is None
    assert report["eligible"] == 2 and sum(r["score"] for r in report["rows"]) == 2
