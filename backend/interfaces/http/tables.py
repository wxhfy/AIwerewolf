import hashlib
import json
import secrets
from typing import Literal

from fastapi import APIRouter
from fastapi import Request
from fastapi import Response
from pydantic import AliasChoices
from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

from backend.application.matches import table_service
from backend.core.security import CurrentActor

PREFIX = "/api/v1/tables"
router = APIRouter(prefix=PREFIX, tags=["quick tables"])


class Setup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["watch", "play"]
    count: Literal[8, 9, 10, 12] = 9
    role: str | None = None
    model_opponent: bool = Field(default=False, strict=True)


class Move(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(ge=0)
    option: str = Field(min_length=1, max_length=64)
    speech: str = Field(default="", max_length=140)


class ReplayPoint(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    day: int = Field(ge=1, le=10)
    round: Literal["night", "vote", "pk"] = "night"
    seat: int = Field(ge=1, le=12)


class ReplayEdit(ReplayPoint):
    option: str = Field(min_length=1, max_length=32)


class ReplayPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    path: Literal["control", "changed"]
    edits: list[ReplayEdit] = Field(max_length=26)
    explore: ReplayPoint | None = None


class BranchEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    vote_seq: int = Field(gt=0)
    target: int = Field(ge=1, le=12)
    plan: ReplayPlan | None = Field(default=None, validation_alias=AliasChoices("plan", "night_plan"))


def _owner(request: Request, actor: CurrentActor, response: Response | None = None) -> str:
    key = request.cookies.get("table_browser")
    if not key and response is not None:
        key = secrets.token_urlsafe(32)
        response.set_cookie(
            "table_browser",
            key,
            path=PREFIX,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
            max_age=86400 * 30,
        )
    return hashlib.sha256(f"{actor.actor_id}:{key or ''}".encode()).hexdigest()


@router.get("/capabilities")
def capabilities(actor: CurrentActor, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    return {"model_opponent": table_service.model_enabled()}


@router.post("", status_code=201)
def create_table(setup: Setup, request: Request, response: Response, actor: CurrentActor):
    return {"id": table_service.create(_owner(request, actor, response), setup.model_dump())}


@router.post("/{table_id}/moves")
def move(table_id: str, move: Move, request: Request, actor: CurrentActor):
    revision = table_service.submit(
        table_id, _owner(request, actor), move.revision, move.model_dump(exclude={"revision"})
    )
    return {"revision": revision}


@router.get("/{table_id}/stream")
def stream(table_id: str, request: Request, actor: CurrentActor):
    # 每回合是一个有限事件流。刷新或提交后读取整份有序投影，不持有空闲连接。
    snapshot = table_service.project(table_id, _owner(request, actor))
    body = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
    return Response(
        f"id: {snapshot['revision']}\nevent: table\ndata: {body}\n\n",
        media_type="text/event-stream",
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/{table_id}/branches")
def branches(table_id: str, edit: BranchEdit, request: Request, response: Response, actor: CurrentActor):
    response.headers["Cache-Control"] = "private, no-store"
    return table_service.branches(table_id, _owner(request, actor), **edit.model_dump())
