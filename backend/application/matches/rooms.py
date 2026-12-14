"""Room-level commands share the same durable job and projection as the match API."""

from backend.application.matches.repository import MatchJobRepository
from backend.application.matches.setup import prepare_room
from backend.core.errors import ServiceError
from backend.core.telemetry import emit
from backend.infrastructure.persistence.match_feed import MatchFeedRepository
from backend.protocols import RoomManager

catalog = RoomManager()
jobs = MatchJobRepository()
feed = MatchFeedRepository()


def require_room(room_id):
    try:
        return catalog.get_room(room_id)
    except KeyError:
        raise ServiceError(404, "room_not_found", "Room not found") from None


def start(room_id: str, *, moderator: bool) -> dict:
    room = require_room(room_id)
    if room.human_seat is not None:
        raise ServiceError(501, "unsupported_seat", "Human matches are temporarily disabled")
    mid = room.current_game_id or prepare_room(room_id, moderator=False)["id"]
    try:
        job = jobs.enqueue(game_id=mid, room_id=room_id)
    except KeyError:
        raise ServiceError(409, "job_missing", "Prepared match job is unavailable") from None
    emit("match.start_requested", match_id=mid, job_id=job.get("id"), status=job["status"])
    snapshot = feed.latest_snapshot(mid, moderator=moderator)
    if snapshot is None:
        raise ServiceError(409, "projection_missing", "Prepared match snapshot is unavailable")
    return {
        "match_id": mid,
        "room_id": room_id,
        "status": job["status"],
        "seq": snapshot.get("seq", 0),
        "snapshot": snapshot,
    }


def control(room_id: str, *, paused: bool) -> dict:
    room = require_room(room_id)
    if not room.current_game_id:
        raise ServiceError(409, "no_match", "No running game")
    state = "paused" if paused else "running"
    try:
        jobs.set_control_state(room.current_game_id, state)
    except (KeyError, RuntimeError):
        raise ServiceError(409, "invalid_state", "Match cannot change state") from None
    return {"room_id": room_id, "paused": paused, "status": state}
