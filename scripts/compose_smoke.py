"""Run one isolated fake match through the local Compose gateway.

Only the opt-in exercise stack is accepted. Only --recreate-ci invokes Docker. Use --grafana-port with the monitoring overlay.
Use --restart-check to keep the current visitor in memory between checks.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

import httpx


def local_client(port: int) -> httpx.Client:
    return httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=30)


def require(condition, detail: str):
    if not condition:
        raise RuntimeError(detail)


def create_match(client: httpx.Client) -> str:
    """Race repeated prepare/start requests, as happens after a lost response."""
    room = client.post("/api/rooms", json={"name": "compose-smoke", "seed": 23, "player_count": 9}).raise_for_status()
    room_id = str(UUID(room.json()["id"]))

    def race(action: str, field: str) -> set[str]:
        def request(_):
            return client.post(f"/api/rooms/{room_id}/{action}").raise_for_status().json()[field]

        with ThreadPoolExecutor(4) as pool:
            return set(pool.map(request, range(4)))

    ids = race("prepare", "id")
    require(len(ids) == 1 and ids == race("start", "match_id"), "Parallel starts disagreed about the match")
    return room_id


def stream(client: httpx.Client, mid: str, cursor: int = 0, limit: int = 0) -> list[int]:
    ids = []
    deadline = time.monotonic() + 120
    with client.stream("GET", f"/api/matches/{mid}/stream?table=true", headers={"Last-Event-ID": str(cursor)}) as r:
        r.raise_for_status()
        require("text/event-stream" in r.headers.get("content-type", ""), "Gateway returned a non-SSE response")
        for line in r.iter_lines():
            require(time.monotonic() < deadline, "Match worker did not finish in time")
            if line.startswith("id: "):
                ids.append(int(line[4:]))
            elif line.startswith("data: "):
                state = json.loads(line[6:])
                require(state["id"] == mid and state["seq"] == ids[-1], "Mismatched board projection")
                if limit and len(ids) == limit:
                    return ids
            elif line == "event: complete":
                return ids
            elif line == "event: failed":
                raise RuntimeError("Match worker reported failure")
    raise RuntimeError("SSE ended without a terminal event")


def verify_match(client: httpx.Client, room: str) -> str:
    jobs = client.get(f"/api/rooms/{room}/games").raise_for_status().json()
    require(len(jobs) == 1, "Expected one job for the room")
    mid = str(UUID(jobs[0]["match_id"]))
    print(f"room={room} match={mid}", flush=True)
    prefix = stream(client, mid, limit=5)
    require(len(prefix) == 5, "Not enough snapshots to simulate a reconnect")
    ids = prefix + stream(client, mid, cursor=prefix[-1])
    state = client.get(f"/api/v1/matches/{mid}").raise_for_status().json()
    require(state["status"] == "completed" and state["snapshot"]["winner"], "Match has no committed outcome")
    require(ids == list(range(1, state["latest_seq"] + 1)), "SSE did not resume in order")
    print(f"snapshots={len(ids)} final_cursor={ids[-1]} attempts={state['attempts']}", flush=True)

    for _ in range(120):
        data = client.get(f"/api/v1/matches/{mid}/analysis").raise_for_status().json()
        status = data["job"]["status"]
        require(status != "failed", "Analysis failed")
        if status == "completed":
            require(data["trace_gaps"] == 0, "Decision trace has gaps")
            require(data["evaluated_decision_count"] == data["decision_count"] > 0, "Missing decision scores")
            report = client.get(f"/api/games/{mid}/reviews/html").raise_for_status()
            require("text/html" in report.headers["content-type"], "Missing HTML review")
            print(f"scores={data['evaluated_decision_count']} trace_gaps=0 learning={data['learning_status']}")
            return mid
        time.sleep(1)
    raise TimeoutError("Analysis worker did not finish in time")


def verify_monitoring(port: int, mid: str, expected_apis: int):
    expected = {"match.start_requested", "match.completed", "analysis.completed", "kafka.delivery"}
    with local_client(port) as grafana:
        for _ in range(40):
            try:
                metrics = (
                    grafana.get(
                        "/api/datasources/proxy/uid/ww-prom/api/v1/query",
                        params={"query": 'sum(werewolf_collector_up * on(instance) up{job="werewolf"})'},
                    )
                    .raise_for_status()
                    .json()["data"]["result"]
                )
                logs = (
                    grafana.get(
                        "/api/datasources/proxy/uid/ww-loki/loki/api/v1/query_range",
                        params={"query": f'{{service="werewolf"}} |= "{mid}"', "since": "1h"},
                    )
                    .raise_for_status()
                    .json()["data"]["result"]
                )
            except (httpx.TransportError, httpx.HTTPStatusError):
                time.sleep(2)
                continue
            events = [json.loads(line) for group in logs for _, line in group["values"]]
            names = {item["event"] for item in events if item.get("match_id") == mid}
            delivered = {
                item["event_id"]
                for item in events
                if item.get("match_id") == mid and item["event"] == "kafka.delivery" and item["status"] == "published"
            }
            if metrics and float(metrics[0]["value"][1]) == expected_apis and expected <= names and len(delivered) == 2:
                print(f"collectors={metrics[0]['value'][1]} broker_acks=2 stages={sorted(names)}")
                return
            time.sleep(2)
    raise TimeoutError("Grafana did not observe all requested collectors, lifecycle events and broker ACKs")


def recreate_ci(port: int) -> None:
    """Only recreate a separately named, local, disposable CI stack. Never remove its volumes."""
    project = os.getenv("COMPOSE_PROJECT_NAME", "")
    require(
        project.startswith("wolfci") and os.getenv("COMPOSE_FILE") == "docker-compose.yml:docker-compose.exercise.yml",
        "Use a dedicated CI exercise project",
    )
    compose = ["docker-compose"] if shutil.which("docker-compose") else ["docker", "compose"]
    address = subprocess.run(
        [*compose, "port", "nginx", "80"], capture_output=True, text=True, check=True, timeout=20
    ).stdout.strip()
    require(address == f"127.0.0.1:{port}", "CI gateway port does not match this project")
    subprocess.run([*compose, "down"], check=True, timeout=150)
    subprocess.run(
        [
            *compose,
            "up",
            "-d",
            "--no-build",
            "--pull",
            "never",
            "--wait",
            "--wait-timeout",
            "240",
            "--scale",
            "backend=2",
            "--scale",
            "match-worker=2",
        ],
        check=True,
        timeout=270,
    )


def recovery_proof(client: httpx.Client, mid: str) -> tuple:
    """Capture the exact result, cursor and score rows in memory. Keep the visitor cookie private."""
    path = f"/api/v1/matches/{mid}"
    state = client.get(path).raise_for_status().json()
    scores = client.get(path + "/decision-evaluations", params={"limit": 500}).raise_for_status().json()
    require(0 < len(scores) < 500, "Missing or truncated evaluation sample")
    return state["snapshot"], state["latest_seq"], sorted(scores, key=lambda row: row["id"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=80)
    recovery = parser.add_mutually_exclusive_group()
    recovery.add_argument("--recreate-ci", action="store_true", help="Recreate the dedicated wolfci exercise stack")
    recovery.add_argument("--restart-check", action="store_true", help="Repeat the read path after a manual restart")
    parser.add_argument("--grafana-port", type=int)
    parser.add_argument("--expected-apis", type=int, default=1)
    args = parser.parse_args()
    with local_client(args.port) as client:
        client.get("/").raise_for_status()
        payload = client.get("/api/v1/system/capabilities").raise_for_status().json()
        health = client.get("/api/health").raise_for_status().json()
        require(
            payload["environment"] == "test" and health["checks"]["llm_provider"] == "fake",
            "Use the isolated docker-compose.exercise.yml stack",
        )
        require(health["checks"]["database"] == health["checks"]["redis"] == "ok", "Database or Redis unavailable")
        room = create_match(client)
        mid = verify_match(client, room)
        if args.restart_check or args.recreate_ci:
            before = recovery_proof(client, mid)
            if args.recreate_ci:
                recreate_ci(args.port)
            else:
                input("Restart the exercise stack with its volumes intact, then press Enter to verify recovery. ")
            require(verify_match(client, room) == mid, "Unexpected match after restart")
            require(recovery_proof(client, mid) == before, "Snapshot or scores changed after restart")
            with local_client(args.port) as stranger:
                require(stranger.get(f"/api/v1/matches/{mid}").status_code == 404, "Visitor isolation lost")
            print("Restart verified: same visitor, snapshot, cursor, scores and isolation")
    if args.grafana_port:
        verify_monitoring(args.grafana_port, mid, args.expected_apis)


if __name__ == "__main__":
    main()
