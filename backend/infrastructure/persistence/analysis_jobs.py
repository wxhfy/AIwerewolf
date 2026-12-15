from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import and_
from sqlalchemy import or_

from backend.core.retry import failure_code
from backend.core.retry import retry_delay
from backend.db.database import SessionLocal
from backend.db.database import init_db
from backend.db.models import Game
from backend.db.models import TrackCPostGameJob
from backend.db.transactions import write_transaction
from backend.infrastructure.messaging import events as broker_events
from backend.infrastructure.persistence.common import _comparable_utc
from backend.infrastructure.persistence.common import _now


def _ensure_track_c_post_game_job_row(db, game_id: str, *, source: str = "") -> TrackCPostGameJob:
    # Reconciler and outbox replay can both observe a missing row.
    if db.bind.dialect.name == "postgresql":
        db.query(Game.id).filter(Game.id == game_id).with_for_update().one()
    row = db.query(TrackCPostGameJob).filter(TrackCPostGameJob.game_id == game_id).first()
    if row is None:
        row = TrackCPostGameJob(
            game_id=game_id,
            status="pending",
            attempts=0,
            max_attempts=3,
            extra_metadata={"source": source} if source else {},
        )
        db.add(row)
        db.flush()
        return row
    return row


def ensure_track_c_post_game_job(game_id: str, *, source: str = "") -> dict[str, Any]:
    """Create the durable Track C post-game job if it does not exist."""
    init_db()
    with write_transaction(SessionLocal) as db:
        row = _ensure_track_c_post_game_job_row(db, game_id, source=source)
        db.flush()
        return _track_c_job_to_dict(row)


def claim_track_c_post_game_job(game_id: str, *, stale_after_seconds: int = 900) -> dict[str, Any] | None:
    """Claim a pending or stale running Track C job for execution."""
    init_db()
    with write_transaction(SessionLocal) as db:
        query = db.query(TrackCPostGameJob).filter(TrackCPostGameJob.game_id == game_id)
        if db.bind is not None and db.bind.dialect.name == "postgresql":
            query = query.with_for_update()
        row = query.first()
        if row is None:
            game = db.query(Game).filter(Game.id == game_id, Game.status == "finished").first()
            if game is None:
                return None
            row = _ensure_track_c_post_game_job_row(db, game_id, source="claim")

        now = _now()
        stale_cutoff = now - timedelta(seconds=max(1, stale_after_seconds))
        status = str(row.status or "")
        locked_at = _comparable_utc(row.locked_at)
        is_claimable = status == "pending" or (status == "running" and (locked_at is None or locked_at < stale_cutoff))
        if not is_claimable or (row.retry_at and _comparable_utc(row.retry_at) > now):
            return None
        if (row.attempts or 0) >= (row.max_attempts or 3):
            _exhausted_analysis(row, now)
            return None

        row.claim_token = uuid.uuid4().hex
        row.retry_at = None
        row.status = "running"
        row.attempts = int(row.attempts or 0) + 1
        row.locked_at = now
        row.started_at = row.started_at or now
        row.updated_at = now
        return {**_track_c_job_to_dict(row), "claim_token": row.claim_token}


