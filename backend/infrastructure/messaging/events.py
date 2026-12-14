"""Opt-in broker contracts. Local analysis dispatch uses a separate database event."""

from uuid import NAMESPACE_URL
from uuid import uuid5

from backend.core.config import _bool_env
from backend.db.models import OutboxEvent

MATCH_COMPLETED = "match.completed.v1"
ANALYSIS_COMPLETED = "analysis.completed.v1"
EVENT_TYPES = (MATCH_COMPLETED, ANALYSIS_COMPLETED)


def enqueue(db, kind: str, match_id: str) -> str | None:
    """One lifecycle fact per match and event type, in the caller's transaction."""
    if not _bool_env("KAFKA_EVENTS_ENABLED", False):
        return None
    if kind not in EVENT_TYPES:
        raise ValueError("Unknown lifecycle event")
    key = str(uuid5(NAMESPACE_URL, f"aiwerewolf/{match_id}/{kind}"))
    if db.get(OutboxEvent, key) is None:
        db.add(OutboxEvent(id=key, aggregate_type="match", aggregate_id=match_id, event_type=kind, payload={}))
        db.flush()
    return key
