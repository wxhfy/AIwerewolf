from __future__ import annotations

import asyncio
import re
import time
import uuid

from fastapi import FastAPI
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.responses import Response

from backend.core import telemetry
from backend.core.config import Settings


class RequestContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        incoming = request.headers.get("x-request-id", "").strip()
        request_id = incoming if re.fullmatch(r"[a-zA-Z0-9._-]{1,128}", incoming) else str(uuid.uuid4())
        request.state.request_id = request_id
        token = telemetry.request_id.set(request_id)
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Request-ID"] = request_id
            response.headers["X-Process-Time-Ms"] = f"{(time.perf_counter() - started) * 1000:.2f}"
            return response
        finally:
            elapsed = time.perf_counter() - started
            route = getattr(request.scope.get("route"), "path", "unmatched")
            method = (
                request.method
                if request.method in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
                else "other"
            )
            if route not in {"/metrics", "/api/v1/health/live", "/api/v1/health/ready"}:
                telemetry.requests.labels(method, route, str(status)).inc()
                telemetry.latency.labels(method, route).observe(elapsed)
                telemetry.emit(
                    "http.completed", route=route, method=method, status=status, elapsed_ms=round(elapsed * 1000, 2)
                )
            telemetry.request_id.reset(token)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        return response


class RequestBodyLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, max_bytes: int) -> None:
        super().__init__(app)
        self.max_bytes = max_bytes

    async def dispatch(self, request: Request, call_next) -> Response:
        content_length = request.headers.get("content-length")
        try:
            too_large = bool(content_length and int(content_length) > self.max_bytes)
        except ValueError:
            too_large = False
        if too_large:
            return JSONResponse(
                status_code=413,
                content={"detail": "Request body too large", "code": "request_body_too_large"},
            )
        return await call_next(request)


def _reject(policy: str, delay: int, limit: int):
    telemetry.limited.labels(policy).inc()
    return JSONResponse(
        status_code=429,
        content={"detail": "请求较多，请稍后再试", "code": "rate_limit_exceeded", "policy": policy},
        headers={"Retry-After": str(delay), "X-RateLimit-Limit": str(limit), "X-RateLimit-Remaining": "0"},
    )


class StreamCapacity:
    """Hold capacity until the ASGI response body finishes, including disconnects."""

    def __init__(self, app, *, maximum: int):
        self.app = app
        self.maximum = maximum
        self.active = 0

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not re.fullmatch(r"/api/matches/[^/]+/stream", scope["path"]):
            return await self.app(scope, receive, send)
        if self.active >= self.maximum:
            return await _reject("stream", 3, self.maximum)(scope, receive, send)
        self.active += 1
        telemetry.streams.inc()
        try:
            await self.app(scope, receive, send)
        finally:
            self.active -= 1
            telemetry.streams.dec()


class RedisRateLimitMiddleware(BaseHTTPMiddleware):
    """Separate fixed windows for new matches, commands and reads. One bounded fallback per API process."""

    def __init__(self, app, *, redis_url: str, requests: int, window_seconds: int, starts: int = 0, writes: int = 0):
        super().__init__(app)
        self.redis_url = redis_url
        self.window_seconds = window_seconds
        self.limits = {"read": requests, "write": writes or requests, "start": starts or writes or requests}
        self._client = None
        self._retry_at = 0.0
        self._local = {}
        self._bucket = None

    def _consume(self, key):
        pipeline = self._client.pipeline()
        pipeline.incr(key)
        pipeline.expire(key, self.window_seconds + 1, nx=True)
        return int(pipeline.execute()[0])

    async def _count(self, key, bucket):
        # The local window also mirrors successful Redis requests so a failure doesn't reset a hot client.
        if self._bucket != bucket:
            self._bucket = bucket
            self._local.clear()
        local_key = key if key in self._local or len(self._local) < 8192 else "overflow:" + key.split(":")[1]
        count = self._local.get(local_key, 0) + 1
        self._local[local_key] = count
        if self.redis_url:
            if time.monotonic() >= self._retry_at:
                try:
                    if self._client is None:
                        from backend.infrastructure.messaging.match_notifications import redis_client

                        self._client = redis_client(self.redis_url)
                    shared = await asyncio.to_thread(self._consume, key)
                    if self._bucket == bucket and local_key == key:
                        # Never forget usage observed on other instances during a Redis restart.
                        # A late reply must not lower a newer observation or leak into the next window.
                        self._local[key] = max(self._local[key], shared)
                        return max(count, shared)
                    return shared
                except Exception:
                    self._retry_at = time.monotonic() + 2
            telemetry.degraded.labels("rate_limit").inc()
        return count

    async def dispatch(self, request: Request, call_next) -> Response:
        path = request.url.path.rstrip("/")
        if (
            not path.startswith("/api/")
            or path in {"/api/health", "/api/v1/health/ready", "/api/v1/health/live"}
            or request.method == "OPTIONS"
        ):
            return await call_next(request)
        policy = "read"
        if request.method not in ("GET", "HEAD"):
            policy = "write"
            if path in {"/api/games", "/api/v1/tables", "/api/rooms"} or path.endswith(
                ("/start", "/games", "/prepare", "/retry", "/cycle", "/dream", "/branches")
            ):
                policy = "start"
        limit = self.limits[policy]
        if not limit:
            return await call_next(request)
        identity = request.client.host if request.client else "unknown"
        now = int(time.time())
        bucket = now // self.window_seconds
        count = await self._count(f"werewolf:{policy}:{identity}:{bucket}", bucket)
        if count > limit:
            return _reject(policy, self.window_seconds - now % self.window_seconds, limit)
        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(limit)
        response.headers["X-RateLimit-Remaining"] = str(max(0, limit - count))
        return response


def install_middleware(app: FastAPI, config: Settings) -> None:
    app.add_middleware(StreamCapacity, maximum=config.max_live_streams)
    app.add_middleware(RequestBodyLimitMiddleware, max_bytes=config.max_request_body_bytes)
    app.add_middleware(
        RedisRateLimitMiddleware,
        redis_url=config.redis_url,
        requests=config.rate_limit_requests,
        starts=config.rate_limit_start_requests,
        writes=config.rate_limit_write_requests,
        window_seconds=config.rate_limit_window_seconds,
    )
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RequestContextMiddleware)
