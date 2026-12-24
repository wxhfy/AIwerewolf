import json
import secrets
import time
from pathlib import Path

import wasmtime
from fastapi.testclient import TestClient

from scripts.experiments.studio_access import issue
from scripts.experiments.studio_accounts import platform

URL = "http://127.0.0.1:18791"


def client(app):
    return TestClient(app, base_url=URL, headers={"origin": URL})


def register(api, name):
    data = {"name": name, "password": secrets.token_urlsafe()}
    assert api.post("/register", json=data).status_code == 200
    return data


def sample():
    return bytes(wasmtime.wat2wasm(Path("scripts/experiments/sample_agent.wat").read_text()))


def wait(api):
    for _ in range(400):
        state = api.get("/arena").json()
        if not state["busy"]:
            return state
        time.sleep(0.05)
    raise AssertionError


scenario = {"name": "私有牌组", "players": 7, "seeds": [105], "weights": [25] * 4}


def test_two_tenants(tmp_path):
    app = platform(tmp_path)
    with client(app) as a, client(app) as b:
        assert a.get("/arena").status_code == 401
        user = register(a, "alice")
        register(b, "bob")
        assert a.post("/claim").status_code == 401
        key = a.post("/scenarios", json=scenario).json()["id"]
        assert not b.get("/arena").json()["scenarios"]
        assert b.delete("/scenarios/" + key).status_code == 404
        assert a.post("/modules/test", content=sample()).status_code == 201
        assert "wasm:test" not in b.get("/arena").json()["local"]
        assert b.post("/agents/wasm:test/verify").status_code == 404
        task = {"names": ["wasm:test", "v6"], "scenario": scenario}
        assert a.post("/arena", json=task).status_code == 409
        assert a.post("/agents/wasm:test/verify").status_code == 200
        rid = a.post("/arena", json=task).json()["id"]
        assert b.post("/arena/" + rid + "/stop").status_code == 409
        assert wait(a)["history"][0]["count"] == 2
        assert a.get("/arena/" + rid).json()["eligible"] == 2
        assert b.get("/arena/" + rid).status_code == 404
        assert a.post("/modules/test", content=sample()).status_code == 201
        assert a.post("/arena", json=task).status_code == 409
        assert a.post("/logout").status_code == 200
        assert a.get("/state").status_code == 401
        assert a.post("/login", json=user).status_code == 200
        assert a.get("/arena/" + rid).status_code == 200
    with client(platform(tmp_path)) as api:
        assert api.post("/login", json=user).status_code == 200
        assert api.get("/arena/" + rid).status_code == 200


def test_owner_workspace(tmp_path):
    app = platform(tmp_path)
    with client(app) as a, client(app) as b:
        register(a, "owner")
        register(b, "other")
        for api, result in [(a, 200), (b, 409)]:
            assert api.post("/access", json={"code": issue(tmp_path)}).status_code == 200
            assert api.post("/claim").status_code == result
        assert a.get("/account").json()["admin"]
        assert not b.get("/account").json()["admin"]


def test_module_limits(tmp_path):
    with client(platform(tmp_path)) as api:
        register(api, "sandbox")
        assert api.post("/modules/test", content=b"not a module").status_code == 422
        assert api.post("/modules/test", content=bytes(131073)).status_code == 413
        for src in [
            '(module (import "env" "foo" (func)))',
            "(module (memory 65))",
            "(module (func $run (loop br 0)) (start $run))",
        ]:
            assert api.post("/modules/test", content=bytes(wasmtime.wat2wasm(src))).status_code == 201
            assert api.post("/agents/wasm:test/verify").status_code == 422
            assert not api.get("/arena").json()["verified"]


def test_single_decision_and_logout(tmp_path):
    app = platform(tmp_path)
    with client(app) as a, client(app) as b:
        data = register(a, "example")
        register(b, "another")
        assert a.post("/runs", json={"models": ["fixed-1"], "seed": 441, "pairs": 2, "rotation": 0}).status_code == 202
        wait(a)
        key = a.get("/state").json()["runs"][0]["id"]
        assert b.get("/runs/" + key).status_code == 404
        assert not b.get("/state").json()["runs"]
        assert a.post("/logout").status_code == 200
        assert a.post("/login", json={**data, "password": secrets.token_urlsafe()}).status_code == 401
        assert a.get("/runs/" + key).status_code == 401
        assert a.post("/login", json=data).status_code == 200
        assert a.get("/runs/" + key).status_code == 200


