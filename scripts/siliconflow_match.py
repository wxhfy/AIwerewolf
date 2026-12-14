"""Run one local, fixed-model SiliconFlow spectator match and its review."""

from __future__ import annotations

import argparse
import getpass
import logging
import os
import random
import sys

import httpx

from scripts.view_local_room import open_room
from scripts.view_local_room import require_local_database

CONFIG = {
    "provider": "siliconflow",
    "base_url": "https://api.siliconflow.cn/v1",
    "model": "Qwen/Qwen2.5-7B-Instruct",
}


def prepare(players: int, seed: int) -> tuple[str, str]:
    from backend.application.matches.rooms import catalog
    from backend.application.matches.rooms import start
    from backend.protocols import RoomCreateRequest

    room = catalog.create_room(
        RoomCreateRequest(
            name="月隐村千问局",
            seed=seed,
            player_count=players,
            agent_type="llm",
            llm_config=CONFIG,
        )
    )
    result = start(room.id, moderator=False)
    return room.id, result["match_id"]


def configure() -> None:
    for key in ("_TEST_ALLOW_FAKE_LLM", "MODEL_POOL", "DOUBAO_MODEL_POOL"):
        os.environ.pop(key, None)
    os.environ.update(
        AIWEREWOLF_SKIP_DOTENV="true",
        LLM_PROVIDER=CONFIG["provider"],
        SILICONFLOW_BASE_URL=CONFIG["base_url"],
        SILICONFLOW_MODEL=CONFIG["model"],
        LLM_TIMEOUT_SECONDS="24",
        AGENT_CONTEXT_INPUT_TOKENS="14000",
        AGENT_DECISION_DEADLINE_MS="65000",
        LLM_MAX_CONCURRENT_REQUESTS="2",
        STRATEGY_EMBEDDING_PROVIDER="hashing",
        STRATEGY_RERANK_PROVIDER="off",
        AIWEREWOLF_STRICT_MODE="true",
        ALLOW_FALLBACK="false",
    )


def run_one(web: str, players: int, seed: int, open_browser: bool) -> None:
    require_local_database()
    from backend.application.analysis.service import PostGameAnalysisService
    from backend.db.database import init_db
    from backend.workers.match_worker import MatchWorker

    init_db()
    # A failed account check must not open a room that silently plays with fallback moves.
    with httpx.Client(timeout=30, trust_env=False) as client:
        probe = client.post(
            CONFIG["base_url"] + "/chat/completions",
            headers={"Authorization": "Bearer " + os.environ["SILICONFLOW_API_KEY"]},
            json={"model": CONFIG["model"], "messages": [{"role": "user", "content": "回复好"}], "max_tokens": 8},
        ).raise_for_status()
        if not probe.json()["choices"][0]["message"]["content"]:
            raise SystemExit("模型未返回文本，未创建房间。")

    room, game = prepare(players, seed)
    worker = MatchWorker()
    job = worker.repository.claim_game(game, worker.worker_id, lease_seconds=worker.lease_seconds)
    if job is None:
        raise SystemExit("未取得本局任务，请检查数据库路径是否与本机 API 一致、是否另有对局进程。")
    try:
        if job.payload.get("llm_config") != CONFIG or job.payload.get("room_id") != room:
            raise ValueError("Unexpected match configuration")
        url = f"{web}/room/{room}/play?mode=ai"
        print(f"观战  {url}", flush=True)
        if not open_browser:
            print(f"本机绑定  python -m scripts.view_local_room {room} --port {web.rsplit(':', 1)[1]}", flush=True)
        if open_browser:
            key = os.environ.pop("SILICONFLOW_API_KEY")
            try:
                open_room(web, room)
            finally:
                os.environ["SILICONFLOW_API_KEY"] = key
        state = worker.executor.execute(job)
    except (Exception, KeyboardInterrupt, SystemExit) as exc:
        worker.repository.fail(
            job.id,
            worker.worker_id,
            type(exc).__name__,
            attempt=job.attempts,
            retryable=not isinstance(exc, (KeyboardInterrupt, SystemExit, ValueError)),
        )
        raise
    print(f"第 {state.day} 天结束，正在生成复盘，可能需要几分钟。", flush=True)
    print(f"复盘  {web}/games/{game}/report", flush=True)
    PostGameAnalysisService().execute(game)
    from backend.infrastructure.persistence.history import get_review_reports

    status = get_review_reports(game) or {}
    if not status.get("html_report") and not status.get("markdown"):
        raise SystemExit("对局已结束，复盘尚未就绪。请稍后刷新复盘页面。")
    print("复盘已通过质量检查。" if status.get("publish_allowed") else "复盘仅供参考，未通过发布检查。")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=3001)
    parser.add_argument("--players", type=int, choices=range(7, 13), default=9)
    parser.add_argument("--seed", type=int, default=random.randrange(1000000))
    parser.add_argument("--no-open", action="store_true")
    args = parser.parse_args()
    configure()
    print(f"单局模型  {CONFIG['model']}  ·  请先核对 https://www.siliconflow.cn/pricing", flush=True)
    if not os.getenv("SILICONFLOW_API_KEY"):
        if not sys.stdin.isatty():
            raise SystemExit("请在交互终端中运行，或仅为此进程设置 SILICONFLOW_API_KEY。")
        key = getpass.getpass("硅基流动 API Key（不回显，仅本局使用） ").strip()
        if not key:
            raise SystemExit("未输入密钥，已取消。")
        os.environ["SILICONFLOW_API_KEY"] = key
    # The local launcher prints status only. Do not persist headers or provider error bodies.
    logging.disable(logging.CRITICAL)
    try:
        run_one(f"http://127.0.0.1:{args.port}", args.players, args.seed, not args.no_open)
    except httpx.HTTPStatusError as exc:
        raise SystemExit(f"请求失败  {exc.request.url.host}  HTTP {exc.response.status_code}") from None
    except Exception as exc:
        raise SystemExit(f"本局未完成，错误类型 {type(exc).__name__}。请检查服务与模型可用性。") from None
    finally:
        os.environ.pop("SILICONFLOW_API_KEY", None)


if __name__ == "__main__":
    main()
