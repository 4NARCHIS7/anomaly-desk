"""CLI entrypoint for `python -m backend.app.worker` (SKIP LOCKED Outbox + TTL GC)."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import signal

from backend.app.config import Settings
from backend.app.db import build_async_engine, build_session_factory
from backend.app.domain.enums import OutboxJobType
from backend.app.integrations.telegram import deliver_telegram_job
from backend.app.integrations.webhooks import deliver_webhook_job
from backend.app.worker.runner import JobHandler, OutboxWorker


def build_default_handlers() -> dict[str, JobHandler]:
    """Assemble production Outbox job handlers (SSRF-safe webhooks + two-mode Telegram)."""
    return {
        OutboxJobType.WEBHOOK_DELIVER.value: deliver_webhook_job,
        OutboxJobType.TELEGRAM_SEND_CARD.value: deliver_telegram_job,
        OutboxJobType.TELEGRAM_EDIT_CARD.value: deliver_telegram_job,
    }


async def _run_cli(once: bool, run_gc: bool) -> None:
    cfg = Settings()
    logging.basicConfig(
        level=getattr(logging, cfg.app_log_level),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    engine = build_async_engine(cfg)
    session_factory = build_session_factory(engine)
    worker = OutboxWorker(
        session_factory,
        cfg,
        handlers=build_default_handlers(),
    )

    try:
        if once:
            summary = await worker.run_once(run_gc=run_gc)
            logging.getLogger(__name__).info("Worker single tick completed: %s", summary)
            return

        stop_event = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(sig, stop_event.set)
        await worker.run_forever(stop_event)
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="AnomalyDesk SKIP LOCKED Outbox worker")
    parser.add_argument("--once", action="store_true", help="Run a single worker tick and exit")
    parser.add_argument(
        "--run-gc",
        action="store_true",
        help="Include purge_expired_sandboxes() when running with --once",
    )
    args = parser.parse_args()
    asyncio.run(_run_cli(once=bool(args.once), run_gc=bool(args.run_gc)))


if __name__ == "__main__":
    main()
