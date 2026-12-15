from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from threading import Event
from threading import Thread
from time import monotonic
from typing import Any

from sqlalchemy import or_
from sqlalchemy.exc import SQLAlchemyError

from backend.application.matches.recall import snapshot_advice
from backend.application.matches.spec import roster_roles
from backend.core.config import _bool_env
from backend.core.retry import failure_code
from backend.core.retry import retry_delay
from backend.db.database import SessionLocal
from backend.db.models import Game
from backend.db.models import GameRoom
from backend.db.models import MatchCheckpoint
from backend.db.models import MatchJob
from backend.db.transactions import write_transaction
from backend.infrastructure.persistence.common import _comparable_utc


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class ClaimedMatchJob:
    id: str
    game_id: str
    room_id: str
    payload: dict[str, Any]
    attempts: int


class MatchJobRepository:
    """PostgreSQL-backed queue with row locking and worker leases."""

    def prepare(self, *, game_id: str, room_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        with write_transaction(SessionLocal) as db:
            row = db.query(MatchJob).filter(MatchJob.game_id == game_id).first()
            if row is None:
                row = MatchJob(game_id=game_id, room_id=room_id, payload=payload, status="prepared")
                db.add(row)
                db.flush()
            elif row.status == "prepared":
                row.payload = payload
            game = db.query(Game).filter(Game.id == game_id).first()
            if game is not None and game.status != "finished":
                game.status = "prepared"
            return self._to_dict(row)

    def enqueue(
        self,
        *,
        game_id: str,
        room_id: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        configured_max_attempts = max(1, int(os.getenv("MATCH_MAX_ATTEMPTS", "3")))
        with write_transaction(SessionLocal) as db:
            row = db.query(MatchJob).filter(MatchJob.game_id == game_id).with_for_update().first()
            if row is None:
                if payload is None:
                    raise KeyError(game_id)
                row = MatchJob(
                    game_id=game_id,
                    room_id=room_id,
                    payload=payload,
                    max_attempts=max(1, int(os.getenv("MATCH_MAX_ATTEMPTS", "3"))),
                )
                db.add(row)
                db.flush()
            elif row.status == "prepared":
                row.status = "queued"
                row.control_state = "running"
                row.max_attempts = max(int(row.max_attempts or 0), configured_max_attempts)
                row.finished_at = None
                row.last_error = ""
                if payload is not None and not row.attempts:
                    row.payload = payload
            game = db.query(Game).filter(Game.id == game_id).first()
            if game is not None and game.status != "finished":
                game.status = row.status
            if row.status == "queued":
                room = db.get(GameRoom, room_id)
                if room and room.current_game_id == game_id:
                    room.status = "paused" if row.control_state == "paused" else "queued"
                    room.updated_at = _now().timestamp()
            return self._to_dict(row)

    def claim_next(self, worker_id: str, *, lease_seconds: int = 600) -> ClaimedMatchJob | None:
        return self._claim(worker_id, lease_seconds=lease_seconds)

    def claim_game(
        self,
        game_id: str,
        worker_id: str,
        *,
        lease_seconds: int = 600,
    ) -> ClaimedMatchJob | None:
        return self._claim(worker_id, game_id=game_id, lease_seconds=lease_seconds)

    def _claim(
        self,
        worker_id: str,
        *,
        game_id: str | None = None,
        lease_seconds: int = 600,
    ) -> ClaimedMatchJob | None:
        with write_transaction(SessionLocal) as db:
            now = _now()
            query = db.query(MatchJob).filter(
                MatchJob.status == "queued",
                MatchJob.control_state == "running",
                MatchJob.attempts < MatchJob.max_attempts,
                or_(MatchJob.retry_at.is_(None), MatchJob.retry_at <= now),
            )
            if game_id is not None:
                query = query.filter(MatchJob.game_id == game_id)
            if db.bind is not None and db.bind.dialect.name == "postgresql":
                query = query.with_for_update(skip_locked=True)
            row = query.order_by(MatchJob.created_at.asc()).first()
            if row is None:
                return None
            # A broken legacy roster must reach the executor's per-job failure handler.
            # Raising before the claim commits would keep this row first in every poll.
            payload = row.payload if isinstance(row.payload, dict) else {}
            if not row.attempts and "recall_by_role" not in payload and (roles := roster_roles(payload)):
                advice = {}
                if _bool_env("TRACK_C_RECALL_ENABLED", True) and not os.getenv("TIER_EXPERIMENT_ID"):
                    advice = snapshot_advice(db, row.game_id, roles, len(roles))
                payload = row.payload = {**payload, "recall_by_role": advice}
            row.status = "running"
            row.retry_at = None
            row.worker_id = worker_id
            row.attempts = int(row.attempts or 0) + 1
            row.started_at = row.started_at or now
            row.heartbeat_at = now
            row.lease_expires_at = now + timedelta(seconds=lease_seconds)
            game = db.query(Game).filter(Game.id == row.game_id).first()
            if game is not None:
                game.status = "running"
            room = db.query(GameRoom).filter(GameRoom.id == row.room_id).first()
            if room is not None:
                room.status = "running"
                room.updated_at = now.timestamp()
            db.flush()
            return ClaimedMatchJob(row.id, row.game_id, row.room_id, dict(payload), row.attempts)

    def heartbeat(
        self,
        job_id: str,
        worker_id: str,
        *,
        lease_seconds: int = 600,
        checkpoint_seq: int | None = None,
        attempt: int | None = None,
    ) -> str:
        with write_transaction(SessionLocal) as db:
            row = (
                db.query(MatchJob)
                .filter(MatchJob.id == job_id, MatchJob.worker_id == worker_id, MatchJob.status == "running")
                .with_for_update()
                .first()
            )
            now = _now()
            if row is None or (attempt is not None and row.attempts != attempt):
                raise RuntimeError(f"Worker {worker_id} no longer owns job {job_id}")
            if row.lease_expires_at is None or _comparable_utc(row.lease_expires_at) <= now:
                raise RuntimeError(f"Worker {worker_id} lease expired for job {job_id}")
            row.heartbeat_at = now
            row.lease_expires_at = now + timedelta(seconds=lease_seconds)
            if checkpoint_seq is not None:
                row.checkpoint_seq = int(checkpoint_seq)
            from backend.core.worker_health import mark_alive

            mark_alive()
            return str(row.control_state)

    @contextmanager
    def keep_alive(self, job: ClaimedMatchJob, worker_id: str, *, lease_seconds: int, turn_seconds: float):
        """Renew short leases during a bounded model turn, never indefinitely for a stuck runner."""
        interval = min(lease_seconds / 3, 30)
        stop = Event()
        last_progress = monotonic()

        def progress():
            nonlocal last_progress
            last_progress = monotonic()

        def renew():
            while not stop.wait(interval):
                idle = monotonic() - last_progress
                # A sealed ballot can keep reporting progress without writing any
                # snapshots. Renew on the timer even while seats finish rapidly.
                if idle > turn_seconds:
                    continue
                try:
                    self.heartbeat(job.id, worker_id, lease_seconds=lease_seconds, attempt=job.attempts)
                except SQLAlchemyError:
                    # Writes still need their own row-lock and lease confirmation.
                    continue
                except RuntimeError:
                    return

        thread = Thread(target=renew, name="match-heartbeat", daemon=True)
        thread.start()
        try:
            yield progress
        finally:
            stop.set()
            thread.join(timeout=1)

    def fail(
        self, job_id: str, worker_id: str, error: str, *, retryable: bool = True, attempt: int | None = None
    ) -> None:
        with write_transaction(SessionLocal) as db:
            row = (
                db.query(MatchJob)
                .filter(MatchJob.id == job_id, MatchJob.worker_id == worker_id, MatchJob.status == "running")
                .with_for_update()
                .first()
            )
            if row is None or (attempt is not None and row.attempts != attempt):
                return
            # A late model error cannot consume the recovery path, even before the
            # sweeper has handed this attempt to a replacement.
            if row.lease_expires_at is None or _comparable_utc(row.lease_expires_at) <= _now():
                return
            checkpoint = db.query(MatchCheckpoint).filter(MatchCheckpoint.game_id == row.game_id).first()
            recoverable = retryable and checkpoint is not None and int(row.attempts or 0) < int(row.max_attempts or 1)
            row.status = "queued" if recoverable else "failed"
            row.worker_id = None if recoverable else row.worker_id
            row.finished_at = None if recoverable else _now()
            row.lease_expires_at = None
            row.heartbeat_at = None
            row.retry_at = _now() + timedelta(seconds=retry_delay(row.attempts)) if recoverable else None
            row.last_error = (
                f"{failure_code(error)} | requeued from checkpoint seq={checkpoint.seq}"
                if recoverable
                else failure_code(error)
            )
            game = db.query(Game).filter(Game.id == row.game_id).first()
            if game is not None and game.status != "finished":
                game.status = row.status
            room = db.query(GameRoom).filter(GameRoom.id == row.room_id).first()
            if room is not None and room.current_game_id == row.game_id:
                room.status = "paused" if recoverable and row.control_state == "paused" else row.status
                room.updated_at = _now().timestamp()

    def set_control_state(self, game_id: str, state: str) -> dict[str, Any]:
        if state not in {"running", "paused"}:
            raise ValueError(f"Unsupported control state: {state}")
        with write_transaction(SessionLocal) as db:
            row = db.query(MatchJob).filter(MatchJob.game_id == game_id).with_for_update().first()
            if row is None:
                raise KeyError(game_id)
            return self.apply_control(db, row, state)

    @classmethod
    def apply_control(cls, db, row, state):
        if row.status in {"completed", "failed"}:
            raise RuntimeError(f"Match is already {row.status}")
        row.control_state = state
        room = db.get(GameRoom, row.room_id)
        if room and room.current_game_id == row.game_id:
            room.status = state if state == "paused" else row.status
            room.updated_at = _now().timestamp()
        return cls._to_dict(row)

    def get_by_game_id(self, game_id: str) -> dict[str, Any] | None:
        with SessionLocal() as db:
            row = db.query(MatchJob).filter(MatchJob.game_id == game_id).first()
            return self._to_dict(row) if row else None

    def get_latest_for_room(self, room_id: str) -> dict[str, Any] | None:
        with SessionLocal() as db:
            row = db.query(MatchJob).filter(MatchJob.room_id == room_id).order_by(MatchJob.created_at.desc()).first()
            return self._to_dict(row) if row else None

    def list_for_room(self, room_id: str) -> list[dict[str, Any]]:
        with SessionLocal() as db:
            rows = db.query(MatchJob).filter(MatchJob.room_id == room_id).order_by(MatchJob.created_at.desc()).all()
            return [self._to_dict(row) for row in rows]

    def fail_expired_leases(self) -> int:
        now = _now()
        with write_transaction(SessionLocal) as db:
            rows = (
                db.query(MatchJob)
                .filter(
                    MatchJob.status == "running",
                    or_(MatchJob.lease_expires_at.is_(None), MatchJob.lease_expires_at < now),
                )
                .with_for_update(skip_locked=True)
                .all()
            )
            for row in rows:
                checkpoint = db.query(MatchCheckpoint).filter(MatchCheckpoint.game_id == row.game_id).first()
                if checkpoint is not None and int(row.attempts or 0) < int(row.max_attempts or 1):
                    row.status = "queued"
                    row.worker_id = None
                    row.lease_expires_at = None
                    row.heartbeat_at = None
                    row.finished_at = None
                    row.last_error = f"Worker lease expired; requeued from checkpoint seq={checkpoint.seq}."
                else:
                    row.status = "failed"
                    row.finished_at = now
                    row.lease_expires_at = None
                    row.last_error = "Worker lease expired without a recoverable checkpoint or retry budget."
                game = db.query(Game).filter(Game.id == row.game_id).first()
                if game is not None and game.status != "finished":
                    game.status = row.status
                room = db.get(GameRoom, row.room_id)
                if room and room.current_game_id == row.game_id:
                    room.status = "paused" if row.status == "queued" and row.control_state == "paused" else row.status
                    room.updated_at = now.timestamp()
            return len(rows)

    @staticmethod
    def _to_dict(row: MatchJob) -> dict[str, Any]:
        return {
            "id": row.id,
            "match_id": row.game_id,
            "room_id": row.room_id,
            "status": row.status,
            "control_state": row.control_state,
            "attempts": row.attempts,
            "max_attempts": row.max_attempts,
            "worker_id": row.worker_id,
            "last_error": row.last_error,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "started_at": row.started_at.isoformat() if row.started_at else None,
            "finished_at": row.finished_at.isoformat() if row.finished_at else None,
            "checkpoint_seq": row.checkpoint_seq,
            "retry_at": row.retry_at.isoformat() if row.retry_at else None,
        }
