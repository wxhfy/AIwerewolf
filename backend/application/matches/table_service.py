import secrets
import time

from sqlalchemy import update

from backend.application.matches.quick import CURRENT_BOT_VERSION
from backend.application.matches.quick import IllegalMove
from backend.application.matches.quick import QuickTable
from backend.application.matches.table_branches import ReplayMismatch
from backend.application.matches.table_branches import compare_branches
from backend.core.errors import ServiceError
from backend.db.database import SessionLocal
from backend.db.models import TableSession
from backend.infrastructure.table_model import endpoint


def model_enabled() -> bool:
    return endpoint() is not None


def _run(setup: dict, moves: list) -> dict:
    try:
        return QuickTable(**{"bot_version": 1, **setup}, moves=moves).play_turn()
    except IllegalMove as exc:
        raise ServiceError(422, "invalid_move", str(exc)) from exc


def create(owner: str, setup: dict) -> str:
    setup = {**setup, "bot_version": CURRENT_BOT_VERSION, "seed": secrets.randbits(60)}
    if setup.pop("model_opponent", False):
        if setup["mode"] != "play":
            raise ServiceError(422, "invalid_mode", "仅入座模式可使用模型对手")
        if not model_enabled():
            raise ServiceError(503, "model_disabled", "当前服务未开启模型对手")
        setup["model_log"] = []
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


def branches(table_id: str, owner: str, vote_seq: int, target: int, night_plan: dict | None = None) -> dict:
    table = _read(table_id, owner)
    if not table.projection["winner"]:
        raise ServiceError(409, "table_active", "请等牌局结束后再推演")
    game = {"bot_version": 1, **table.setup, "moves": table.moves}
    try:
        return compare_branches(game, table.projection, vote_seq, target, night_plan)
    except IllegalMove as exc:
        raise ServiceError(422, "invalid_move", str(exc)) from exc
    except ReplayMismatch as exc:
        raise ServiceError(409, "table_version", "无法按原规则重现这一轮") from exc


def submit(table_id: str, owner: str, revision: int, move: dict) -> int:
    table = _read(table_id, owner)
    conflict = ServiceError(409, "stale_move", "牌局已更新，请重新同步")
    if revision < table.revision and table.moves[revision] == move:
        return table.revision
    if revision != table.revision or table.projection["winner"]:
        raise conflict
    pending = update(TableSession).where(
        TableSession.id == table_id, TableSession.owner == owner, TableSession.revision == revision
    )
    setup = dict(table.setup)
    mixed = "model_log" in setup
    if mixed:
        # A short fenced lease prevents simultaneous inference across workers.
        # Never hold a database connection during a model call. Expiry handles worker loss.
        setup.pop("lease", None)
        setup.pop("lease_until", None)
        token = secrets.token_hex(16)
        now = int(time.time())
        expiry = TableSession.setup["lease_until"].as_integer()
        with SessionLocal.begin() as db:
            claimed = db.execute(
                pending.where(expiry.is_(None) | (expiry <= now)).values(
                    setup={**setup, "lease": token, "lease_until": now + 30}
                )
            )
            if not claimed.rowcount:
                raise conflict
        pending = pending.where(TableSession.setup["lease"].as_string() == token)
        setup["model_log"] = list(setup["model_log"])
    try:
        moves = [*table.moves, move]
        projection = _run(setup, moves)
        # 不允许版本变化改写已经展示过的事件。
        history = table.projection["events"]
        if projection["events"][: len(history)] != history:
            raise ServiceError(409, "table_version", "规则已更新，请返回大厅重新开局")
        with SessionLocal.begin() as db:
            result = db.execute(pending.values(revision=revision + 1, moves=moves, projection=projection, setup=setup))
            if result.rowcount:
                return revision + 1
    except Exception:
        if mixed:
            with SessionLocal.begin() as db:
                db.execute(
                    pending.values(setup={k: v for k, v in table.setup.items() if k not in {"lease", "lease_until"}})
                )
        raise
    current = _read(table_id, owner)
    if current.revision > revision and current.moves[revision] == move:
        return current.revision
    raise conflict
