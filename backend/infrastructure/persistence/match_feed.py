from __future__ import annotations

from typing import Any

from pydantic_core import from_json
from sqlalchemy import Text
from sqlalchemy import and_
from sqlalchemy import cast

from backend.db.database import SessionLocal
from backend.db.models import Game
from backend.db.models import GameEvent
from backend.db.models import GameSnapshot


class MatchFeedRepository:
    """Read model used by event queries and SSE delivery."""

    def list_events(
        self,
        match_id: str,
        *,
        after_seq: int = 0,
        limit: int = 200,
        include_private: bool = False,
    ) -> list[dict[str, Any]]:
        with SessionLocal() as db:
            query = db.query(GameEvent).filter(
                GameEvent.game_id == match_id,
                GameEvent.seq > max(0, after_seq),
            )
            if not include_private:
                query = query.filter(GameEvent.visibility == "public")
            rows = query.order_by(GameEvent.seq.asc()).limit(max(1, min(limit, 1000))).all()
            return [
                {
                    "id": row.id,
                    "match_id": row.game_id,
                    "seq": row.seq,
                    "ts": row.ts,
                    "day": row.day,
                    "phase": row.phase,
                    "type": row.event_type,
                    "actor_id": row.actor_id,
                    "target_id": row.target_id,
                    "visibility": row.visibility,
                    "payload": row.content or {},
                }
                for row in rows
            ]

    @staticmethod
    def _projection(moderator: bool):
        # Fetch only this viewer's JSON. Casting lets the Rust decoder parse it
        # once instead of having the driver hydrate a whole two-view ORM row.
        return cast(GameSnapshot.truth_state if moderator else GameSnapshot.public_state, Text)

    def stream_page(
        self, match_id: str, *, after_seq: int, moderator: bool, limit: int = 64
    ) -> tuple[str | None, list[dict[str, Any]]]:
        """Status and frames come from the same statement, even at the final commit."""
        with SessionLocal() as db:
            rows = (
                db.query(Game.status, self._projection(moderator))
                .outerjoin(GameSnapshot, and_(GameSnapshot.game_id == Game.id, GameSnapshot.seq > max(0, after_seq)))
                .filter(Game.id == match_id)
                .order_by(GameSnapshot.seq)
                .limit(max(1, min(limit, 500)))
                .all()
            )
        if not rows:
            return None, []
        # Return the connection before decoding potentially large histories.
        return rows[0][0], [from_json(raw, cache_strings="keys") for _, raw in rows if raw is not None]

    def list_snapshots(
        self,
        match_id: str,
        *,
        after_seq: int = 0,
        limit: int = 100,
        moderator: bool = False,
    ) -> list[dict[str, Any]]:
        return self.stream_page(match_id, after_seq=after_seq, moderator=moderator, limit=limit)[1]

    def match_status(self, match_id: str) -> str | None:
        with SessionLocal() as db:
            row = db.query(Game.status).filter(Game.id == match_id).first()
            return str(row[0]) if row else None

    def checkpoint_summary(self, match_id: str) -> dict | None:
        from backend.db.models import MatchCheckpoint

        with SessionLocal() as db:
            row = (
                db.query(
                    MatchCheckpoint.game_id,
                    MatchCheckpoint.seq,
                    MatchCheckpoint.day,
                    MatchCheckpoint.phase,
                    MatchCheckpoint.status,
                    MatchCheckpoint.updated_at,
                )
                .filter_by(game_id=match_id)
                .first()
            )
            return dict(row._mapping) if row else None

    def latest_snapshot(self, match_id: str, *, moderator: bool = False) -> dict[str, Any] | None:
        with SessionLocal() as db:
            row = (
                db.query(self._projection(moderator))
                .filter(GameSnapshot.game_id == match_id)
                .order_by(GameSnapshot.seq.desc())
                .first()
            )
        return from_json(row[0], cache_strings="keys") if row else None
