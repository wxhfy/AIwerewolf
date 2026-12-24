import json

import pytest

from scripts.experiments import studio_match
from scripts.experiments import studio_responses as remote


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("STUDIO_RESPONSES_URL", "https://example.invalid/v1/responses")
    monkeypatch.setenv("STUDIO_RESPONSES_KEY", "offline-only")
    monkeypatch.setenv("STUDIO_RESPONSES_MODELS", "alpha,beta")
    return {
        "seed": 441,
        "players": 7,
        "teams": {"wolf": "responses:alpha", "village": "responses:beta"},
        "remaining": 200000,
    }


def reply(body):
    prompt = json.loads(body["input"][0]["content"])
    choice = prompt["options"][0]
    return {
        "model": body["model"],
        "status": "completed",
        "usage": {"total_tokens": 20, "input_tokens": 15, "output_tokens": 5},
        "output": [{"type": "message", "content": [{"text": "我先听后面发言。" if choice == "talk" else choice}]}],
    }


def test_responses_match_is_metered_and_private(configured, monkeypatch):
    seen = []

    def send(body):
        data = json.loads(body["input"][0]["content"])
        assert "offline-only" not in str(data)
        assert "lineup" not in data
        if not seen:
            seen.append(body)
            return {**reply(body), "output": []}
        return reply(body)

    monkeypatch.setattr(remote, "send", send)
    game = remote.play(configured, studio_match.play)
    assert not game["issues"]
    assert set(game["receipts"]) == set(configured["teams"].values())
    assert sum(r["tokens"] for r in game["receipts"].values()) == 20 * (sum(game["decisions"].values()) + 1)
    assert "offline-only" not in json.dumps(game)


@pytest.mark.parametrize("failure", ["identity", "budget", "usage", "provider"])
def test_responses_stop(configured, monkeypatch, failure):
    def send(body):
        if failure == "provider":
            raise TimeoutError
        result = reply(body)
        if failure == "usage":
            result.pop("usage")
        if failure == "identity":
            result["model"] = "different"
        return result

    if failure == "budget":
        configured["remaining"] = 1
    monkeypatch.setattr(remote, "send", send)
    assert remote.play(configured, studio_match.play)["stopped"] == failure


def test_auto_score_and_replay_request(configured, monkeypatch, tmp_path):
    import time

    from fastapi.testclient import TestClient

    from scripts.experiments import studio_arena
    from scripts.experiments.benchmark_studio import create_app

    url = "http://127.0.0.1:18791"
    headers = {"origin": url, "Idempotency-Key": "c" * 32}
    names = list(configured["teams"].values())
    body = {"names": names, "cloud": True, "scenario": {"players": 7, "seeds": [441], "name": "自动换边"}}
    calls = []

    def run(job, cloud):
        assert cloud
        calls.append(job["remaining"])
        return remote.play(job, studio_match.play)

    monkeypatch.setattr(studio_arena, "one_game", run)
    monkeypatch.setattr(remote, "send", reply)
    with TestClient(create_app(tmp_path, private=True), base_url=url, headers=headers) as api:
        assert api.get("/arena").json()["responses"] == []
        assert api.post("/arena", json=body).status_code == 422
    with TestClient(create_app(tmp_path, operator=lambda _: None), base_url=url, headers=headers) as api:
        assert api.get("/arena").json()["responses"] == names
        key = api.post("/arena", json=body).json()["id"]
        assert api.post("/arena", json=body).json()["id"] == key
        for _ in range(300):
            if not api.get("/arena").json()["busy"]:
                break
            time.sleep(0.02)
        report = api.get("/arena/" + key).json()
        assert report["status"] == "completed" and report["eligible"] == 2
        assert len(calls) == 2 and calls[1] < calls[0]
        assert sum(r["score"] for r in report["rows"]) == 2
        assert api.get("/series").json()[0]["rows"] == report["rows"]
        assert api.get("/arena").json()["history"][0]["model_scores"] == report["rows"]
        assert "offline-only" not in json.dumps(report)


def test_unknown_cloud_cost_cannot_resume_after_crash(configured, tmp_path):
    from fastapi.testclient import TestClient

    from scripts.experiments.benchmark_studio import create_app
    from scripts.experiments.studio_arena import Scenario
    from scripts.experiments.studio_arena import Tournament

    url = "http://127.0.0.1:18791"
    task = Tournament(
        names=list(configured["teams"].values()), cloud=True, scenario=Scenario(name="崩溃恢复", players=7, seeds=[441])
    )
    with TestClient(create_app(tmp_path, operator=lambda _: None), base_url=url, headers={"origin": url}) as api:
        data = {
            "status": "running",
            "inflight": True,
            "time": "10:00",
            "task": task.model_dump(),
            "execution": "cloud",
            "games": [],
            "total": 2,
        }
        (tmp_path / "arena" / "lost.json").write_text(json.dumps(data))
        report = api.get("/arena/lost").json()
        assert report["status"] == "interrupted" and not report["resumable"]
        assert api.post("/arena/lost/resume").status_code == 409
        assert not api.get("/arena").json()["history"][0]["model_scores"]
