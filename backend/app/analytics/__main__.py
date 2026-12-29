"""CLI entrypoint: `uv run python -m backend.app.analytics` to populate base FactLedgers."""

from __future__ import annotations

import asyncio

from backend.app.analytics.scanner import run_analytics_scan
from backend.app.config import Settings
from backend.app.db import build_async_engine, build_session_factory


async def _run() -> None:
    cfg = Settings()
    engine = build_async_engine(cfg)
    session_factory = build_session_factory(engine)
    try:
        async with session_factory() as session:
            summary = await run_analytics_scan(session, sandbox_id=None, persist=True)
            await session.commit()
            print(
                f"Analytics scan complete: findings={summary.findings_count}, "
                f"enriched={summary.anomalies_enriched}, created={summary.anomalies_created}"
            )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(_run())
