"""Local tournament scheduler. Only complete, mirrored blocks contribute to rankings."""

import hashlib
import json
import os
import re
import select
import subprocess
import sys
import threading
from contextlib import contextmanager
from datetime import datetime
from itertools import combinations
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from fastapi import Request
from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

from scripts.experiments.studio_plugin import fingerprint
from scripts.experiments.studio_plugin import registry

BOTS = ["v6", "v7"]


class Scenario(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=40)
    players: Literal[7, 9, 12]
    seeds: list[int] = Field(min_length=1, max_length=10)
    weights: list[int] = Field(min_length=4, max_length=4)


class Tournament(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    scenario: Scenario
    names: list[str] = Field(min_length=2, max_length=4)
    cloud: bool = False
    token_limit: int = Field(default=200000, ge=1000, le=1000000)


def schedule(task):
    s = task.scenario
    if (
        len(set(s.seeds)) != len(s.seeds)
        or any(not 0 <= v <= 999999999 for v in s.seeds)
        or min(s.weights) < 0
        or sum(s.weights) != 100
    ):
        raise HTTPException(422, "种子须唯一且在 0 至 999999999 之间，权重须为非负整数且合计为 100。")
    if len(set(task.names)) != len(task.names):
        raise HTTPException(422, "请选择不同的参赛方。")
    return [
        {"seed": seed, "players": s.players, "teams": {"wolf": w, "village": v}}
        for seed in s.seeds
        for a, b in combinations(task.names, 2)
        for w, v in ((a, b), (b, a))
    ]


def leaderboard(task, games):
    # Every competitor gets the same seeds and both roles against all peers.
    size = len(task.names) * (len(task.names) - 1)
    expected = schedule(task)
    accepted = []
    for i in range(0, len(games), size):
        block = games[i : i + size]
        if len(block) == size and all(
            not g["issues"]
            and g["lineup"] == block[0]["lineup"]
            and g["seed"] == expected[i + j]["seed"]
            and g["teams"] == expected[i + j]["teams"]
            and g["winner"] in g["teams"]
            for j, g in enumerate(block)
        ):
            accepted.extend(block)
    rows = []
    for name in task.names:
        totals = [[0, 0] for _ in range(4)]
        for g in accepted:
            if name not in g["teams"].values():
                continue
            village = g["teams"]["village"] == name
            totals[3][0] += int(g["teams"][g["winner"]] == name)
            totals[3][1] += 1
            for r in g["rounds"]:
                if not r.get("wolf_available", True):
                    continue
                if village:
                    totals[0][0] += r["hits"]
                    totals[0][1] += r["total"]
                    if r["total"] >= 2:
                        totals[2][0] += r["focus"] if r["focus"] >= 2 else 0
                        totals[2][1] += r["total"]
                elif r["total"]:
                    totals[1][0] += int(r["hits"] == 0)
                    totals[1][1] += 1
        values = [100 * x / n if n else None for x, n in totals]
        weights = task.scenario.weights
        score = (
            None
            if any(v is None and w for v, w in zip(values, weights, strict=True))
            else round(sum((v or 0) * w for v, w in zip(values, weights, strict=True)) / 100, 2)
        )
        rows.append({"name": name, "score": score, "totals": totals})
    rows.sort(key=lambda r: -r["score"] if r["score"] is not None else 1)
    return {"eligible": len(accepted), "rows": rows}


_workers = threading.BoundedSemaphore(3)


def one_game(job, cloud, *, timeout=None):
    with _workers:
        return _isolated_game(job, cloud, timeout=timeout)


def _isolated_game(job, cloud, *, timeout=None):
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TMPDIR", "SYSTEMROOT") if k in os.environ}
    if cloud:
        env["SILICONFLOW_API_KEY"] = os.environ["SILICONFLOW_API_KEY"]
    elif any(n.startswith("agent:") for n in job["teams"].values()):
        env["STUDIO_AGENTS"] = os.environ["STUDIO_AGENTS"]
    result = subprocess.run(
        [sys.executable, "-m", "scripts.experiments.studio_match"],
        input=json.dumps(job),
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout or (3600 if cloud else 180),
        check=True,
    )
    return json.loads(result.stdout)


@contextmanager
def runner(enabled):
    if not enabled:
        yield one_game
        return
    with (
        _workers,
        subprocess.Popen(
            [sys.executable, "-m", "scripts.experiments.studio_match", "--batch"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            env={"PATH": os.environ.get("PATH", "")},
        ) as worker,
    ):

        def run(job, cloud):
            worker.stdin.write(json.dumps(job) + "\n")
            worker.stdin.flush()
            if not select.select([worker.stdout], [], [], 180)[0]:
                raise TimeoutError
            return json.loads(worker.stdout.readline())

        try:
            yield run
        finally:
            worker.stdin.close()
            try:
                worker.wait(timeout=2)
            except subprocess.TimeoutExpired:
                worker.kill()


def attach(app, root, lock, state, cloud, require, *, private=False):
    folder = root / "arena"
    folder.mkdir(exist_ok=True)
    profiles = root / "scenarios"
    profiles.mkdir(exist_ok=True)
    local = BOTS + ([] if private else list(registry()))
    modules = root / "modules"
    modules.mkdir(exist_ok=True)

    def paths():
        return {"wasm:" + p.stem: str(p.resolve()) for p in modules.glob("*.wasm")}

    def revision(name):
        if name.startswith("wasm:"):
            return hashlib.sha256(Path(paths()[name]).read_bytes()).hexdigest()
        return fingerprint(name)

    @app.post("/modules/{alias}", status_code=201)
    async def upload(alias: str, request: Request):
        if not re.fullmatch(r"[a-z0-9_-]{1,32}", alias):
            raise HTTPException(422, "名称只允许小写字母、数字、下划线和短横线。")
        data = bytearray()
        async for part in request.stream():
            if len(data) + len(part) > 131072:
                raise HTTPException(413, "模块最大 128 KiB。")
            data.extend(part)
        if not data.startswith(b"\x00asm\x01\x00\x00\x00"):
            raise HTTPException(422, "请使用 WebAssembly 二进制文件。")
        target = modules / (alias + ".wasm")
        with lock:
            if state["busy"]:
                raise HTTPException(409, "请等待任务结束。")
            if not target.exists() and len(paths()) >= 10:
                raise HTTPException(409, "每个账号最多保留十个模块。")
            tmp = target.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(target)
            approved.pop("wasm:" + alias, None)
        return {"name": "wasm:" + alias}

    @app.delete("/modules/{alias}")
    def delete_module(alias: str):
        with lock:
            if state["busy"]:
                raise HTTPException(409, "请等待任务结束。")
            name = "wasm:" + alias
            if name not in paths():
                raise HTTPException(404)
            Path(paths()[name]).unlink()
            approved.pop(name, None)
        return {"deleted": True}

    approved = {}
    summaries = {}
    cancel = threading.Event()

    def save(path, data):
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False))
        temp.replace(path)

    def fetch(folder, key):
        if not key.isalnum() or len(key) > 60:
            raise HTTPException(404)
        path = folder / (key + ".json")
        if not path.is_file():
            raise HTTPException(404)
        return json.loads(path.read_text())

    def verified(name, digest):
        try:
            return digest and digest == revision(name)
        except (OSError, KeyError):
            return False

    @app.post("/agents/{name}/verify")
    def preflight(name: str, request: Request):
        if name.startswith("agent:"):
            require(request)
        if name not in paths() and (name not in local or not name.startswith("agent:")):
            raise HTTPException(404)
        with lock:
            if state["busy"]:
                raise HTTPException(409, "请等待当前任务完成。")
            approved.pop(name, None)
            state.update(busy=True, total=2, done=0)
        try:
            digest = revision(name)
            for i, (wolf, village) in enumerate([(name, "v6"), ("v6", name)]):
                job = {
                    "seed": 105,
                    "players": 7,
                    "teams": {"wolf": wolf, "village": village},
                    "revisions": {name: digest},
                    "modules": paths(),
                }
                result = one_game(job, False, timeout=15)
                if result["issues"] or not result["actions"].get(name):
                    raise ValueError
                with lock:
                    state["done"] = i + 1
            if not verified(name, digest):
                raise ValueError
            with lock:
                approved[name] = digest
            return {"passed": True, "digest": digest, "games": 2}
        except subprocess.TimeoutExpired as exc:
            raise HTTPException(408, "Agent 验证超时，已终止测试进程。") from exc
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            raise HTTPException(422, "未通过换边试跑，请检查接口、合法动作和发言格式。") from exc
        finally:
            with lock:
                state["busy"] = False

    @app.get("/arena")
    def status():
        with lock:
            history = []
            for path in sorted(folder.glob("*.json"), reverse=True)[:50]:
                try:
                    stamp = path.stat().st_mtime_ns
                    if path not in summaries or stamp != summaries[path][0]:
                        data = json.loads(path.read_text())
                        summaries[path] = (
                            stamp,
                            {
                                "id": path.stem,
                                "time": data["time"],
                                "name": data["task"]["scenario"]["name"],
                                "count": len(data["games"]),
                                "model_scores": data.get("rows", [])
                                if data.get("execution") == "cloud"
                                and data["task"].get("cloud")
                                and len(data["games"]) == data["total"]
                                and data.get("eligible")
                                else [],
                                "total": data["total"],
                                "version": data.get("version", 1),
                            },
                        )
                    history.append(summaries[path][1])
                except (OSError, ValueError, KeyError, TypeError):
                    continue
            return {
                "busy": state["busy"],
                "active": state.get("arena"),
                "stopping": cancel.is_set(),
                "error": state.get("arena_error"),
                "history": history,
                "local": local + list(paths()),
                "verified": [n for n, digest in approved.items() if verified(n, digest)],
                "cloud": cloud,
                "scenarios": [dict(id=p.stem, **json.loads(p.read_text())) for p in sorted(profiles.glob("*.json"))],
            }

    @app.get("/arena/{key}")
    def read(key: str):
        return fetch(folder, key)

    @app.post("/scenarios")
    def store(s: Scenario):
        schedule(Tournament(scenario=s, names=BOTS))
        key = uuid4().hex
        save(profiles / (key + ".json"), s.model_dump())
        return {"id": key}

    @app.delete("/scenarios/{key}")
    def remove(key: str):
        fetch(profiles, key)
        (profiles / (key + ".json")).unlink(missing_ok=True)
        return {"deleted": True}

    def execute(task, jobs, key):
        path = folder / (key + ".json")
        games = []
        data = {
            "version": 2,
            "revisions": jobs[0].get("revisions", {}),
            "execution": "wasm"
            if any(n.startswith("wasm:") for n in task.names)
            else "local"
            if not task.cloud
            else "cloud",
            "task": task.model_dump(),
            "time": datetime.now().strftime("%m-%d %H:%M"),
            "games": games,
            "total": len(jobs),
        }
        used = 0
        try:
            with runner(len(jobs) > 2 and set(task.names) <= set(BOTS) and os.name == "posix") as run_job:
                for job in jobs:
                    if cancel.is_set():
                        break
                    if task.cloud:
                        job["remaining"] = task.token_limit - used
                    result = (
                        run_job(job, task.cloud)
                        if not task.cloud or job["remaining"] > 0
                        else {"stopped": "budget", "tokens": 0}
                    )
                    if result.get("stopped"):
                        reason = {
                            "budget": "已达到用量阈值",
                            "identity": "响应模型标识不符",
                            "usage": "缺少有效用量回执",
                            "provider": "模型调用失败",
                        }.get(result["stopped"], "任务异常")
                        with lock:
                            state["arena_error"] = (
                                f"{reason}，本次已记录 {used + result['tokens']} tokens。中断场次不计分。"
                            )
                        break
                    if task.cloud:
                        used += sum(r["tokens"] for r in result["receipts"].values())
                        data["tokens"] = used
                    games.append(result)
                    save(path, {**data, **leaderboard(task, games)})
                    with lock:
                        state["done"] = len(games)
                    if task.cloud and result["issues"]:
                        with lock:
                            state["arena_error"] = "云端动作未通过校验，已停止后续对局以控制费用。"
                        break
        except Exception:
            with lock:
                state["arena_error"] = "对局中断。已保留完成的场次，请检查参赛方配置。"
        finally:
            with lock:
                state.update(busy=False, arena=None)

    @app.post("/arena/{key}/stop")
    def stop(key: str, request: Request):
        with lock:
            if state.get("arena") != key:
                raise HTTPException(409, "任务已结束。")
            if state.get("privileged"):
                require(request)
            cancel.set()
        return {"stopping": True}

    @app.post("/arena", status_code=202)
    def start(task: Tournament, request: Request):
        plugins = [n for n in task.names if n.startswith(("agent:", "wasm:"))]
        jobs = schedule(task)
        if not set(task.names) <= set(cloud if task.cloud else local + list(paths())):
            raise HTTPException(422, "参赛方不可用，演练与云端模型分开运行。")
        privileged = task.cloud or any(n.startswith("agent:") for n in plugins)
        if privileged:
            require(request)
        if task.cloud and len(jobs) > 6:
            raise HTTPException(422, "单次云端任务最多 6 局。")
        key = datetime.now().strftime("%Y%m%d%H%M%S%f") + uuid4().hex[:8]
        with lock:
            if state["busy"]:
                raise HTTPException(409, "请等待当前任务完成。")
            for n in plugins:
                if not verified(n, approved.get(n)):
                    raise HTTPException(409, "请先验证 Agent 当前版本。")
            selected = {k: v for k, v in paths().items() if k in plugins}
            for job in jobs:
                job["modules"] = selected
                job["revisions"] = {n: approved[n] for n in plugins}
            cancel.clear()
            state.update(busy=True, done=0, total=len(jobs), arena=key, arena_error=None, privileged=privileged)
        threading.Thread(target=execute, args=(task, jobs, key), daemon=False).start()
        return {"id": key}