def complete_track_c_post_game_job(
    game_id: str,
    *,
    claim_token: str,
    lessons_stored: int = 0,
    promoted_count: int = 0,
    advice_docs: list | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    init_db()
    with write_transaction(SessionLocal) as db:
        row = (
            db.query(TrackCPostGameJob)
            .filter_by(game_id=game_id, status="running", claim_token=claim_token)
            .with_for_update()
            .first()
        )
        if not claim_token or row is None:
            return None
        now = _now()
        row.status = "completed"
        row.lessons_stored = int(lessons_stored or 0)
        row.promoted_count = int(promoted_count or 0)
        row.last_error = ""
        row.claim_token = None
        row.locked_at = None
        row.finished_at = now
        row.updated_at = now
        row.extra_metadata = {**(row.extra_metadata or {}), **(metadata or {})}
        if advice_docs and row.extra_metadata.get("learning_status") == "completed":
            from backend.infrastructure.persistence.knowledge import _upsert_strategy_knowledge_rows
            from backend.infrastructure.persistence.knowledge import eligible_learning_sources
            from backend.infrastructure.persistence.knowledge import promote_advice

            # The current claim now qualifies in this transaction only. A failed
            # commit cannot pollute an active tip with an unfinished source.
            db.flush()
            if game_id in eligible_learning_sources(db, {game_id}):
                if any(doc.source_report_ids != [game_id] for doc in advice_docs):
                    raise ValueError("Advice source does not match the claimed analysis")
                row.lessons_stored = len(_upsert_strategy_knowledge_rows(db, advice_docs))
                db.flush()
                row.promoted_count = promote_advice(db, game_id)
        broker_events.enqueue(db, broker_events.ANALYSIS_COMPLETED, game_id)
        db.flush()
        return _track_c_job_to_dict(row)


def fail_track_c_post_game_job(
    game_id: str,
    error: str,
    *,
    claim_token: str,
    retryable: bool = True,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    init_db()
    with write_transaction(SessionLocal) as db:
        row = (
            db.query(TrackCPostGameJob)
            .filter_by(game_id=game_id, status="running", claim_token=claim_token)
            .with_for_update()
            .first()
        )
        if not claim_token or row is None:
            return None
        now = _now()
        attempts = int(row.attempts or 0)
        max_attempts = int(row.max_attempts or 3)
        row.status = "pending" if retryable and attempts < max_attempts else "failed"
        row.last_error = failure_code(error)
        row.retry_at = now + timedelta(seconds=retry_delay(attempts)) if row.status == "pending" else None
        row.claim_token = None
        row.locked_at = None
        row.finished_at = now if row.status == "failed" else None
        row.updated_at = now
        row.extra_metadata = {**(row.extra_metadata or {}), **(metadata or {})}
        db.flush()
        return _track_c_job_to_dict(row)


def _exhausted_analysis(row, now):
    row.status = "failed"
    row.claim_token = None
    row.locked_at = None
    row.finished_at = now
    row.last_error = "LeaseExpired"


def refresh_analysis_claim(game_id: str, claim_token: str) -> bool:
    with SessionLocal() as db, db.begin():
        return bool(
            db.query(TrackCPostGameJob)
            .filter_by(game_id=game_id, status="running", claim_token=claim_token)
            .update({"locked_at": _now()})
        )


def list_recoverable_track_c_post_game_jobs(
    *,
    limit: int = 10,
    stale_after_seconds: int = 900,
) -> list[dict[str, Any]]:
    """List pending and stale running Track C jobs after process recovery."""
    init_db()
    with write_transaction(SessionLocal) as db:
        now = _now()
        stale_cutoff = now - timedelta(seconds=max(1, stale_after_seconds))
        stale = and_(
            TrackCPostGameJob.status == "running",
            or_(TrackCPostGameJob.locked_at.is_(None), TrackCPostGameJob.locked_at < stale_cutoff),
        )
        exhausted = (
            db.query(TrackCPostGameJob)
            .filter(stale, TrackCPostGameJob.attempts >= TrackCPostGameJob.max_attempts)
            .with_for_update(skip_locked=True)
            .limit(max(1, limit))
            .all()
        )
        for row in exhausted:
            _exhausted_analysis(row, now)
        if exhausted:
            db.flush()
        rows = (
            db.query(TrackCPostGameJob)
            .join(Game, Game.id == TrackCPostGameJob.game_id)
            .filter(Game.status == "finished")
            .filter(
                or_(
                    and_(
                        TrackCPostGameJob.status == "pending",
                        or_(TrackCPostGameJob.retry_at.is_(None), TrackCPostGameJob.retry_at <= now),
                    ),
                    stale,
                )
            )
            .filter(TrackCPostGameJob.attempts < TrackCPostGameJob.max_attempts)
            .order_by(TrackCPostGameJob.updated_at.asc(), TrackCPostGameJob.created_at.asc())
            .limit(max(1, limit))
            .all()
        )
        return [_track_c_job_to_dict(row) for row in rows]


def _track_c_job_to_dict(row: TrackCPostGameJob) -> dict[str, Any]:
    return {
        "id": row.id,
        "game_id": row.game_id,
        "status": row.status,
        "attempts": row.attempts,
        "max_attempts": row.max_attempts,
        "lessons_stored": row.lessons_stored,
        "promoted_count": row.promoted_count,
        "last_error": row.last_error,
        "retry_at": row.retry_at.isoformat() if row.retry_at else None,
        "locked_at": row.locked_at.isoformat() if row.locked_at else None,
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
        "metadata": row.extra_metadata or {},
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }
