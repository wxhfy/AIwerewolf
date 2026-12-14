"""Worker polling. A temporary database outage must not spend the job retry budget."""

import logging

from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeout

from backend.core.retry import retry_delay
from backend.core.telemetry import emit
from backend.core.worker_health import mark_alive

logger = logging.getLogger(__name__)


def run_loop(stop, poll, seconds: float, role: str):
    failures = 0
    while not stop.is_set():
        try:
            processed = poll()
        except (DBAPIError, PoolTimeout) as exc:
            failures += 1
            delay = retry_delay(failures, 30)
            logger.warning("%s database %s, next poll in %.1fs", role, type(exc).__name__, delay)
            emit("worker.database_retry", status=role, attempt=failures)
            stop.wait(delay)
            continue
        failures = 0
        mark_alive()
        if not processed:
            stop.wait(seconds)
