"""FastAPI entrypoint for AnomalyDesk."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.app import APP_NAME, APP_VERSION
from backend.app.ai.budget import IpHourlyRateLimiter
from backend.app.api.routers import (
    ai,
    analytics,
    anomalies,
    integrations,
    overview,
    runtime,
    sandboxes,
)
from backend.app.config import Settings
from backend.app.db import build_async_engine, build_session_factory, check_database_ready
from backend.app.integrations.sse import SseHub

DBReadinessProbe = Callable[[], Awaitable[bool]]
DEFAULT_EVAL_REPORT_PATH = Path(__file__).resolve().parents[2] / "eval" / "latest_report.json"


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
    eval_report_path: Path | None = None,
    enable_sse_listener: bool | None = None,
) -> FastAPI:
    """Create and wire the AnomalyDesk FastAPI application."""
    cfg = settings or Settings()
    logging.basicConfig(
        level=getattr(logging, cfg.app_log_level),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    engine = build_async_engine(cfg)
    session_factory = build_session_factory(engine)
    ip_rate_limiter = IpHourlyRateLimiter(max_requests=cfg.llm_ip_hourly_limit)
    sse_hub = SseHub(
        max_connections=cfg.sse_max_connections,
        max_per_sandbox=cfg.sse_max_per_sandbox,
    )
    should_listen = (
        enable_sse_listener if enable_sse_listener is not None else cfg.app_env != "test"
    )
    report_path = eval_report_path or DEFAULT_EVAL_REPORT_PATH
    probe: DBReadinessProbe = db_probe or (lambda: check_database_ready(engine))

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.settings = cfg
        application.state.engine = engine
        application.state.session_factory = session_factory
        application.state.ip_rate_limiter = ip_rate_limiter
        application.state.sse_hub = sse_hub
        application.state.eval_report_path = report_path
        if should_listen:
            sse_hub.start_pg_listener(cfg.database_url.get_secret_value())
        try:
            yield
        finally:
            await sse_hub.stop()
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
    application.include_router(ai.router)
    application.include_router(runtime.router)
    application.include_router(integrations.router)

    _mount_optional_spa_static(application, cfg.static_dir)

    return application


def _mount_optional_spa_static(application: FastAPI, static_dir: str) -> None:
    """Optionally serve built React SPA assets & fallback without altering OpenAPI schema."""
    cleaned = static_dir.strip()
    if not cleaned:
        return
    root = Path(cleaned).resolve()
    index_file = root / "index.html"
    if not root.is_dir() or not index_file.is_file():
        return

    assets_dir = root / "assets"
    if assets_dir.is_dir():
        application.mount("/assets", StaticFiles(directory=assets_dir), name="spa-assets")
    fonts_dir = root / "fonts"
    if fonts_dir.is_dir():
        application.mount("/fonts", StaticFiles(directory=fonts_dir), name="spa-fonts")

    @application.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa_fallback(full_path: str) -> FileResponse:
        if full_path.startswith("api/") or full_path == "api" or full_path.startswith("health"):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
        if full_path:
            candidate = (root / full_path).resolve()
            if candidate.is_relative_to(root) and candidate.is_file():
                return FileResponse(candidate)
        return FileResponse(index_file, media_type="text/html")


app = create_app()
