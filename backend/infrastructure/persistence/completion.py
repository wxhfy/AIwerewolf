from __future__ import annotations

from sqlalchemy import and_
from sqlalchemy import or_

from backend.core.telemetry import emit
from backend.db.analysis_claim import guard_analysis_write
from backend.db.database import SessionLocal
from backend.db.database import init_db
from backend.db.models import Game
from backend.db.models import GameRoom
from backend.db.models import GameSnapshot
from backend.db.models import MatchCheckpoint
from backend.db.models import OutboxEvent
from backend.db.models import TrackCPostGameJob
from backend.db.transactions import write_transaction
from backend.engine.models import GameState
from backend.infrastructure.messaging import events as broker_events
from backend.infrastructure.persistence.analysis_jobs import _ensure_track_c_post_game_job_row
from backend.infrastructure.persistence.common import _clean
from backend.infrastructure.persistence.common import _now
from backend.infrastructure.persistence.match_lease import MatchLease
from backend.infrastructure.persistence.match_state import _persist_finished_game
from backend.infrastructure.persistence.reviews import _save_post_game_metrics
from backend.infrastructure.persistence.reviews import save_published_review

_MISSING_FINISHED_MATCH = "MissingFinishedMatch"


def _ensure_match_analysis_outbox(db, game_id: str, *, source: str) -> OutboxEvent:
    event = (
        db.query(OutboxEvent)
        .filter(
            OutboxEvent.aggregate_type == "match",
            OutboxEvent.aggregate_id == game_id,
            OutboxEvent.event_type == "match.analysis.requested",
        )
        .first()
    )
    if event is None:
        event = OutboxEvent(
            aggregate_type="match",
            aggregate_id=game_id,
            event_type="match.analysis.requested",
            payload={"game_id": game_id, "source": source},
            status="pending",
        )
        db.add(event)
        db.flush()
    elif event.status == "failed" and event.last_error == _MISSING_FINISHED_MATCH:
        event.status = "pending"
        event.last_error = ""
    return event


def save_game_end(state: GameState, *, include_post_game: bool = True) -> None:
    """Persist a final game state using a single database transaction."""
    db = SessionLocal()
    try:
        game = _persist_finished_game(db, state)
        if game is None:
            return
        if include_post_game:
            guard_analysis_write(db)
            _save_post_game_metrics(db, state)
            _ensure_track_c_post_game_job_row(db, state.id, source="game_end")
        db.commit()
    finally:
        db.close()
    if include_post_game:
        try:
            save_published_review(state)
        except Exception:
            pass


def save_match_end(state: GameState) -> None:
    """Legacy helper for callers that only persist authoritative match facts."""
    save_game_end(state, include_post_game=False)


def complete_match_transaction(
    state: GameState,
    *,
    job_id: str,
    worker_id: str,
    attempt: int | None = None,
    winning_snapshot: tuple[dict, dict] | None = None,
) -> None:
    """Atomically finish a match and create its durable analysis boundary.

    The final game facts, Match Job completion, Track B/C job and outbox event
    commit together. A process crash before commit leaves the match claim
    recoverable instead of producing a finished match without analysis work.
    """
    init_db()
    with write_transaction(SessionLocal) as db:
        job = MatchLease(job_id, worker_id, attempt).lock(db, state.id)
        if winning_snapshot:
            truth, public = winning_snapshot
            if (
                truth["seq"] < len(state.events)
                and not db.query(GameSnapshot.id).filter_by(game_id=state.id, seq=truth["seq"]).first()
            ):
                db.add(
                    GameSnapshot(
                        game_id=state.id,
                        seq=truth["seq"],
                        day=truth["day"],
                        phase=truth["phase"],
                        truth_state=_clean(truth),
                        public_state=_clean(public),
                    )
                )
        if _persist_finished_game(db, state, append_only=True) is None:
            raise RuntimeError(f"Game {state.id} does not exist")
        job.checkpoint_seq = len(state.events)
        job.status = "completed"
        job.control_state = "completed"
        job.finished_at = _now()
        job.lease_expires_at = None
        job.last_error = ""

        room = db.query(GameRoom).filter(GameRoom.id == job.room_id).first()
        if room is not None:
            history = list(room.game_history or [])
            if state.id not in history:
                history.append(state.id)
            room.game_history = history
            room.current_game_id = state.id
            room.status = "completed"
            room.updated_at = _now().timestamp()
            room.latest_snapshot = None

        _ensure_track_c_post_game_job_row(db, state.id, source="match_completion")
        _ensure_match_analysis_outbox(db, state.id, source="match_completion")
        broker_events.enqueue(db, broker_events.MATCH_COMPLETED, state.id)
        # Keep completion compatible with databases created before the
        # checkpoint migration. Fresh deployments always have this table;
        # legacy test/dev schemas should still be able to finish a match.
        connection = db.connection()
        has_checkpoint_table = connection.dialect.has_table(connection, "match_checkpoints")
        if has_checkpoint_table:
            checkpoint = db.query(MatchCheckpoint).filter(MatchCheckpoint.game_id == state.id).first()
            if checkpoint is not None:
                checkpoint.status = "finished"
                checkpoint.seq = int(state.snapshot(show_private=True).get("seq") or len(state.events))
                checkpoint.day = state.day
                checkpoint.phase = state.phase.value
                checkpoint.truth_state = _clean(state.snapshot(show_private=True))
                checkpoint.public_state = _clean(state.snapshot(show_private=False))
                checkpoint.cursor = {
                    **dict(checkpoint.cursor or {}),
                    "last_event_seq": checkpoint.seq,
                    "decision_count": len(state.decision_records),
                    "decision_ids": [r.id for r in state.decision_records],
                }