def test_batch_same_results():
    import os

    from scripts.experiments.studio_arena import runner

    if os.name != "posix":
        return
    job = {"players": 7, "seed": 441, "teams": {"wolf": "v6", "village": "v7"}}
    with runner(False) as run:
        reference = run(job, False)
    with runner(True) as run:
        assert reference == run(job, False) == run(job, False)


def test_manifest_removed_without_changing_decision():
    import json

    from scripts.experiments.studio_match import compact_messages

    data = {
        "context_manifest": {"context_budget": {"remaining": 99}},
        "agent_profile": {"name": "甲"},
        "decision_context": {"evidence": [1]},
        "action_options": [{"option_id": "pass"}],
    }
    messages = [{"role": "user", "content": "AIWEREWOLF_HARNESS_DECISION\n" + json.dumps(data)}]
    compact = compact_messages(messages)
    assert json.loads(compact[0]["content"].split("\n", 1)[1]) == {
        k: v for k, v in data.items() if k != "context_manifest"
    }
    assert "context_manifest" in messages[0]["content"]


def test_stale_tab_rejected(tmp_path):
    import re

    with client(platform(tmp_path)) as api:
        register(api, "alpha")
        stamp = re.search('name="workspace" content="([a-f0-9]+)"', api.get("/").text)[1]
        register(api, "bravo")
        assert api.post("/scenarios", json=scenario, headers={"X-Workspace-Stamp": stamp}).status_code == 412
        assert not api.get("/arena").json()["scenarios"]


def test_rankings_are_session_scoped(tmp_path):
    with client(platform(tmp_path)) as api:
        assert api.get("/ranking/").status_code == 401
        register(api, "rankuser")
        page = api.get("/ranking/")
        assert page.status_code == 200
        assert 'name="workspace"' in page.text
        assert page.headers["cache-control"] == "no-store"
        assert api.get("/ranking/ranking.js").status_code == 200
        assert api.get("/ranking/ranking.css").status_code == 200
        assert 'name="workspace"' not in Path("frontend/benchmark/ranking/index.html").read_text()


def test_only_finished_cloud_rankings_in_own_workspace(tmp_path):
    app = platform(tmp_path)
    with client(app) as first, client(app) as other:
        register(first, "first")
        assert first.get("/arena").json()["history"] == []
        folder = next((tmp_path / "tenants").iterdir()) / "arena"
        folder.mkdir(exist_ok=True)
        rows = [{"name": "example", "score": 40, "totals": [[2, 5]] * 4}]
        record = {
            "task": {"cloud": True, "scenario": scenario, "names": ["alpha", "beta"]},
            "time": "12-24 12:00",
            "execution": "cloud",
            "games": [
                {
                    "seed": 105,
                    "lineup": [1],
                    "issues": [],
                    "rounds": [],
                    "winner": "wolf",
                    "teams": {"wolf": a, "village": b},
                    "receipts": {n: {"completed": 1, "missing_receipts": 0} for n in (a, b)},
                }
                for a, b in [("alpha", "beta"), ("beta", "alpha")]
            ],
            "total": 2,
            "eligible": 2,
            "rows": rows,
        }
        for i, variant in enumerate([{}, {"execution": "local"}, {"total": 4}, {"games": [{}, {}]}]):
            (folder / f"{i}.json").write_text(json.dumps(record | variant))
        history = first.get("/arena").json()["history"]
        assert [item["model_scores"] for item in history[:3]] == [[], [], []]
        assert [r["score"] for r in history[3]["model_scores"]] == [1, 1]
        assert first.get("/arena/0").json()["score_rule"] == "wins-v1"
        register(other, "other")
        assert other.get("/arena").json()["history"] == []
