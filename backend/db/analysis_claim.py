"""Fence every derived write with the current analysis claim, outside provider calls."""

from contextlib import contextmanager
from contextvars import ContextVar
from threading import Event
from threading import Thread

from sqlalchemy.exc import SQLAlchemyError

from backend.db.models import TrackCPostGameJob

_active = ContextVar("analysis_claim", default=None)


def guard_analysis_write(db):
    claim = _active.get()
    if not claim:
        return
    mid, token = claim
    job = (
        db.query(TrackCPostGameJob.id)
        .filter_by(game_id=mid, status="running", claim_token=token)
        .with_for_update()
        .first()
    )
    if not job:
        raise RuntimeError("Analysis ownership changed")


@contextmanager
def analysis_claim(mid, token, lifetime):
    from backend.infrastructure.persistence.analysis_jobs import refresh_analysis_claim

    done = Event()

    def heartbeat():
        while not done.wait(max(1, min(lifetime / 3, 30))):
            try:
                from backend.core.worker_health import mark_alive

                mark_alive()
                if not refresh_analysis_claim(mid, token):
                    return
            except SQLAlchemyError:
                # The next write still has to pass the owner check in its own transaction.
                continue

    reset = _active.set((mid, token))
    thread = Thread(target=heartbeat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        _active.reset(reset)
        thread.join(timeout=1)
