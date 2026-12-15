import secrets

from sqlalchemy import update

from backend.application.matches.quick import CURRENT_BOT_VERSION
from backend.application.matches.quick import IllegalMove
from backend.application.matches.quick import QuickTable
from backend.core.errors import ServiceError
from backend.db.database import SessionLocal
from backend.db.models import TableSession


def _run(setup: dict, moves: list) -> dict:
    try:
        return QuickTable(**{"bot_version": 1, **setup}, moves=moves).play_turn()
    except IllegalMove as exc:
        raise ServiceError(422, "invalid_move", str(exc)) from exc


def create(owner: str, setup: dict) -> str:
    setup = {**setup, "bot_version": CURRENT_BOT_VERSION, "seed": secrets.randbits(60)}
    projection = _run(setup, [])
    with SessionLocal.begin() as db:
        table = TableSession(owner=owner, setup=setup, moves=[], projection=projection)
        db.add(table)
        db.flush()
        return table.id


def _read(table_id: str, owner: str) -> TableSession:
    with SessionLocal() as db:
        table = db.get(TableSession, table_id)
        if not table or owner != table.owner:
            raise ServiceError(404, "table_missing", "找不到本机的这场对局")
        return table


def project(table_id: str, owner: str) -> dict:
    return _read(table_id, owner).projection


def submit(table_id: str, owner: str, revision: int, move: dict) -> int:
    table = _read(table_id, owner)
    conflict = ServiceError(409, "stale_move", "牌局已更新，请重新同步")
    if revision < table.revision and table.moves[revision] == move:
        return table.revision
    if revision != table.revision or table.projection["winner"]:
        raise conflict
    moves = [*table.moves, move]
    projection = _run(table.setup, moves)
    # 不允许版本变化改写已经展示过的事件。
    history = table.projection["events"]
    if projection["events"][: len(history)] != history:
        raise ServiceError(409, "table_version", "规则已更新，请返回大厅重新开局")
    with SessionLocal.begin() as db:
        result = db.execute(
            update(TableSession)
            .where(TableSession.id == table_id, TableSession.revision == revision)
            .values(revision=revision + 1, moves=moves, projection=projection)
        )
        if result.rowcount:
            return revision + 1
    current = _read(table_id, owner)
    if current.moves[revision] == move:
        return current.revision
    raise conflict
