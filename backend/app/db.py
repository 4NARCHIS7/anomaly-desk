"""Async PostgreSQL 16 engine and session management (SQLAlchemy 2.0 + psycopg 3)."""

from __future__ import annotations

import asyncio

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from backend.app.config import Settings


def build_async_engine(settings: Settings) -> AsyncEngine:
    """Create a tuned async SQLAlchemy engine sized for a constrained VPS."""
    return create_async_engine(
        settings.database_url.get_secret_value(),
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
    )


def build_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Return an async session factory bound to the given engine."""
    return async_sessionmaker(bind=engine, expire_on_commit=False)


async def check_database_ready(engine: AsyncEngine, timeout_seconds: float = 2.0) -> bool:
    """Run a lightweight `SELECT 1` readiness probe with a strict timeout."""

    async def _probe() -> bool:
        async with engine.connect() as conn:
            result = await conn.execute(text("SELECT 1"))
            return result.scalar() == 1

    try:
        return await asyncio.wait_for(_probe(), timeout=timeout_seconds)
    except (TimeoutError, OSError, SQLAlchemyError):
        return False
