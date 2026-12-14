"""Publish lifecycle facts with bounded broker waits and at-least-once delivery."""

from __future__ import annotations

import json
import os
import signal
import threading
from datetime import datetime
from datetime import timedelta
from datetime import timezone

from sqlalchemy.orm import aliased

from backend.core.retry import retry_delay
from backend.core.telemetry import emit
from backend.db.database import SessionLocal
from backend.db.database import init_db
from backend.db.models import OutboxEvent
from backend.db.transactions import write_transaction
from backend.infrastructure.messaging.events import ANALYSIS_COMPLETED
from backend.infrastructure.messaging.events import EVENT_TYPES
from backend.infrastructure.messaging.events import MATCH_COMPLETED
from backend.workers.polling import run_loop


def relay_one(send) -> bool:
    now = datetime.now(timezone.utc)
    with write_transaction(SessionLocal) as db:
        query = db.query(OutboxEvent).filter(
            OutboxEvent.status == "pending", OutboxEvent.event_type.in_(EVENT_TYPES), OutboxEvent.available_at <= now
        )
        # A different relay may be waiting for the match ACK or backing off on that row.
        prior = aliased(OutboxEvent)
        pending_match = (
            db.query(prior)
            .filter(
                prior.aggregate_id == OutboxEvent.aggregate_id,
                prior.event_type == MATCH_COMPLETED,
                prior.status != "published",
            )
            .exists()
        )
        query = query.filter((OutboxEvent.event_type != ANALYSIS_COMPLETED) | ~pending_match)
        if db.bind.dialect.name == "postgresql":
            query = query.with_for_update(skip_locked=True)
        event = query.order_by(OutboxEvent.available_at, OutboxEvent.created_at).first()
        if event is None:
            return False
        envelope = {
            "event_id": event.id,
            "event_type": event.event_type,
            "match_id": event.aggregate_id,
            "created_at": event.created_at.replace(tzinfo=timezone.utc).isoformat(),
        }
        event.attempts += 1
        try:
            send(event.aggregate_id, envelope)
        except Exception as exc:
            event.last_error = type(exc).__name__
            event.available_at = datetime.now(timezone.utc) + timedelta(seconds=retry_delay(event.attempts))
        else:
            event.published_at = datetime.now(timezone.utc)
            event.status = "published"
            event.last_error = ""
        status = event.status
        attempts = event.attempts
    emit(
        "kafka.delivery", event_id=envelope["event_id"], match_id=envelope["match_id"], status=status, attempt=attempts
    )
    return True


class KafkaSender:
    def __init__(self, brokers: str, topic: str):
        from confluent_kafka import Producer

        self.topic = topic
        self.producer = Producer(
            {
                "bootstrap.servers": brokers,
                "enable.idempotence": True,
                "acks": "all",
                "delivery.timeout.ms": 4000,
                "request.timeout.ms": 2000,
                "socket.timeout.ms": 3000,
                "allow.auto.create.topics": False,
                "client.id": "werewolf-relay",
            }
        )

    def __call__(self, key, envelope):
        results = []
        self.producer.produce(
            self.topic,
            key=key.encode(),
            value=json.dumps(envelope).encode(),
            on_delivery=lambda err, _message: results.append(err),
        )
        if self.producer.flush(5) or not results:
            raise TimeoutError("Kafka acknowledgement timeout")
        if results[0] is not None:
            raise RuntimeError("Kafka rejected delivery")


def main():
    sender = KafkaSender(os.environ["KAFKA_BOOTSTRAP_SERVERS"], os.getenv("KAFKA_TOPIC", "werewolf.lifecycle.v1"))
    init_db()
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    run_loop(stop, lambda: relay_one(sender), 0.5, "kafka")


if __name__ == "__main__":
    main()
