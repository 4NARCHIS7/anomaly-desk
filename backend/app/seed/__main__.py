"""CLI entrypoint: `uv run python -m backend.app.seed`."""

from __future__ import annotations

import asyncio
import logging

from backend.app.config import Settings
from backend.app.db import build_async_engine, build_session_factory
from backend.app.seed.rf_dataset import seed_database


async def _main() -> None:
    cfg = Settings()
    logging.basicConfig(level=getattr(logging, cfg.app_log_level))
    engine = build_async_engine(cfg)
    session_factory = build_session_factory(engine)
    try:
        async with session_factory() as session:
            summary = await seed_database(session)
            logging.getLogger(__name__).info("Seed complete: %s", summary)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(_main())
