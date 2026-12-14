"""Resolve the browser visitor or authenticated player and enforce room ownership."""

import hashlib
import secrets
from typing import Annotated

from fastapi import Depends
from fastapi import HTTPException
from fastapi import Request
from fastapi import Response

from backend.application.matches.rooms import catalog
from backend.core.security import ActorContext
from backend.core.security import actor_from_authorization


def player_for_request(request: Request, response: Response) -> ActorContext:
    response.headers["Cache-Control"] = "private, no-store"
    actor = getattr(request.state, "actor", None) or actor_from_authorization(request.headers.get("authorization"))
    if actor.actor_type != "development":
        return actor
    visitor = request.cookies.get("moon_visitor")
    if not visitor:
        visitor = secrets.token_urlsafe(32)
        # Avoid conflicting Set-Cookie responses from parallel dashboard reads.
        if request.method == "POST" or request.url.path.endswith("/api/v1/me"):
            response.set_cookie(
                "moon_visitor",
                visitor,
                path="/api",
                httponly=True,
                samesite="lax",
                secure=request.url.scheme == "https",
                max_age=86400 * 365,
            )
    actor = ActorContext("guest:" + hashlib.sha256(visitor.encode()).hexdigest(), "guest")
    request.state.actor = actor
    return actor


PlayerActor = Annotated[ActorContext, Depends(player_for_request)]


def require_play_owner(request: Request, response: Response) -> None:
    """Room and match IDs are immutable. Check the owner before any handler or stream starts."""
    params = request.path_params
    room_id = params.get("room_id")
    game_id = params.get("match_id") or params.get("game_id")
    if not room_id and not game_id:
        return
    actor = player_for_request(request, response)
    if not catalog.owns(actor.actor_id, room_id=room_id, game_id=game_id):
        raise HTTPException(status_code=404, detail="Room or game not found")
