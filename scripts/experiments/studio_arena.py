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
from math import comb
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from fastapi import Request
from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

from scripts.experiments import studio_responses
from scripts.experiments.studio_plugin import fingerprint
from scripts.experiments.studio_plugin import registry

BOTS = ["v6", "v7"]


class Scenario(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=40)
    players: Literal[7, 9, 12]
    seeds: list[int] = Field(min_length=1, max_length=10)
    weights: list[int] = Field(default_factory=lambda: [0, 0, 0, 100], min_length=4, max_length=4)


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


def prior_probe(root, names, before):
    """Freeze the first matching conflict probe before game one, never pick by score."""
    from scripts.experiments.benchmark_studio import report

    if len(names) != 2:
        return None
    for path in sorted(root.glob("*.json")):
        if not re.fullmatch(r"\d{20}[a-f0-9]{8}", path.stem) or path.stem[:20] >= before[:20]:
            continue
        try:
            records = json.loads(path.read_text())["records"]
            if (
                sorted(r["model"] for r in records) != sorted(names)
                or records[0]["provider"] != "siliconflow"
                or records[0]["conditions"]["version"] != 2
            ):
                continue
            checked = report(records)
        except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError):
            continue
        a, b = checked["records"]
        picks = {}
        if all(r["score"]["answered"] == len(checked["cases"]) for r in (a, b)):
            for metric, x, y in (
                ("belief", a["score"]["probability_mse"], b["score"]["probability_mse"]),
                ("update", a["changes"]["delta_mae"], b["changes"]["delta_mae"]),
                ("vote", a["score"]["loss_pp"], b["score"]["loss_pp"]),
            ):
                if abs(x - y) > 1e-10:
                    picks[metric] = a["model"] if x < y else b["model"]
        return {"run": path.stem, "pairs": a["conditions"]["pairs"], "picks": picks}
    return None


def verified_game(game):
    from scripts.experiments.track_b_model_pair import cloud_unverified

    return all(
        (receipt := game.get("receipts", {}).get(name))
        and receipt.get("completed", 0) > 0
        and "missing_receipts" in receipt
        and (
            not name.startswith(studio_responses.PREFIX)
            or (
                receipt.get("model") == name.removeprefix(studio_responses.PREFIX)
                and receipt.get("completed") == game.get("decisions", {}).get(name)
                and receipt.get("tokens", 0) > 0
            )
        )
        and not cloud_unverified(receipt, 0)
        for name in game["teams"].values()
    )


def model_series(archives):
    """Freeze the first ten scheduled seeds per protocol, without choosing by result."""

    groups = {}
    for data in archives:
        if data.get("execution") != "cloud" or data.get("protocol") != "mirror-v1" or data.get("version") != 2:
            continue
        task = Tournament.model_validate(data["task"])
        if not task.cloud:
            continue
        expected = schedule(task)
        scenario = task.scenario
        key = (scenario.name, scenario.players, tuple(task.names), task.token_limit)
        selected, stats = groups.setdefault(key, ({}, {"duplicates": 0, "extra": 0, "probe": data.get("probe")}))
        size = len(expected) // len(scenario.seeds)
        for i, seed in enumerate(scenario.seeds):
            if seed in selected:
                stats["duplicates"] += 1
                continue
            if len(selected) == 10:
                stats["extra"] += 1
                continue
            games = data["games"][i * size : (i + 1) * size]
            valid = len(data["games"]) == data["total"] == len(expected)
            selected[seed] = games if valid else []
    result = []
    for (name, players, names, limit), (selected, stats) in groups.items():
        valid = [seed for seed, games in selected.items() if games]
        scenario = Scenario(name=name, players=players, seeds=valid or list(selected))
        task = Tournament(scenario=scenario, names=list(names), cloud=True, token_limit=limit)
        report = leaderboard(task, [g for games in selected.values() for g in games])
        if stats["probe"] and report["skills"] and len(names) == 2 and report["evidence"]["seeds"] == 10:
            pair = report["evidence"]["pairs"][0]
            audit = {}
            for metric, pick in stats["probe"]["picks"].items():
                left = pick == pair["left"]
                audit[metric] = {
                    "pick": pick,
                    "wins": pair["wins" if left else "losses"],
                    "losses": pair["losses" if left else "wins"],
                    "ties": pair["ties"],
                }
            report["skills"]["probe"] = {
                "pairs": stats["probe"]["pairs"],
                "results": audit,
                "run": stats["probe"]["run"],
            }
        result.append(dict(name=name, players=players, limit=limit, seeds=list(selected), **stats, **report))
    return result