def dispatch_match_analysis_outbox(*, limit: int = 50) -> int:
    """Relay committed analysis events into the durable Analysis Job table."""
    init_db()
    rejected = []
    with write_transaction(SessionLocal) as db:
        events = (
            db.query(OutboxEvent)
            .filter_by(aggregate_type="match", event_type="match.analysis.requested", status="pending")
            .order_by(OutboxEvent.created_at, OutboxEvent.id)
            .with_for_update(skip_locked=True)
            .limit(max(1, limit))
            .all()
        )
        if not events:
            return 0
        # The generic outbox has no FK. A partial restore may leave an event
        # without a finished source. Never acknowledge it or poison the batch.
        finished = {
            mid
            for (mid,) in db.query(Game.id)
            .filter(Game.id.in_({event.aggregate_id for event in events}), Game.status == "finished")
            .order_by(Game.id)
            .with_for_update()
        }
        for event in events:
            game_id = event.aggregate_id
            event.attempts = int(event.attempts or 0) + 1
            if game_id not in finished:
                event.status = "failed"
                event.last_error = _MISSING_FINISHED_MATCH
                rejected.append((game_id, event.id))
                continue
            _ensure_track_c_post_game_job_row(db, game_id, source="outbox_relay")
            event.status = "published"
            event.last_error = ""
            event.published_at = _now()
    for game_id, event_id in rejected:
        emit("analysis.dispatch_failed", match_id=game_id, event_id=event_id, status=_MISSING_FINISHED_MATCH)
    return len(events) - len(rejected)


def reconcile_finished_match_analysis(*, limit: int = 100) -> int:
    """Repair finished games missing either side of the analysis boundary."""
    init_db()
    with write_transaction(SessionLocal) as db:
        rows = (
            db.query(Game)
            .outerjoin(TrackCPostGameJob, TrackCPostGameJob.game_id == Game.id)
            .outerjoin(
                OutboxEvent,
                and_(
                    OutboxEvent.aggregate_type == "match",
                    OutboxEvent.aggregate_id == Game.id,
                    OutboxEvent.event_type == "match.analysis.requested",
                ),
            )
            .filter(
                Game.status == "finished",
                or_(
                    TrackCPostGameJob.id.is_(None),
                    OutboxEvent.id.is_(None),
                    and_(OutboxEvent.status == "failed", OutboxEvent.last_error == _MISSING_FINISHED_MATCH),
                ),
            )
            .order_by(Game.finished_at.asc(), Game.id.asc())
            .with_for_update(of=Game, skip_locked=True)
            .limit(max(1, limit))
            .all()
        )
        for game in rows:
            _ensure_track_c_post_game_job_row(db, game.id, source="reconciler")
            _ensure_match_analysis_outbox(db, game.id, source="reconciler")
        return len(rows)
