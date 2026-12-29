"""FastAPI dependencies for DB sessions, settings, and CoW sandbox token auth."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.ai.budget import IpHourlyRateLimiter
from backend.app.config import Settings
from backend.app.models import Sandbox
from backend.app.sandbox.manager import (
    SandboxExpiredError,
    SandboxNotFoundError,
    get_active_sandbox_by_token,
)


def get_settings(request: Request) -> Settings:
    """Return typed application settings from FastAPI app state."""
    cfg: Settings = request.app.state.settings
    return cfg


def get_ip_rate_limiter(request: Request) -> IpHourlyRateLimiter:
    """Return the process-wide bounded per-IP hourly LLM rate limiter."""
    limiter: IpHourlyRateLimiter = request.app.state.ip_rate_limiter
    return limiter


def get_eval_report_path(request: Request) -> Path:
    """Return the filesystem path of the committed CI eval/latest_report.json artifact."""
    path: Path = request.app.state.eval_report_path
    return path


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield an async PostgreSQL session per HTTP request."""
    session_factory = request.app.state.session_factory
    async with session_factory() as session:
        yield session


def extract_client_ip(request: Request) -> str:
    """Extract client IP for salted HMAC quota hashing (never persisted raw)."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first_hop = forwarded.split(",", 1)[0].strip()
        if first_hop:
            return first_hop
    if request.client is not None and request.client.host:
        return request.client.host
    return "unknown"


async def get_optional_sandbox(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    x_sandbox_token: Annotated[str | None, Header(alias="X-Sandbox-Token")] = None,
) -> Sandbox | None:
    """Resolve active sandbox when X-Sandbox-Token is supplied, or None for base view."""
    if x_sandbox_token is None or not x_sandbox_token.strip():
        return None
    try:
        return await get_active_sandbox_by_token(
            session,
            raw_token=x_sandbox_token.strip(),
            touch=False,
        )
    except SandboxNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid X-Sandbox-Token.",
        ) from exc
    except SandboxExpiredError as exc:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Sandbox session has expired or is inactive.",
        ) from exc


async def get_required_sandbox(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    x_sandbox_token: Annotated[str | None, Header(alias="X-Sandbox-Token")] = None,
) -> Sandbox:
    """Require a valid, active X-Sandbox-Token header for mutating sandbox endpoints."""
    if x_sandbox_token is None or not x_sandbox_token.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="X-Sandbox-Token header is required.",
        )
    try:
        return await get_active_sandbox_by_token(
            session,
            raw_token=x_sandbox_token.strip(),
            touch=False,
        )
    except SandboxNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid X-Sandbox-Token.",
        ) from exc
    except SandboxExpiredError as exc:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Sandbox session has expired or is inactive.",
        ) from exc
