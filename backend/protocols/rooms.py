from __future__ import annotations

from backend.db.database import SessionLocal
from backend.db.database import init_db
from backend.db.models import Game
from backend.db.models import GameRoom
from backend.db.models import MatchJob
from backend.protocols.schemas import RoomCreateRequest
from backend.protocols.schemas import RoomRecord


class RoomManager:
    """Persistent catalog. Match state is owned by jobs and ordered game projections."""

    def create_room(self, request: RoomCreateRequest, *, owner_id: str | None = None) -> RoomRecord:
        init_db()
        room = RoomRecord.create(
            request.name,
            request.seed,
            request.player_count,
            request.agent_type,
            request.human_seat,
            request.rule_pack_id,
            request.llm_config,
        )
        with SessionLocal.begin() as db:
            db.add(
                GameRoom(
                    id=room.id,
                    owner_id=owner_id,
                    name=room.name,
                    seed=room.seed,
                    player_count=room.player_count,
                    agent_type=room.agent_type,
                    human_seat=room.human_seat,
                    rule_pack_id=room.rule_pack_id,
                    llm_config=room.llm_config or {},
                    status=room.status,
                    current_game_id=room.current_game_id,
                    game_history=room.game_history,
                    latest_snapshot=room.latest_snapshot,
                    created_at=room.created_at,
                    updated_at=room.updated_at,
                )
            )
        return room

    def get_room(self, room_id: str) -> RoomRecord:
        init_db()
        with SessionLocal() as db:
            row = db.query(GameRoom).filter(GameRoom.id == room_id).first()
            if row is None:
                raise KeyError(room_id)
            return self._to_record(row)

    def list_rooms(self, *, owner_id: str) -> list[dict]:
        init_db()
        with SessionLocal() as db:
            rows = db.query(GameRoom).filter_by(owner_id=owner_id).order_by(GameRoom.updated_at.desc()).all()
            return [self._to_record(row).to_dict() for row in rows]

    def owns(self, owner_id: str, *, room_id: str | None, game_id: str | None) -> bool:
        """Use the immutable room assignment, including when viewing previous matches."""
        init_db()
        with SessionLocal() as db:
            query = db.query(GameRoom.id).filter(GameRoom.owner_id == owner_id)
            if game_id:
                query = query.join(MatchJob, GameRoom.id == MatchJob.room_id).filter(MatchJob.game_id == game_id)
            if room_id:
                query = query.filter(GameRoom.id == room_id)
            return bool((game_id or room_id) and query.first())

    def list_room_games(self, room_id: str) -> list[dict]:
        room = self.get_room(room_id)
        if not room.game_history:
            return []
        with SessionLocal() as db:
            rows = db.query(Game).filter(Game.id.in_(room.game_history)).all()
            by_id = {row.id: row for row in rows}
            return [
                {
                    "id": game_id,
                    "day": by_id[game_id].current_day,
                    "phase": by_id[game_id].current_phase,
                    "winner": by_id[game_id].winner,
                }
                for game_id in room.game_history
                if game_id in by_id
            ]

    def get_latest_snapshot(self, room_id: str) -> dict | None:
        return self.get_room(room_id).latest_snapshot

    @staticmethod
    def _to_record(row: GameRoom) -> RoomRecord:
        return RoomRecord(
            id=row.id,
            name=row.name,
            seed=row.seed,
            player_count=row.player_count,
            agent_type=row.agent_type,
            human_seat=row.human_seat,
            rule_pack_id=row.rule_pack_id,
            llm_config=dict(row.llm_config or {}),
            status=row.status,
            created_at=float(row.created_at or 0),
            updated_at=float(row.updated_at or 0),
            current_game_id=row.current_game_id,
            game_history=list(row.game_history or []),
            latest_snapshot=None,
        )
