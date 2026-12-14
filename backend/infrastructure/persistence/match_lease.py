"""Check ownership inside the same transaction that writes a match fact."""

from dataclasses import dataclass

from backend.db.models import MatchJob
from backend.infrastructure.persistence.common import _comparable_utc
from backend.infrastructure.persistence.common import _now


@dataclass(frozen=True)
class MatchLease:
    job_id: str
    worker_id: str
    attempt: int | None = None

    def lock(self, db, game_id: str) -> MatchJob:
        job = (
            db.query(MatchJob)
            .filter_by(id=self.job_id, game_id=game_id, worker_id=self.worker_id, status="running")
            .with_for_update()
            .first()
        )
        if (
            job is None
            or (self.attempt is not None and job.attempts != self.attempt)
            or not job.lease_expires_at
            or _comparable_utc(job.lease_expires_at) <= _now()
        ):
            raise RuntimeError(f"Worker {self.worker_id} no longer owns match job {self.job_id}")
        return job
