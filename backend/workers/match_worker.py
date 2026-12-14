from __future__ import annotations

import logging
import os
import signal
import socket
import threading
import time
import uuid

from backend.application.matches.executor import MatchExecutor
from backend.application.matches.executor import worker_poll_interval
from backend.application.matches.repository import MatchJobRepository
from backend.core.config import validate_production_configuration
from backend.core.telemetry import emit
from backend.db.database import init_db
from backend.workers.polling import run_loop

logger = logging.getLogger(__name__)


class MatchWorker:
    def __init__(self, worker_id: str | None = None) -> None:
        self.worker_id = worker_id or f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self.repository = MatchJobRepository()
        self.lease_seconds = max(10, int(os.getenv("MATCH_LEASE_SECONDS", "600")))
        self.executor = MatchExecutor(self.repository, worker_id=self.worker_id, lease_seconds=self.lease_seconds)
        self.stop_event = threading.Event()

    def stop(self, *_args) -> None:
        self.stop_event.set()

    def run_forever(self) -> None:
        validate_production_configuration()
        init_db()
        logger.info("Match worker %s started", self.worker_id)
        poll_interval = worker_poll_interval()
        recovery_interval = max(1.0, float(os.getenv("MATCH_LEASE_RECOVERY_SECONDS", "30")))
        next_recovery = 0.0

        def poll():
            nonlocal next_recovery
            now = time.monotonic()
            if now >= next_recovery:
                expired = self.repository.fail_expired_leases()
                if expired:
                    logger.warning("Processed %s expired match worker leases", expired)
                next_recovery = now + recovery_interval
            job = self.repository.claim_next(self.worker_id, lease_seconds=self.lease_seconds)
            if job is None:
                return False
            try:
                self.executor.execute(job)
            except Exception as exc:
                logger.error("Match %s failed (%s)", job.game_id, type(exc).__name__)
                emit("match.failed", match_id=job.game_id, attempt=job.attempts)
                self.repository.fail(
                    job.id,
                    self.worker_id,
                    type(exc).__name__,
                    retryable=not isinstance(exc, ValueError),
                    attempt=job.attempts,
                )
            return True

        run_loop(self.stop_event, poll, poll_interval, "match")


def main() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    worker = MatchWorker()
    signal.signal(signal.SIGTERM, worker.stop)
    signal.signal(signal.SIGINT, worker.stop)
    worker.run_forever()


if __name__ == "__main__":
    main()
