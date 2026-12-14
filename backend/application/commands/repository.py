"""One command, one durable outcome. Serialize with the snapshot writer on the job row."""

from sqlalchemy import func
from sqlalchemy import text

from backend.application.commands.contracts import MatchCommandRequest
from backend.application.matches.repository import MatchJobRepository
from backend.core.errors import NotImplementedServiceError
from backend.core.errors import ServiceError
from backend.db.database import SessionLocal
from backend.db.models import GameSnapshot
from backend.db.models import MatchCommand
from backend.db.models import MatchJob
from backend.db.models import OutboxEvent


class MatchCommandRepository:
    def submit(self, match_id: str, request: MatchCommandRequest, actor_id: str) -> dict:
        kind = request.type.value
        if kind == "cancel":
            raise NotImplementedServiceError("Cancellation is not implemented", code="match_cancel_not_implemented")
        with SessionLocal.begin() as db:
            if db.get_bind().dialect.name == "sqlite":
                db.execute(text("BEGIN IMMEDIATE"))
            else:
                # The same command_id must be serialized even across different matches.
                db.execute(
                    text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": "command/" + request.command_id}
                )
            job = db.query(MatchJob).filter_by(game_id=match_id).with_for_update().first()
            if job is None:
                raise ServiceError(404, "http_404", "Match not found")
            row = db.get(MatchCommand, request.command_id)
            if row is not None:
                if (row.actor_id, row.match_id, row.command_type, row.expected_seq, row.payload) != (
                    actor_id,
                    match_id,
                    kind,
                    request.expected_seq,
                    request.payload,
                ):
                    raise ServiceError(409, "http_409", "command_id was already used for a different command")
                return self._to_dict(row)
            if request.expected_seq is not None:
                latest = db.query(func.max(GameSnapshot.seq)).filter(GameSnapshot.game_id == match_id).scalar() or 0
                if latest != request.expected_seq:
                    raise ServiceError(
                        409,
                        "http_409",
                        "Snapshot sequence conflict",
                        extra={"expected": request.expected_seq, "actual": latest},
                    )
            try:
                result = MatchJobRepository.apply_control(db, job, "paused" if kind == "pause" else "running")
            except RuntimeError as exc:
                raise ServiceError(409, "http_409", str(exc)) from None
            row = MatchCommand(
                id=request.command_id,
                match_id=match_id,
                command_type=kind,
                actor_id=actor_id,
                expected_seq=request.expected_seq,
                payload=request.payload,
                status="completed",
                result=result,
            )
            db.add(row)
            # Local command audit is final in this transaction, with no remote delivery outstanding.
            db.add(
                OutboxEvent(
                    aggregate_type="match",
                    aggregate_id=match_id,
                    event_type=f"match.command.{kind}.completed",
                    payload={"command_id": row.id, "result": result},
                    status="recorded",
                )
            )
            db.flush()
            return self._to_dict(row)

    @staticmethod
    def _to_dict(row: MatchCommand) -> dict:
        return {
            "command_id": row.id,
            "match_id": row.match_id,
            "type": row.command_type,
            "status": row.status,
            "result": dict(row.result or {}),
            "error": row.error,
        }
