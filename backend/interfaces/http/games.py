from __future__ import annotations

import json
from typing import Optional

from fastapi import APIRouter
from fastapi import HTTPException
from fastapi.responses import Response

from backend.interfaces.http.ownership import PlayerActor

router = APIRouter(tags=["games"])


@router.post("/api/games")
def create_game(
    seed: int = 7,
    show_private: bool = False,
    agent_type: str = "llm",
    human_seat: Optional[int] = None,
    player_count: int = 10,
    rule_pack_id: str = "wolfcha-default",
):
    del seed, show_private, agent_type, human_seat, player_count, rule_pack_id
    raise HTTPException(
        status_code=410,
        detail="Synchronous game execution was removed; create a room, prepare it, then start the AI match.",
    )


@router.get("/api/games/{game_id}")
def get_game(game_id: str, show_private: bool = False):
    from backend.infrastructure.persistence.match_feed import MatchFeedRepository

    snapshot = MatchFeedRepository().latest_snapshot(game_id, moderator=show_private)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="Game not found")
    return snapshot


@router.get("/api/games")
def list_games(actor: PlayerActor):
    from backend.infrastructure.persistence.history import list_games as db_list_games

    return db_list_games(limit=200, owner_id=actor.actor_id)


@router.get("/api/history")
def game_history(actor: PlayerActor, limit: int = 20):
    """Return recent game history from the database for the frontend panel."""
    from backend.infrastructure.persistence.history import list_games as db_list_games

    try:
        return db_list_games(limit=limit, owner_id=actor.actor_id)
    except Exception:
        return []


@router.get("/api/history/{game_id}")
def game_history_detail(game_id: str):
    """Return one game's summary: players, speeches, votes, deaths."""
    from backend.infrastructure.persistence.history import get_game_summary

    try:
        summary = get_game_summary(game_id)
        if summary is None:
            raise HTTPException(status_code=404, detail="Game not found")
        return summary
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to load game history")


# ---------------------------------------------------------------------------
# Track B reserved endpoints — replay, metrics, leaderboard, review reports
# ---------------------------------------------------------------------------


@router.get("/api/replay/{game_id}.json")
def replay_game_json(game_id: str, show_private: bool = False, download: bool = True):
    """Download the persisted replay payload as JSON.

    This is the audit/export counterpart to `/api/replay/{game_id}`. The
    payload comes from the same persisted replay source, while `download=true`
    makes browsers save it with a stable file name.
    """
    from backend.infrastructure.persistence.history import get_replay

    payload = get_replay(game_id, show_private=show_private)
    if payload is None:
        raise HTTPException(status_code=404, detail="Game not found")
    headers = {"Cache-Control": "private, no-store"}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="replay-{game_id}.json"'
    return Response(
        content=json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        media_type="application/json; charset=utf-8",
        headers=headers,
    )


@router.get("/api/replay/{game_id}")
def replay_game(game_id: str, show_private: bool = False):
    """Return the full replay payload (snapshots + all events + decisions).

    Used by the Track B replay UI. The current implementation returns the
    final snapshot + every persisted event/decision/vote; once a step-by-step
    replay UI is built, we can extend this with per-day snapshots.
    """
    from backend.infrastructure.persistence.history import get_replay

    payload = get_replay(game_id, show_private=show_private)
    if payload is None:
        raise HTTPException(status_code=404, detail="Game not found")
    return payload
