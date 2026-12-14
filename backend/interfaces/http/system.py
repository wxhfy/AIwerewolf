from __future__ import annotations

from fastapi import APIRouter

from backend.core.config import settings
from backend.infrastructure.messaging.match_notifications import match_notifications

router = APIRouter(tags=["system"])


@router.get("/api/health")
def health():
    """Health check — verifies DB and LLM connectivity."""
    import os

    from backend.db.database import engine

    result: dict = {"status": "ok", "checks": {}}

    # DB check
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql("SELECT 1")
        result["checks"]["database"] = "ok"
    except Exception:
        result["checks"]["database"] = "error: unavailable"
        result["status"] = "degraded"

    # LLM check
    provider = os.getenv("LLM_PROVIDER", "unset")
    result["checks"]["llm_provider"] = provider
    redis_status = match_notifications.health()
    result["checks"]["redis"] = redis_status
    if redis_status.startswith("error:"):
        result["status"] = "degraded"
    result["checks"]["strict_mode"] = os.getenv("AIWEREWOLF_STRICT_MODE", "false")
    result["version"] = settings.app_version

    return result


@router.get("/")
def index():
    """Backend root — the UI lives in the Next.js app on port 3001."""
    return {
        "message": "AI Werewolf backend is running.",
        "ui": "http://localhost:3001",
        "docs": "/docs",
    }
