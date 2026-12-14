import asyncio

from backend.core.middleware import RedisRateLimitMiddleware


def test_redis_loss_and_recovery_do_not_reset_known_in_window_usage(monkeypatch):
    async def run():
        limiter = RedisRateLimitMiddleware(None, redis_url="redis://unused", requests=6, window_seconds=60)
        # The first response includes four prior calls via other API instances. The second
        # request hits local fallback. After the breaker closes, Redis has lost its keys.
        responses = iter([5, None, 1, 1])

        def consume(key):
            response = next(responses)
            if response is None:
                raise ConnectionError
            return response

        monkeypatch.setattr(limiter, "_consume", consume)
        key = "werewolf:read:localhost:1"
        assert await limiter._count(key, 1) == 5
        assert await limiter._count(key, 1) == 6
        limiter._retry_at = 0
        assert await limiter._count(key, 1) == 7
        assert await limiter._count("werewolf:read:localhost:2", 2) == 1

    asyncio.run(run())
