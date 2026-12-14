from __future__ import annotations

import os
import time
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from backend.core import telemetry


def redis_client(url):
    from redis import Redis
    from redis.backoff import NoBackoff
    from redis.retry import Retry

    return Redis.from_url(
        url,
        decode_responses=True,
        socket_connect_timeout=0.2,
        socket_timeout=0.25,
        retry=Retry(NoBackoff(), 0),
        max_connections=64,
    )


def _channel(match_id: str) -> str:
    return f"matches:{match_id}:updated"


@dataclass
class MatchSubscription:
    client: Any
    pubsub: Any

    async def wait(self, timeout: float) -> bool:
        message = await self.pubsub.get_message(ignore_subscribe_messages=True, timeout=timeout)
        return message is not None

    async def close(self) -> None:
        with suppress(Exception):
            await self.pubsub.aclose()
        with suppress(Exception):
            await self.client.aclose()


class MatchNotificationBus:
    """Redis only wakes readers. Never wait for a broken publisher on each event."""

    def __init__(self, url: str | None = None) -> None:
        self.url = (url if url is not None else os.getenv("REDIS_URL", "")).strip()
        self._publisher: Any = None
        self._retry_at = 0.0

    def publish(self, match_id: str, seq: int) -> None:
        if not self.url or time.monotonic() < self._retry_at:
            return
        try:
            if self._publisher is None:
                self._publisher = redis_client(self.url)
            self._publisher.publish(_channel(match_id), str(seq))
        except Exception:
            self._retry_at = time.monotonic() + 2
            telemetry.emit("redis.publish_unavailable", match_id=match_id)

    async def subscribe(self, match_id: str) -> MatchSubscription | None:
        if not self.url:
            return None
        subscription = None
        try:
            from redis.asyncio import Redis
            from redis.asyncio.retry import Retry
            from redis.backoff import NoBackoff

            client = Redis.from_url(
                self.url,
                decode_responses=True,
                socket_connect_timeout=0.2,
                socket_timeout=3,
                retry=Retry(NoBackoff(), 0),
            )
            subscription = MatchSubscription(client=client, pubsub=client.pubsub())
            await subscription.pubsub.subscribe(_channel(match_id))
            return subscription
        except Exception:
            if subscription:
                await subscription.close()
            telemetry.degraded.labels("subscribe").inc()
            return None

    def health(self) -> str:
        if not self.url:
            return "disabled"
        try:
            if self._publisher is None:
                self._publisher = redis_client(self.url)
            if self._publisher.ping():
                return "ok"
        except Exception:
            pass
        return "error: unavailable"


match_notifications = MatchNotificationBus()
