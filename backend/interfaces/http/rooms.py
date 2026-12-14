from __future__ import annotations

from typing import Any
from typing import Dict
from typing import Optional

from fastapi import APIRouter
from fastapi import Body
from fastapi import HTTPException

from backend.application.matches.rooms import catalog as _rooms
from backend.application.matches.rooms import control
from backend.application.matches.rooms import feed
from backend.application.matches.rooms import jobs as _match_jobs
from backend.application.matches.rooms import require_room
from backend.application.matches.rooms import start
from backend.application.matches.setup import prepare_room
from backend.application.matches.timeline import model_table
from backend.core.config import simulation_mode
from backend.interfaces.http.ownership import PlayerActor
from backend.protocols import RoomCreateRequest

router = APIRouter(tags=["rooms"])


def _sanitize_room_llm_config(raw: Any) -> Optional[Dict[str, str]]:
    if not isinstance(raw, dict):
        return None
    config: Dict[str, str] = {}
    for source_key, target_key in (
        ("provider", "provider"),
        ("model", "model"),
        ("base_url", "base_url"),
    ):
        value = raw.get(source_key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            config[target_key] = text.rstrip("/") if target_key == "base_url" else text
    return config or None


def _payload_int(payload: Dict[str, Any], key: str, fallback: int) -> int:
    value = payload.get(key, fallback)
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


def _payload_optional_int(payload: Dict[str, Any], key: str, fallback: Optional[int]) -> Optional[int]:
    if key not in payload or payload.get(key) in (None, ""):
        return fallback
    try:
        return int(payload[key])
    except (TypeError, ValueError):
        return fallback


@router.post("/api/rooms")
def create_room(
    actor: PlayerActor,
    name: str = "Demo Room",
    seed: int = 7,
    player_count: int = 10,
    agent_type: str = "llm",
    human_seat: Optional[int] = None,
    rule_pack_id: str = "wolfcha-default",
    payload: Optional[Dict[str, Any]] = Body(default=None),
):
    body = payload or {}
    name = str(body.get("name", name))
    seed = _payload_int(body, "seed", seed)
    player_count = _payload_int(body, "player_count", player_count)
    agent_type = str(body.get("agent_type", agent_type))
    if agent_type.strip().lower() not in {"llm", "cognitive"}:
        raise HTTPException(status_code=400, detail="Only LLM-backed AI rooms are supported")
    human_seat = _payload_optional_int(body, "human_seat", human_seat)
    if human_seat is not None:
        raise HTTPException(status_code=501, detail="Human matches are temporarily disabled; use an AI-only room")
    rule_pack_id = str(body.get("rule_pack_id", rule_pack_id))
    llm_config = None if simulation_mode() else _sanitize_room_llm_config(body.get("llm_config"))
    request = RoomCreateRequest(
        name=name,
        seed=seed,
        player_count=player_count,
        agent_type=agent_type,
        human_seat=human_seat,
        rule_pack_id=rule_pack_id,
        llm_config=llm_config,
    )
    room = _rooms.create_room(request, owner_id=actor.actor_id)
    return room.to_dict()


@router.get("/api/rooms")
def list_rooms(actor: PlayerActor):
    return _rooms.list_rooms(owner_id=actor.actor_id)


@router.get("/api/rooms/{room_id}")
def get_room(room_id: str):
    return require_room(room_id).to_dict()


@router.get("/api/rooms/{room_id}/games")
def list_room_games(room_id: str):
    require_room(room_id)
    return _match_jobs.list_for_room(room_id)


@router.get("/api/rooms/{room_id}/snapshot")
def get_room_snapshot(room_id: str, show_private: bool = False, table: bool = False):
    room = require_room(room_id)
    snapshot = feed.latest_snapshot(room.current_game_id, moderator=show_private) if room.current_game_id else None
    if snapshot is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return model_table(snapshot) if table else snapshot


@router.post("/api/rooms/{room_id}/games")
def create_room_game(room_id: str, show_private: bool = False):
    del show_private
    raise HTTPException(
        status_code=410,
        detail="Synchronous room execution was removed; use /prepare followed by /start.",
    )


@router.post("/api/rooms/{room_id}/prepare")
def prepare_room_game(room_id: str, show_private: bool = False):
    """Create and persist a match shell without advancing beyond setup.

    Starting the match is a separate REST command. Clients consume ordered,
    persisted projections through SSE. Repeated calls return the active match.
    """
    try:
        return prepare_room(room_id, moderator=show_private)
    except KeyError:
        raise HTTPException(status_code=404, detail="Room not found")


@router.post("/api/rooms/{room_id}/start")
def start_or_resume_room_game(room_id: str, show_private: bool = False, table: bool = False):
    result = start(room_id, moderator=show_private)
    if table:
        result["snapshot"] = model_table(result["snapshot"])
    return result


@router.post("/api/rooms/{room_id}/action")
def submit_room_action(room_id: str, payload: Dict[str, Any], show_private: bool = False):
    del payload, show_private
    try:
        _rooms.get_room(room_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Room not found")
    raise HTTPException(status_code=501, detail="Human matches are temporarily disabled")


@router.post("/api/rooms/{room_id}/pause")
def pause_room_game(room_id: str):
    return control(room_id, paused=True)


@router.post("/api/rooms/{room_id}/resume")
def resume_room_game(room_id: str):
    return control(room_id, paused=False)


@router.get("/api/rooms/{room_id}/control-status")
def room_control_status(room_id: str):
    try:
        room = _rooms.get_room(room_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Room not found")
    job = _match_jobs.get_by_game_id(room.current_game_id) if room.current_game_id else None
    return {
        "room_id": room_id,
        "status": job["status"] if job else room.status,
        "paused": bool(job and job["control_state"] == "paused"),
        "running": bool(job and job["status"] in {"queued", "running"}),
    }


@router.get("/api/matches/{match_id}")
def get_match_execution(match_id: str):
    job = _match_jobs.get_by_game_id(match_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Match execution not found")
    return job