def match_ratings(names, accepted, size):
    """One Elo result per mirror pair. Freeze ratings across each round robin."""
    ratings = dict.fromkeys(names, 1500.0)
    for start in range(0, len(accepted), size):
        change = dict.fromkeys(names, 0.0)
        for i in range(start, start + size, 2):
            first, second = accepted[i : i + 2]
            a, b = first["teams"]["wolf"], first["teams"]["village"]
            actual = ((first["winner"] == "wolf") + (second["winner"] == "village")) / 2
            expected = 1 / (1 + 10 ** ((ratings[b] - ratings[a]) / 400))
            delta = 32 * (actual - expected)
            change[a] += delta
            change[b] -= delta
        for name in names:
            ratings[name] += change[name]
    return {name: round(value, 1) if accepted else None for name, value in ratings.items()}


def paired_evidence(rows, accepted, size, planned):
    """Compare head-to-head sweeps, conditional on non-split seeds."""
    seeds = len(accepted) // size
    comparisons = comb(len(rows), 2)
    ranked = seeds >= 10 and len(accepted) == planned
    pairs = []
    for a, b in combinations(rows, 2):
        left, right = a["name"], b["name"]
        wins = losses = wolf_sweeps = village_sweeps = 0
        for i in range(0, len(accepted), 2):
            first, second = accepted[i : i + 2]
            if set(first["teams"].values()) != {left, right}:
                continue
            if first["winner"] == second["winner"]:
                wolf_sweeps += first["winner"] == "wolf"
                village_sweeps += first["winner"] == "village"
            elif first["teams"][first["winner"]] == left:
                wins += 1
            else:
                losses += 1
        n = wins + losses
        tail = sum(comb(n, k) for k in range(min(wins, losses) + 1))
        adjusted = min(1.0, 2 * comparisons * tail / 2**n)
        consistent = (
            a["score"] is not None
            and b["score"] is not None
            and a["score"] > b["score"]
            and wins > losses
            and adjusted < 0.05
        )
        ranked = ranked and consistent
        pairs.append(
            {
                "left": left,
                "right": right,
                "wolf_sweeps": wolf_sweeps,
                "village_sweeps": village_sweeps,
                "wins": wins,
                "ties": seeds - n,
                "losses": losses,
                "adjusted_p": adjusted,
            }
        )
    return {"seeds": seeds, "ranked": ranked, "pairs": pairs}


def leaderboard(task, games):
    # Every competitor gets the same seeds and both roles against all peers.
    size = len(task.names) * (len(task.names) - 1)
    expected = schedule(task)
    accepted = []
    deal_starts = []
    for i in range(0, len(games), size):
        block = games[i : i + size]
        if (
            i + size <= len(expected)
            and len(block) == size
            and all(
                not g["issues"]
                and (not task.cloud or verified_game(g))
                and g["lineup"] == block[0]["lineup"]
                and g["seed"] == expected[i + j]["seed"]
                and g["teams"] == expected[i + j]["teams"]
                and g["winner"] in g["teams"]
                for j, g in enumerate(block)
            )
        ):
            accepted.extend(block)
            deal_starts.append(i)
    ratings = match_ratings(task.names, accepted, size)
    rows = []
    for name in task.names:
        played = sum(name in g["teams"].values() for g in accepted)
        won = [g for g in accepted if g["teams"][g["winner"]] == name]
        wins = len(won)
        wolf_wins = sum(g["winner"] == "wolf" for g in won)
        rows.append(
            {
                "name": name,
                "elo": ratings[name],
                "score": wins if played else None,
                "games": played,
                "wins": wins,
                "losses": played - wins,
                "wolf_wins": wolf_wins,
                "village_wins": wins - wolf_wins,
            }
        )
    rows.sort(key=lambda r: -r["score"] if r["score"] is not None else 1)
    from backend.eval.studio_skills import summarize

    # Replay diagnostics must never block settlement of valid game results.
    try:
        diagnostic_error = any(g.get("diagnostic_error") for g in accepted)
        skills = None if diagnostic_error else summarize(accepted, task.names)
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, ArithmeticError):
        skills = None
        diagnostic_error = True
    return {
        "diagnostic_error": diagnostic_error,
        "score_rule": "wins-v1",
        "rating_rule": "mirror-elo-v1",
        "deal_starts": deal_starts,
        "skills": skills,
        "eligible": len(accepted),
        "rows": rows,
        "evidence": paired_evidence(rows, accepted, size, len(expected)),
    }


