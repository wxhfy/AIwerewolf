from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BROWSER = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def http_get(url: str) -> tuple[int, str]:
    with BROWSER.open(url, timeout=15) as response:
        return int(response.status), response.read().decode("utf-8")


def http_post(url: str, timeout: float = 90.0) -> tuple[int, str]:
    request = urllib.request.Request(url, method="POST")
    with BROWSER.open(request, timeout=timeout) as response:
        return int(response.status), response.read().decode("utf-8")


def wait_for_server(url: str, timeout_seconds: float = 15.0) -> None:
    deadline = time.time() + timeout_seconds
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            status, body = http_get(url)
            if status == 200 and "ok" in body:
                return
        except Exception as exc:  # pragma: no cover - integration polling
            last_error = exc
        time.sleep(0.25)
    raise RuntimeError(f"Server did not become healthy in time: {last_error}")


def assert_match_payload(data: dict) -> None:
    assert data["winner"] in {"village", "wolf"}
    assert data["phase"] == "GAME_END"
    assert len(data["players"]) == 7
    assert sum(1 for player in data["players"] if player["alive"]) >= 1
    assert any(event["type"] == "CHAT_MESSAGE" for event in data["events"])
    assert any(event["type"] == "VOTE_CAST" for event in data["events"])
    assert any(event["type"] == "GAME_END" for event in data["events"])
    assert data["daily_summaries"]
    assert data["daily_summary_facts"]


def run_room_match(base_url: str, room_id: str) -> dict:
    status, prepared_body = http_post(f"{base_url}/api/rooms/{room_id}/prepare?show_private=true")
    assert status == 200
    prepared = json.loads(prepared_body)
    assert prepared["phase"] == "SETUP"

    status, started_body = http_post(f"{base_url}/api/rooms/{room_id}/start?show_private=true")
    assert status == 200
    started = json.loads(started_body)
    match_id = started["match_id"]
    assert started["status"] in {"queued", "running"}

    deadline = time.time() + 90
    while time.time() < deadline:
        status, job_body = http_get(f"{base_url}/api/matches/{match_id}")
        assert status == 200
        job = json.loads(job_body)
        if job["status"] == "completed":
            break
        if job["status"] == "failed":
            raise AssertionError(job["last_error"])
        time.sleep(0.25)
    else:
        raise AssertionError(f"Match {match_id} did not complete")

    status, game_body = http_get(f"{base_url}/api/games/{match_id}?show_private=true")
    assert status == 200
    return json.loads(game_body)


def main() -> int:
    port = free_port()
    env = os.environ.copy()
    env["AIWEREWOLF_SKIP_DOTENV"] = "true"
    env["DATABASE_URL"] = ""
    env["AIWEREWOLF_SQLITE_PATH"] = str(Path(tempfile.gettempdir()) / f"aiwerewolf-e2e-{port}.sqlite")
    env["PYTHONPATH"] = str(ROOT)
    env["LLM_PROVIDER"] = "fake"
    env["_TEST_ALLOW_FAKE_LLM"] = "true"
    env["AIWEREWOLF_DEFAULT_AGENT_TYPE"] = "llm"
    env["MODEL_POOL"] = "fake:fake-llm"
    env["DOUBAO_MODEL_POOL"] = "fake:fake-llm"
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "backend.app:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    worker = subprocess.Popen(
        [sys.executable, "-m", "backend.workers.match_worker"],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )

    try:
        wait_for_server(f"http://127.0.0.1:{port}/api/health")

        status, root_body = http_get(f"http://127.0.0.1:{port}/")
        assert status == 200
        root_payload = json.loads(root_body)
        assert root_payload["message"] == "AI Werewolf backend is running."
        assert root_payload["ui"].startswith("http://localhost:")
        assert root_payload["docs"] == "/docs"

        status, room_body = http_post(
            f"http://127.0.0.1:{port}/api/rooms?name=SmokeRoom&seed=7&player_count=7&agent_type=llm"
        )
        assert status == 200
        room = json.loads(room_body)
        assert room["name"] == "SmokeRoom"
        assert room["agent_type"] == "llm"
        room_id = room["id"]

        status, fetched_room = http_get(f"http://127.0.0.1:{port}/api/rooms/{room_id}")
        assert status == 200
        assert json.loads(fetched_room)["id"] == room_id

        base_url = f"http://127.0.0.1:{port}"
        room_game_payload = run_room_match(base_url, room_id)
        assert_match_payload(room_game_payload)

        status, room_games_body = http_get(f"http://127.0.0.1:{port}/api/rooms/{room_id}/games")
        assert status == 200
        room_games = json.loads(room_games_body)
        assert len(room_games) == 1
        assert room_games[0]["match_id"] == room_game_payload["id"]

        status, room_snapshot_body = http_get(f"http://127.0.0.1:{port}/api/rooms/{room_id}/snapshot")
        assert status == 200
        room_snapshot = json.loads(room_snapshot_body)
        assert room_snapshot["id"] == room_game_payload["id"]

        for seed in (3, 7, 11):
            status, body = http_post(
                f"{base_url}/api/rooms?name=SmokeRoom{seed}&seed={seed}&player_count=7&agent_type=llm"
            )
            assert status == 200
            payload = run_room_match(base_url, json.loads(body)["id"])
            assert_match_payload(payload)

            game_id = payload["id"]
            status, game_body = http_get(f"http://127.0.0.1:{port}/api/games/{game_id}")
            assert status == 200
            loaded = json.loads(game_body)
            assert loaded["id"] == game_id
            assert_match_payload(loaded)

        status, listed_body = http_get(f"http://127.0.0.1:{port}/api/games")
        assert status == 200
        games = json.loads(listed_body)
        assert len(games) >= 3
        print("E2E smoke passed")
        return 0
    finally:
        worker.terminate()
        server.terminate()
        try:
            worker.wait(timeout=5)
        except subprocess.TimeoutExpired:
            worker.kill()
            worker.wait(timeout=5)
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
