import time

from fastapi.testclient import TestClient

from scripts.experiments.benchmark_studio import create_app

URL = "http://127.0.0.1:18791"
headers = {"origin": URL}
payload = {"models": ["fixed-1", "fixed-3"], "seed": 441, "pairs": 2, "rotation": 0}


def test_local_tasks_and_import(tmp_path):
    with TestClient(create_app(tmp_path), base_url=URL) as api:
        assert api.get("/").status_code == 200
        assert api.post("/runs", json=payload).status_code == 403
        assert api.post("/runs", headers=headers, json={**payload, "models": ["unknown"]}).status_code == 422
        assert api.post("/runs", headers=headers, json={**payload, "models": ["fixed-1", "fixed-1"]}).status_code == 422
        assert api.post("/runs", headers=headers, json=payload).status_code == 202
        for _ in range(100):
            state = api.get("/state").json()
            if not state["busy"]:
                break
            time.sleep(0.02)
        assert not state["busy"] and state["done"] == 16
        run = state["runs"][0]
        data = api.get("/runs/" + run["id"]).json()
        assert len(data["cases"]) == 8
        assert data["records"][1]["score"]["vote_correct"] == 3
        assert data["records"][0]["score"]["vote_correct"] == 1
        records = data["records"]
        records[0]["score"]["correct"] = 999
        assert api.post("/import", headers=headers, json=records).json()["records"][0]["score"]["correct"] < 9
        records[0]["rows"][0]["value"] = False
        assert api.post("/import", headers=headers, json=records).status_code == 422
    with TestClient(create_app(tmp_path), base_url=URL) as api:
        assert api.get("/state").json()["runs"][0]["id"] == run["id"]
        assert api.get("/state", headers={"host": "unrelated.example"}).status_code == 403


def test_busy_and_disabled_cloud(tmp_path, monkeypatch):
    from threading import Event

    from scripts.experiments import benchmark_studio as studio

    monkeypatch.delenv("SILICONFLOW_API_KEY", raising=False)
    entered = Event()
    release = Event()
    original = studio.run

    def delayed(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(studio, "run", delayed)
    with TestClient(create_app(tmp_path), base_url=URL, headers=headers) as api:
        assert api.get("/state").json()["cloud"] == []
        assert api.get("/ui/studio.js").status_code == 200
        assert api.post("/runs", json={**payload, "models": [studio.CLOUD_MODELS[0]]}).status_code == 422
        assert api.post("/runs", json=payload).status_code == 202
        try:
            assert entered.wait(2)
            assert api.post("/runs", json=payload).status_code == 409
        finally:
            release.set()
        for _ in range(100):
            if not api.get("/state").json()["busy"]:
                break
            time.sleep(0.02)
        assert len(list(tmp_path.glob("*.json"))) == 1
        sample = original(441, 2, None, "demo", "fixture")
        sample["other"] = "ignored"
        sample["rows"][0]["extra"] = "ignored"
        clean = api.post("/import", json=[sample]).json()["records"][0]
        assert "other" not in clean and "extra" not in clean["rows"][0]
        sample["rows"][0]["ms"] = -1
        assert api.post("/import", json=[sample]).status_code == 422
        assert api.post("/import", content=b" " * 2000001).status_code == 413
