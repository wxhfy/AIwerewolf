from __future__ import annotations

import os

from fastapi import APIRouter
from fastapi import HTTPException
from fastapi import Response
from sqlalchemy import inspect

from backend.application.commands.contracts import MatchCommandRequest
from backend.application.commands.contracts import MatchCommandResponse
from backend.application.commands.repository import MatchCommandRepository
from backend.application.matches.repository import MatchJobRepository
from backend.core.config import settings
from backend.core.config import simulation_mode
from backend.db.database import engine
from backend.infrastructure.messaging.match_notifications import match_notifications
from backend.infrastructure.persistence.match_feed import MatchFeedRepository
from backend.interfaces.http.ownership import PlayerActor

router = APIRouter(prefix="/api/v1")
match_jobs = MatchJobRepository()
match_feed = MatchFeedRepository()
commands = MatchCommandRepository()


@router.get("/me", tags=["player"])
def current_player(actor: PlayerActor) -> dict:
    return {"user_id": actor.actor_id, "kind": actor.actor_type}


@router.get("/health/live", tags=["health"])
def liveness() -> dict:
    return {"status": "ok", "service": settings.app_name, "version": settings.app_version}


@router.get("/health/ready", tags=["health"])
def readiness(response: Response) -> dict:
    checks: dict[str, str] = {}
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql("SELECT 1")
        checks["database"] = "ok"
    except Exception:
        checks["database"] = "error: unavailable"
    checks["redis"] = match_notifications.health()
    ready = checks["database"] == "ok"
    if not ready:
        response.status_code = 503
    return {"status": "ready" if ready else "not_ready", "ready": ready, "checks": checks}


@router.get("/system/capabilities", tags=["system"])
def capabilities() -> dict:
    tables = set(inspect(engine).get_table_names())
    return {
        "api_version": "v1",
        "environment": settings.environment,
        "transport": {"commands": "rest", "updates": "sse", "websocket": False},
        "execution": {
            "simulation": simulation_mode(),
            "local_preview": os.getenv("AIWEREWOLF_LOCAL_PREVIEW") == "1",
            "match_worker": True,
            "analysis_worker": True,
            "agent_runtime": "local_harness",
            "human_matches": False,
            "quick_tables": {"modes": ["play", "watch"], "human_seats": 1, "agent": "local"},
        },
        "persistence": {
            "games": "games" in tables,
            "rooms": "rooms" in tables,
            "match_jobs": "match_jobs" in tables,
            "match_commands": "match_commands" in tables,
            "match_checkpoints": "match_checkpoints" in tables,
            "agent_decision_jobs": "agent_decision_jobs" in tables,
            "decision_evaluations": "decision_evaluations" in tables,
            "post_game_analysis_jobs": "track_c_post_game_jobs" in tables,
            "strategy_knowledge": "strategy_knowledge_docs" in tables,
            "outbox": "outbox_events" in tables,
            "actor_memories": "actor_memories" in tables,
            "agent_harness_events": "agent_harness_events" in tables,
        },
        "auth_mode": settings.auth_mode,
    }


@router.get("/matches/{match_id}", tags=["matches"])
def get_match(match_id: str) -> dict:
    job = match_jobs.get_by_game_id(match_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Match not found")
    snapshot = match_feed.latest_snapshot(match_id)
    checkpoint = match_feed.checkpoint_summary(match_id)
    return {
        **job,
        "latest_seq": int((snapshot or {}).get("seq") or 0),
        "snapshot": snapshot,
        "checkpoint": checkpoint,
    }


@router.post(
    "/matches/{match_id}/commands",
    response_model=MatchCommandResponse,
    tags=["matches"],
)
def submit_match_command(
    match_id: str,
    request: MatchCommandRequest,
    actor: PlayerActor,
) -> dict:
    return commands.submit(match_id, request, actor.actor_id)


@router.post("/local-view", tags=["player"])
def open_local_view(payload: dict[str, str], actor: PlayerActor) -> dict:
    from backend.application.matches.local_room import accept_invite

    room_id = payload.get("room", "")
    if actor.actor_type != "guest" or not accept_invite(room_id, payload.get("ticket", ""), actor.actor_id):
        raise HTTPException(status_code=404, detail="Local view unavailable")
    return {"room": room_id}
