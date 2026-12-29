"""CLI helper to pre-warm verified ai_cache_payload (`python -m backend.app.ai`)."""

from __future__ import annotations

import argparse
import asyncio
import json

from backend.app.ai.service import warm_base_ai_cache
from backend.app.config import Settings
from backend.app.db import build_async_engine, build_session_factory


async def _run(*, use_llm: bool, force_refresh: bool) -> dict[str, object]:
    settings = Settings()
    engine = build_async_engine(settings)
    session_factory = build_session_factory(engine)
    try:
        async with session_factory() as session:
            return await warm_base_ai_cache(
                session,
                settings=settings,
                use_llm=use_llm,
                force_refresh=force_refresh,
            )
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Pre-warm verified ai_cache_payload for AnomalyDesk base incidents."
    )
    parser.add_argument(
        "--use-llm",
        action="store_true",
        help="Allow live LLM for review-clustering incidents if provider/key is configured.",
    )
    parser.add_argument(
        "--force-refresh",
        action="store_true",
        help="Recompute cache even if (evidence_hash, prompt_version) already matches (non-prod).",
    )
    args = parser.parse_args()
    summary = asyncio.run(_run(use_llm=args.use_llm, force_refresh=args.force_refresh))
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