_workers = threading.BoundedSemaphore(3)


def one_game(job, cloud, *, timeout=None):
    with _workers:
        return _isolated_game(job, cloud, timeout=timeout)


def _isolated_game(job, cloud, *, timeout=None):
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TMPDIR", "SYSTEMROOT") if k in os.environ}
    if cloud and job["teams"]["wolf"].startswith(studio_responses.PREFIX):
        env.update({key: os.environ[key] for key in studio_responses.ENV_KEYS})
    elif cloud:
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
    responses = [] if private else studio_responses.models()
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

    @app.get("/series")
    def series():
        def archives():
            paths = {p.stem for pattern in ("*.plan", "*.json") for p in folder.glob(pattern)}
            for stem in sorted(paths):
                path = folder / (stem + ".json")
                if path.exists():
                    yield json.loads(path.read_text())
                else:
                    try:
                        yield json.loads(path.with_suffix(".plan").read_text())
                    except FileNotFoundError:
                        yield json.loads(path.read_text())

        try:
            return model_series(archives())
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
            raise HTTPException(422, "存档不完整，无法复核系列成绩。") from exc

    def current_scores(data):
        if data.get("rating_rule") != "mirror-elo-v1" or data.get("execution") == "cloud":
            try:
                data.update(leaderboard(Tournament.model_validate(data["task"]), data["games"]))
            except (HTTPException, KeyError, ValueError, TypeError, IndexError, AttributeError):
                data.update(rows=[], eligible=0, evidence=None, skills=None, deal_starts=[])
        return data

    def lifecycle(data, key):
        status = data.get("status", "archived")
        if status == "running" and state.get("arena") != key:
            status = "interrupted"
        resumable = status in ("paused", "interrupted") and not data.get("inflight")
        return {"status": status, "resumable": resumable}

    @app.get("/arena")
    def status():
        with lock:
            history = []
            for path in sorted(folder.glob("*.json"), reverse=True)[:50]:
                try:
                    stamp = path.stat().st_mtime_ns
                    if path not in summaries or stamp != summaries[path][0]:
                        data = current_scores(json.loads(path.read_text()))
                        summaries[path] = (
                            stamp,
                            {
                                "id": path.stem,
                                "status": data.get("status", "archived"),
                                "inflight": data.get("inflight", False),
                                "eligible": data.get("eligible", 0),
                                "time": data["time"],
                                "name": data["task"]["scenario"]["name"],
                                "count": len(data["games"]),
                                "evidence": data.get("evidence") if data.get("execution") == "cloud" else None,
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
                    item = summaries[path][1]
                    history.append({**item, **lifecycle(item, path.stem)})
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
                "responses": responses,
                "scenarios": [dict(id=p.stem, **json.loads(p.read_text())) for p in sorted(profiles.glob("*.json"))],
            }

    @app.get("/arena/{key}")
    def read(key: str):
        data = current_scores(fetch(folder, key))
        return {**data, **lifecycle(data, key)}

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

    def execute(task, jobs, key, data):
        path = folder / (key + ".json")
        games = data["games"]

        def checkpoint(status, error=None):
            data.update(status=status, error=error)
            report = leaderboard(task, games)
            if status == "completed" and report["eligible"] != len(jobs):
                data["status"] = "partial"
            save(path, {**data, **report})
            with lock:
                state.update(done=len(games), arena_error=error)

        try:
            with runner(len(jobs) > 2 and set(task.names) <= set(BOTS) and os.name == "posix") as run_job:
                for job in jobs[len(games) :]:
                    if cancel.is_set():
                        checkpoint("paused")
                        return
                    if task.cloud:
                        job["remaining"] = task.token_limit - data["tokens"]
                        if job["remaining"] <= 0:
                            checkpoint("blocked", "已达到用量阈值，未启动下一局。")
                            return
                        data["inflight"] = True
                        checkpoint("running")
                    result = run_job(job, task.cloud)
                    if result.get("stopped"):
                        reason = {
                            "budget": "已达到用量阈值",
                            "identity": "响应模型标识不符",
                            "usage": "缺少有效用量回执",
                            "provider": "模型调用失败",
                            "invalid": "重试后仍未获得合法动作",
                        }.get(result["stopped"], "任务异常")
                        data["tokens"] += result.get("tokens", 0)
                        checkpoint("blocked", f"{reason}，本次已记录 {data['tokens']} tokens。中断场次不计分。")
                        return
                    if result["seed"] != job["seed"] or result["teams"] != job["teams"]:
                        checkpoint("blocked", "赛程与返回对局不一致，已停止。")
                        return
                    if task.cloud:
                        data["tokens"] += sum(r["tokens"] for r in result["receipts"].values())
                        if not verified_game(result):
                            result["issues"] = sorted(set(result["issues"]) | {"unverified"})
                        data["inflight"] = False
                    games.append(result)
                    if task.cloud and result["issues"]:
                        checkpoint("blocked", "云端动作未通过校验，已停止后续对局以控制费用。")
                        return
                    if len(games) == len(jobs):
                        checkpoint("completed")
                    else:
                        checkpoint("running")
        except Exception:
            message = "对局中断，已保留完成的场次。"
            if data.get("inflight"):
                message += "云端用量待核对，不重复调用。"
            try:
                checkpoint("interrupted", message)
            except Exception:
                with lock:
                    state["arena_error"] = "未能保存进度，请检查工作区。"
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
        return launch(task, request)

    @app.post("/arena/{key}/resume", status_code=202)
    def resume(key: str, request: Request):
        return launch(Tournament.model_validate(fetch(folder, key)["task"]), request, key)

    def launch(task, request, resume_key=None):
        plugins = [n for n in task.names if n.startswith(("agent:", "wasm:"))]
        jobs = schedule(task)
        allowed = responses if task.names[0].startswith(studio_responses.PREFIX) else cloud
        if not set(task.names) <= set(allowed if task.cloud else local + list(paths())):
            raise HTTPException(422, "参赛方不可用，演练与云端模型分开运行。")
        privileged = task.cloud or any(n.startswith("agent:") for n in plugins)
        if privileged:
            require(request)
        if task.cloud and len(jobs) > 6:
            raise HTTPException(422, "单次云端任务最多 6 局。")
        token = request.headers.get("Idempotency-Key")
        if token is not None and not re.fullmatch("[a-f0-9]{32}", token):
            raise HTTPException(422, "请求编号无效。")
        with lock:
            if token and not resume_key:
                previous = next(folder.glob("*" + token + ".json"), None)
                if previous:
                    if fetch(folder, previous.stem)["task"] != task.model_dump():
                        raise HTTPException(409, "同一请求编号不能更改赛程。")
                    return {"id": previous.stem}
            if state["busy"]:
                raise HTTPException(409, "请等待当前任务完成。")
            for n in plugins:
                if not verified(n, approved.get(n)):
                    raise HTTPException(409, "请先验证 Agent 当前版本。")
            revisions = {n: approved[n] for n in plugins}
            selected = {k: v for k, v in paths().items() if k in plugins}
            for job in jobs:
                job["modules"] = selected
                job["revisions"] = revisions
            key = resume_key or datetime.now().strftime("%Y%m%d%H%M%S%f") + (token or uuid4().hex[:8])
            path = folder / (key + ".json")
            if resume_key:
                data = fetch(folder, key)
                if (
                    not lifecycle(data, key)["resumable"]
                    or data["revisions"] != revisions
                    or data["total"] != len(jobs)
                ):
                    raise HTTPException(409, "此任务无法续跑，请检查进度和参赛版本。")
                if len(data["games"]) >= len(jobs) or any(
                    g["seed"] != jobs[i]["seed"] or g["teams"] != jobs[i]["teams"] for i, g in enumerate(data["games"])
                ):
                    raise HTTPException(409, "已保存的对局与计划不符。")
            else:
                data = {
                    "version": 2,
                    "protocol": "mirror-v1",
                    "revisions": revisions,
                    "execution": "cloud"
                    if task.cloud
                    else "wasm"
                    if any(n.startswith("wasm:") for n in plugins)
                    else "local",
                    "task": task.model_dump(),
                    "time": datetime.now().strftime("%m-%d %H:%M"),
                    "games": [],
                    "total": len(jobs),
                    "tokens": 0,
                    "inflight": False,
                }
                if task.cloud:
                    data["probe"] = prior_probe(root, task.names, key)
            data.update(status="running", error=None)
            save(path, {**data, **leaderboard(task, data["games"])})
            cancel.clear()
            state.update(
                busy=True, done=len(data["games"]), total=len(jobs), arena=key, arena_error=None, privileged=privileged
            )
            try:
                threading.Thread(target=execute, args=(task, jobs, key, data), daemon=False).start()
            except RuntimeError as exc:
                state.update(busy=False, arena=None)
                raise HTTPException(503, "任务未启动，请续跑。") from exc
        return {"id": key}
