"""Low-cardinality HTTP metrics, durable queue gauges and a separate safe event stream."""

from __future__ import annotations

import json
import logging
import os
import re
from contextvars import ContextVar
from datetime import datetime
from datetime import timezone
from functools import lru_cache
from logging.handlers import RotatingFileHandler

from prometheus_client import CONTENT_TYPE_LATEST
from prometheus_client import CollectorRegistry
from prometheus_client import Counter
from prometheus_client import Gauge
from prometheus_client import Histogram
from prometheus_client import generate_latest
from prometheus_client.core import GaugeMetricFamily
from sqlalchemy import func
from starlette.responses import Response

registry = CollectorRegistry()
requests = Counter("werewolf_http_requests", "HTTP requests", ["method", "route", "status"], registry=registry)
latency = Histogram(
    "werewolf_http_response_seconds",
    "Time to response headers",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
    registry=registry,
)
streams = Gauge("werewolf_streams_active", "Active live match streams in this API process", registry=registry)
limited = Counter("werewolf_rate_limited", "Rejected requests", ["policy"], registry=registry)
degraded = Counter(
    "werewolf_redis_fallback", "Redis operations that fell back locally", ["operation"], registry=registry
)
log_errors = Counter("werewolf_log_errors", "Service event file open failures", registry=registry)
request_id = ContextVar("request_id", default="")


@lru_cache(maxsize=4)
def _sink(path: str):
    # Use a distinct path per service process. Alloy reads only the active files.
    sink = RotatingFileHandler(path, maxBytes=16 * 1024 * 1024, backupCount=3, encoding="utf-8")
    sink.setFormatter(logging.Formatter("%(message)s"))
    return sink


def emit(
    event: str,
    *,
    match_id="",
    job_id="",
    event_id="",
    status="",
    attempt=None,
    elapsed_ms=None,
    route="",
    method="",
    count=None,
):
    path = os.getenv("SERVICE_EVENT_LOG", "")
    if not path:
        return
    data = {"timestamp": datetime.now(timezone.utc).isoformat(), "event": event}
    for key, value in (
        ("match_id", match_id),
        ("job_id", job_id),
        ("event_id", event_id),
        ("request_id", request_id.get()),
    ):
        if value and re.fullmatch(r"[A-Fa-f0-9-]{32,36}", str(value)):
            data[key] = value
    for key, value in (
        ("status", status),
        ("attempt", attempt),
        ("elapsed_ms", elapsed_ms),
        ("route", route),
        ("method", method),
        ("count", count),
    ):
        if value is not None and value != "":
            data[key] = value
    try:
        _sink(path).handle(
            logging.LogRecord("werewolf.events", logging.INFO, "", 0, json.dumps(data, separators=(",", ":")), (), None)
        )
    except OSError:
        log_errors.inc()


class QueueCollector:
    """Read cross-process job counts only at scrape time. Never label by a match, room or player."""

    def collect(self):
        from backend.db.database import SessionLocal
        from backend.db.models import AgentDecision
        from backend.db.models import DecisionEvaluation
        from backend.db.models import MatchJob
        from backend.db.models import OutboxEvent
        from backend.db.models import TrackCPostGameJob

        queues = GaugeMetricFamily("werewolf_queue_jobs", "Durable jobs", labels=["queue", "status"])
        retries = GaugeMetricFamily("werewolf_retry_jobs", "Waiting after an unsuccessful attempt", labels=["queue"])
        age = GaugeMetricFamily(
            "werewolf_oldest_pending_seconds", "Time since oldest waiting job was created", labels=["queue"]
        )
        quality = GaugeMetricFamily(
            "werewolf_recent_decisions", "Last 500 persisted decisions by measure", labels=["measure"]
        )
        ok = GaugeMetricFamily("werewolf_collector_up", "Database metrics could be read")
        try:
            with SessionLocal() as db:
                for queue, model, states, waiting in (
                    ("match", MatchJob, ("queued", "running", "failed", "completed"), "queued"),
                    ("analysis", TrackCPostGameJob, ("pending", "running", "failed", "completed"), "pending"),
                    ("kafka", OutboxEvent, ("pending", "failed", "published"), "pending"),
                ):
                    query = db.query(model.status, func.count(), func.min(model.created_at)).group_by(model.status)
                    if queue == "kafka":
                        from backend.infrastructure.messaging.events import EVENT_TYPES

                        query = query.filter(model.event_type.in_(EVENT_TYPES))
                    values = {state: (n, first) for state, n, first in query}
                    for state in states:
                        queues.add_metric([queue, state], values.get(state, (0, None))[0])
                    retry = db.query(model).filter(model.status == waiting, model.attempts > 0)
                    if queue == "kafka":
                        retry = retry.filter(model.event_type.in_(EVENT_TYPES))
                    elif queue == "match":
                        retry = retry.filter(model.control_state != "paused")
                    retries.add_metric([queue], retry.count())
                    first = values.get(waiting, (0, None))[1]
                    if queue == "match":
                        first = (
                            db.query(func.min(model.created_at))
                            .filter(model.status == waiting, model.control_state != "paused")
                            .scalar()
                        )
                    seconds = (
                        (datetime.now(timezone.utc) - first.replace(tzinfo=timezone.utc)).total_seconds()
                        if first
                        else 0
                    )
                    age.add_metric([queue], max(0, seconds))
                recent = (
                    db.query(
                        AgentDecision.id,
                        AgentDecision.latency_ms,
                        AgentDecision.decision_metadata["fallback_used"].as_boolean(),
                    )
                    .order_by(AgentDecision.created_at.desc())
                    .limit(500)
                    .all()
                )
                quality.add_metric(["recorded"], len(recent))
                quality.add_metric(["fallback"], sum(bool(row[2]) for row in recent))
                evaluated = (
                    db.query(DecisionEvaluation.decision_id)
                    .filter(DecisionEvaluation.decision_id.in_([r[0] for r in recent]))
                    .distinct()
                    .count()
                )
                quality.add_metric(["evaluated"], evaluated)
                times = [r[1] for r in recent if r[1] is not None]
                model_time = GaugeMetricFamily(
                    "werewolf_decision_mean_seconds", "Mean recorded decision latency in last 500 decisions"
                )
                if times:
                    model_time.add_metric([], sum(times) / len(times) / 1000)
            yield queues
            yield retries
            yield age
            yield quality
            yield model_time
            ok.add_metric([], 1)
        except Exception:
            ok.add_metric([], 0)
        yield ok


registry.register(QueueCollector())


def metrics_response():
    return Response(
        generate_latest(registry), headers={"Content-Type": CONTENT_TYPE_LATEST, "Cache-Control": "no-store"}
    )
