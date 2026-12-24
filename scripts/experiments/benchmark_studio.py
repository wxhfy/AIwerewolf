"""Tenant-scoped, loopback-only benchmark UI. Never mount this in the public game API."""

import argparse
import json
import os
import threading
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI
from fastapi import HTTPException
from fastapi import Request
from fastapi.responses import FileResponse
from fastapi.responses import Response
from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

from backend.eval.decision_benchmark import build_suite
from scripts.experiments.decision_benchmark import compare
from scripts.experiments.decision_benchmark import run
from scripts.experiments.decision_benchmark import shared_scores
from scripts.experiments.probe_client import probe_client
from scripts.experiments.track_b_model_pair import CLOUD_MODELS

FIXED = {f"fixed-{i}": f"固定投 {i} 号" for i in range(1, 4)}
HOST = "127.0.0.1:18791"
ASSETS = Path(__file__).resolve().parents[2] / "frontend" / "benchmark"


class Task(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    conflict: bool = False
    models: list[str] = Field(min_length=1, max_length=3)
    seed: int = Field(ge=0, le=999999999)
    pairs: int = Field(ge=2, le=10, multiple_of=2)
    rotation: int = Field(ge=0, le=2)


def report(records):
    if not isinstance(records, list) or not 1 <= len(records) <= 8:
        raise ValueError
    for r in records:
        spec = r["conditions"]
        if type(spec["pairs"]) is not int or type(spec["seed"]) is not int or type(spec.get("rotation", 0)) is not int:
            raise ValueError
        if abs(spec["seed"]) > 2**53 - 1:
            raise ValueError
        if (
            not isinstance(r["model"], str)
            or not 1 <= len(r["model"]) <= 120
            or not r["model"].isprintable()
            or not r["model"].strip()
        ):
            raise ValueError
        if not isinstance(r["rows"], list):
            raise ValueError
        if (
            type(r["simulated"]) is not bool
            or r["provider"] not in ("fixture", "siliconflow", "loopback")
            or r["simulated"] != (r["provider"] == "fixture")
        ):
            raise ValueError
        for row in r["rows"]:
            if row["ms"] is not None and (type(row["ms"]) is not int or not 0 <= row["ms"] <= 2**53 - 1):
                raise ValueError
    checked = compare(records)
    for i, r in enumerate(checked):
        checked[i] = {k: r[k] for k in ("model", "conditions", "simulated", "provider", "score")}
        checked[i]["rows"] = [{k: row[k] for k in ("index", "status", "value", "ms")} for row in r["rows"]]
    spec = checked[0]["conditions"]
    suite = build_suite(spec["seed"], spec["pairs"], rotation=spec.get("rotation", 0), conflict=spec["version"] == 2)
    from backend.eval.studio_skills import belief_changes

    for record in checked:
        record["changes"] = belief_changes(
            suite,
            [
                row["value"] if all(other["rows"][i]["status"] == "ok" for other in checked) else None
                for i, row in enumerate(record["rows"])
            ],
        )
    return {"records": checked, "cases": [asdict(c) for c in suite], "common": shared_scores(checked, suite)}


def create_app(directory, *, operator=None, private=False):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    directory.mkdir(exist_ok=True, parents=True)
    lock = threading.Lock()
    state = {"busy": False, "done": 0, "total": 0, "error": None, "latest": None}
    cloud = list(CLOUD_MODELS) if not private and os.getenv("SILICONFLOW_API_KEY", "").strip() else []

    from scripts.experiments.studio_access import install
    from scripts.experiments.studio_arena import attach

    require = operator or install(app, directory)
    attach(app, directory, lock, state, cloud, require, private=private)

    @app.middleware("http")
    async def local(request: Request, call_next):
        if request.headers.get("host") != HOST or (
            request.method != "GET" and request.headers.get("origin") != "http://" + HOST
        ):
            return Response(status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; style-src 'self' 'unsafe-inline'; object-src 'none'"
        )
        return response

    @app.get("/")
    def home():
        return FileResponse(ASSETS / "index.html")

    @app.get("/ui/{name}")
    def asset(name: str):
        if name not in {"studio.js", "studio.css", "arena.js", "workspace.js", "skills.js"}:
            raise HTTPException(404)
        return FileResponse(ASSETS / name)

    summaries = {}

    @app.get("/state")
    def status():
        runs = []
        for path in sorted(directory.glob("*.json"), reverse=True)[:50]:
            try:
                stamp = path.stat().st_mtime_ns
                if path not in summaries or summaries[path][0] != stamp:
                    data = json.loads(path.read_text())
                    summaries[path] = (
                        stamp,
                        {"id": path.stem, "time": data["time"], "models": [r["model"] for r in data["records"]]},
                    )
                runs.append(summaries[path][1])
            except (ValueError, KeyError, TypeError, OSError):
                continue
        with lock:
            return {**state, "runs": runs, "cloud": cloud, "fixed": FIXED}

    @app.get("/runs/{key}")
    def get(key: str):
        if not key.isalnum():
            raise HTTPException(404)
        path = directory / (key + ".json")
        if not path.is_file():
            raise HTTPException(404)
        return report(json.loads(path.read_text())["records"])

    @app.post("/import")
    async def load(request: Request):
        raw = bytearray()
        async for part in request.stream():
            if len(raw) + len(part) > 2_000_000:
                raise HTTPException(413)
            raw.extend(part)
        try:
            return report(json.loads(raw))
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError, IndexError) as exc:
            raise HTTPException(422, "请检查文件格式、模型名、种子、预算及题目指纹。") from exc

    def progress():
        with lock:
            state["done"] += 1

    def execute(task):
        try:
            records = []
            for model in task.models:
                if model in FIXED:
                    record = run(
                        task.seed,
                        task.pairs,
                        None,
                        FIXED[model],
                        "fixture",
                        rotation=task.rotation,
                        fixed_seat=int(model[-1]),
                        progress=progress,
                        conflict=task.conflict,
                    )
                else:
                    args = argparse.Namespace(model=model, siliconflow=True, local_port=None)
                    with probe_client(argparse.ArgumentParser(), args) as client:
                        record = run(
                            task.seed,
                            task.pairs,
                            client,
                            model,
                            "siliconflow",
                            rotation=task.rotation,
                            progress=progress,
                            conflict=task.conflict,
                        )
                records.append(record)
            now = datetime.now().astimezone()
            key = now.strftime("%Y%m%d%H%M%S%f") + uuid4().hex[:8]
            tmp = directory / (key + ".tmp")
            tmp.write_text(
                json.dumps({"time": now.strftime("%m-%d %H:%M"), "records": compare(records)}, ensure_ascii=False)
            )
            tmp.replace(directory / (key + ".json"))
            with lock:
                state["latest"] = key
        except (Exception, SystemExit):
            with lock:
                state["error"] = "运行失败，请检查模型配置和本地存储。"
        finally:
            with lock:
                state["busy"] = False

    @app.post("/runs", status_code=202)
    def start(task: Task, request: Request):
        if any(m in cloud for m in task.models):
            require(request)
        names = set(task.models)
        if len(names) != len(task.models) or not (names <= set(cloud) or names <= set(FIXED)):
            raise HTTPException(422, "请在同一类中选择不同模型。")
        with lock:
            if state["busy"]:
                raise HTTPException(409, "已有任务运行中。")
            state.update(busy=True, total=4 * task.pairs * len(names), done=0, error=None, latest=None)
        threading.Thread(target=execute, args=(task,), daemon=False).start()
        return {"accepted": True}

    return app


if __name__ == "__main__":
    import uvicorn

    from scripts.experiments.studio_access import issue

    parser = argparse.ArgumentParser()
    parser.add_argument("--pair", action="store_true", help="Print a single-use local owner code, valid five minutes")
    directory = Path("outputs/benchmark-studio")
    if parser.parse_args().pair:
        print(issue(directory))
        raise SystemExit
    from scripts.experiments.studio_accounts import platform

    uvicorn.run(platform(directory), host="127.0.0.1", port=18791, access_log=False)
