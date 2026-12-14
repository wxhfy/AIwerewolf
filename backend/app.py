from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import Depends
from fastapi import FastAPI
from fastapi import HTTPException
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware

from backend.core.config import settings
from backend.core.config import validate_production_configuration
from backend.core.errors import install_exception_handlers
from backend.core.middleware import install_middleware
from backend.core.security import actor_from_authorization
from backend.db.database import init_db
from backend.interfaces.http.analysis_api import router as analysis_api_router
from backend.interfaces.http.api_v1 import router as api_v1_router
from backend.interfaces.http.games import router as games_router
from backend.interfaces.http.match_stream import router as match_stream_router
from backend.interfaces.http.ownership import require_play_owner
from backend.interfaces.http.personas import router as personas_router
from backend.interfaces.http.research import router as research_router
from backend.interfaces.http.reviews import router as reviews_router
from backend.interfaces.http.rooms import router as rooms_router
from backend.interfaces.http.statistics import router as statistics_router
from backend.interfaces.http.system import router as system_router
from backend.interfaces.http.tables import router as tables_router


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    validate_production_configuration()
    _initialize_database()
    yield


app = FastAPI(title=settings.app_name, version=settings.app_version, lifespan=_lifespan)


class ApiAuthenticationMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        auth_mode = os.getenv("AUTH_MODE", settings.auth_mode).strip().lower()
        if auth_mode == "disabled" or not request.url.path.startswith("/api/"):
            return await call_next(request)
        if request.url.path in {"/api/v1/health/live", "/api/v1/health/ready", "/api/health"}:
            return await call_next(request)
        try:
            actor = actor_from_authorization(request.headers.get("authorization"))
            request.state.actor = actor
            if (
                request.query_params.get("show_private", "false").lower() == "true"
                or (request.url.path.endswith("/rooms/snapshot"))
                or request.query_params.get("moderator", "false").lower() == "true"
            ):
                if "moderator" not in actor.roles:
                    from fastapi.responses import JSONResponse

                    return JSONResponse(status_code=403, content={"detail": "Moderator role required"})
        except HTTPException as exc:
            from fastapi.responses import JSONResponse

            return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
        return await call_next(request)


app.add_middleware(ApiAuthenticationMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=settings.cors_allow_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)
install_middleware(app, settings)
install_exception_handlers(app)
for router in (
    api_v1_router,
    analysis_api_router,
    match_stream_router,
    tables_router,
    system_router,
    games_router,
    statistics_router,
    reviews_router,
    research_router,
    personas_router,
    rooms_router,
):
    app.include_router(router, dependencies=[Depends(require_play_owner)])
if settings.metrics_enabled:
    from backend.core.telemetry import metrics_response

    app.get("/metrics", include_in_schema=False)(metrics_response)


def _initialize_database() -> None:
    init_db()
