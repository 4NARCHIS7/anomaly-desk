"""FastAPI entrypoint for AnomalyDesk."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from backend.app import APP_NAME, APP_VERSION
from backend.app.api.routers import analytics, anomalies, overview, sandboxes
from backend.app.config import Settings
from backend.app.db import build_async_engine, build_session_factory, check_database_ready

DBReadinessProbe = Callable[[], Awaitable[bool]]


class HealthResponse(BaseModel):
    """Liveness endpoint contract."""

    status: Literal["ok"]
    service: str
    version: str
    env: str


class ReadinessResponse(BaseModel):
    """Readiness endpoint contract including PostgreSQL connectivity."""

    status: Literal["ok", "degraded"]
    service: str
    version: str
    database: Literal["connected", "unavailable"]


def create_app(
    settings: Settings | None = None,
    db_probe: DBReadinessProbe | None = None,
) -> FastAPI:
    """Create and wire the AnomalyDesk FastAPI application."""
    cfg = settings or Settings()
    logging.basicConfig(
        level=getattr(logging, cfg.app_log_level),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    engine = build_async_engine(cfg)
    session_factory = build_session_factory(engine)
    probe: DBReadinessProbe = db_probe or (lambda: check_database_ready(engine))

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.settings = cfg
        application.state.engine = engine
        application.state.session_factory = session_factory
        try:
            yield
        finally:
            await engine.dispose()

    application = FastAPI(
        title="AnomalyDesk API",
        version=APP_VERSION,
        description=(
            "Deterministic business metrics anomaly investigation and safe HITL "
            "approval plane for Russian e-commerce (WB/Ozon) and B2B analytics."
        ),
        lifespan=lifespan,
    )

    @application.get("/health", response_model=HealthResponse, tags=["system"])
    async def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            service=APP_NAME,
            version=APP_VERSION,
            env=cfg.app_env,
        )

    @application.get(
        "/health/ready",
        response_model=ReadinessResponse,
        responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadinessResponse}},
        tags=["system"],
    )
    async def health_ready() -> JSONResponse:
        is_ready = await probe()
        payload = ReadinessResponse(
            status="ok" if is_ready else "degraded",
            service=APP_NAME,
            version=APP_VERSION,
            database="connected" if is_ready else "unavailable",
        )
        code = status.HTTP_200_OK if is_ready else status.HTTP_503_SERVICE_UNAVAILABLE
        return JSONResponse(status_code=code, content=payload.model_dump())

    application.include_router(overview.router)
    application.include_router(anomalies.router)
    application.include_router(analytics.router)
    application.include_router(sandboxes.router)

    return application


app = create_app()
