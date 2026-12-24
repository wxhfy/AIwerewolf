import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from scripts.experiments import studio_arena
from scripts.experiments.benchmark_studio import create_app
from scripts.experiments.studio_access import issue
from scripts.experiments.track_b_model_pair import CLOUD_MODELS

URL = "http://127.0.0.1:18791"
agent = "agent:demo"
verify = "/agents/" + agent + "/verify"
task = {"names": ["v6", agent], "scenario": {"name": "试跑", "players": 7, "seeds": [105], "weights": [25] * 4}}


@pytest.fixture
def studio(tmp_path, monkeypatch):
    path = tmp_path / "plugin.py"
    path.write_bytes(Path("scripts/experiments/sample_studio_agent.py").read_bytes())
    monkeypatch.setenv("STUDIO_AGENTS", json.dumps({"demo": str(path)}))
    monkeypatch.setenv("SILICONFLOW_API_KEY", "never-send-this")
    with TestClient(create_app(tmp_path), base_url=URL, headers={"origin": URL}) as api:
        yield api, path


def login(api, path):
    code = issue(path.parent)
    reply = api.post("/access", json={"code": code})
    assert reply.status_code == 200 and "HttpOnly" in reply.headers["set-cookie"]
    assert api.post("/access", json={"code": code}).status_code == 401


def test_owner_required_and_revoked(studio, monkeypatch):
    api, path = studio
    assert not api.get("/access").json()["owner"]
    assert api.post("/access", json={"code": "wrong"}).status_code == 401
    assert api.post(verify).status_code == 401
    assert api.post("/arena", json=task).status_code == 401
    assert api.post("/arena", json={**task, "cloud": True, "names": list(CLOUD_MODELS[:2])}).status_code == 401
    assert (
        api.post("/runs", json={"models": [CLOUD_MODELS[0]], "seed": 1, "pairs": 2, "rotation": 0}).status_code == 401
    )
    login(api, path)
    assert api.post("/arena", json=task).status_code == 409
    api.delete("/access")
    assert api.post(verify).status_code == 401
    code = issue(path.parent)
    monkeypatch.setattr(time, "time", lambda: 9999999999)
    assert api.post("/access", json={"code": code}).status_code == 401


def test_approval_bound_to_source(studio):
    api, path = studio
    login(api, path)
    response = api.post(verify)
    assert response.status_code == 200 and response.json()["games"] == 2
    assert agent in api.get("/arena").json()["verified"]
    path.write_text(path.read_text() + "\n# changed\n")
    assert api.post("/arena", json=task).status_code == 409
    assert agent not in api.get("/arena").json()["verified"]
    from scripts.experiments.studio_plugin import LocalPlanner

    with pytest.raises(ValueError):
        LocalPlanner(agent, 1, response.json()["digest"])


@pytest.mark.parametrize(
    "source",
    [
        "return {'option_id':'unavailable'}",
        "return {'option_id':options[0]['option_id'],'response':{'speech':''}}",
        "raise RuntimeError('sensitive')",
    ],
)
def test_bad_agent(studio, source):
    api, path = studio
    login(api, path)
    path.write_text("class Agent:\n def decide(self,view,options):\n  " + source)
    reply = api.post(verify)
    assert reply.status_code == 422 and "sensitive" not in reply.text
    assert api.post("/arena", json=task).status_code == 409


def test_timeout(studio, monkeypatch):
    api, path = studio
    login(api, path)
    original = studio_arena.one_game
    monkeypatch.setattr(studio_arena, "one_game", lambda job, cloud, timeout: original(job, cloud, timeout=2))
    path.write_text("class Agent:\n def decide(self,view,options):\n  import time;time.sleep(30)")
    assert api.post(verify).status_code == 408
    assert not api.get("/arena").json()["busy"]
    assert api.post("/arena", json=task).status_code == 409


@pytest.mark.parametrize("fault", ["identity", "usage", "budget", "provider"])
def test_meter_stops_real_game_loop(monkeypatch, fault):
    from backend.llm.deepseek import DeepSeekClient
    from backend.llm.fake import FakeLLMClient
    from scripts.experiments.studio_match import play

    monkeypatch.setenv("SILICONFLOW_API_KEY", "offline-test")
    calls = []

    def complete(client, messages, **kwargs):
        calls.append(client.model)
        if fault == "provider":
            raise TimeoutError
        return {
            **FakeLLMClient().complete(messages, **kwargs),
            "model": "unexpected" if fault == "identity" else client.model,
            "usage": {} if fault == "usage" else {"total_tokens": 1200},
        }

    monkeypatch.setattr(DeepSeekClient, "complete", complete)
    result = play(
        {"seed": 441, "players": 7, "teams": {"wolf": CLOUD_MODELS[0], "village": CLOUD_MODELS[-1]}, "remaining": 1000}
    )
    assert result == {"stopped": fault, "tokens": 1200 if fault == "budget" else 0}
    assert len(calls) == 1


def test_stop_does_not_launch_second_game(studio, monkeypatch):
    api, path = studio
    login(api, path)
    calls = []

    def interrupted(job, cloud):
        calls.append(job)
        return {"stopped": "budget", "tokens": 1024}

    monkeypatch.setattr(studio_arena, "one_game", interrupted)
    r = api.post("/arena", json={**task, "names": list(CLOUD_MODELS[:2]), "cloud": True, "token_limit": 1000})
    assert r.status_code == 202
    for _ in range(100):
        state = api.get("/arena").json()
        if not state["busy"]:
            break
        time.sleep(0.01)
    assert len(calls) == 1 and calls[0]["remaining"] == 1000
    assert state["history"][0]["status"] == "blocked" and "1024" in state["error"]
    key = r.json()["id"]
    assert api.post(f"/arena/{key}/resume").status_code == 409
    assert api.get(f"/arena/{key}").json()["tokens"] == 1024
    series = api.get("/series").json()
    assert len(series) == 1 and not series[0]["evidence"]["ranked"]
    assert series[0]["seeds"] == task["scenario"]["seeds"]
