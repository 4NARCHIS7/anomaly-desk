"""Asyncio OutboxWorker runtime loop combining SKIP LOCKED, CB, backoff/DLQ, and TTL GC."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import socket
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.config import Settings
from backend.app.domain.enums import OutboxJobType, OutboxStatus, WebhookTargetMode
from backend.app.models import OutboxJob
from backend.app.sandbox.gc import purge_expired_sandboxes
from backend.app.worker.circuit_breaker import (
    TELEGRAM_BOT_CB_KEY,
    WEBHOOK_ALLOWLISTED_CB_KEY,
    allow_request,
    inspector_cb_key,
    record_failure,
    record_success,
    record_worker_heartbeat,
)
from backend.app.worker.outbox import (
    claim_due_jobs,
    mark_job_deferred_by_cb,
    mark_job_failed_or_dlq,
    mark_job_succeeded,
    recover_stale_leases,
)

logger = logging.getLogger(__name__)

JobHandler = Callable[[AsyncSession, OutboxJob, Settings], Awaitable[None]]


class RetryableJobError(Exception):
    """Transient delivery error that should retry with backoff and count toward CB failures."""


class NonRetryableJobError(Exception):
    """Permanent policy/validation error (e.g., SSRF block) that moves straight to DLQ."""


@dataclass(frozen=True, slots=True)
class WorkerTickSummary:
    """Counters emitted by one worker iteration."""

    claimed: int = 0
    succeeded: int = 0
    failed: int = 0
    dlq: int = 0
    deferred_cb: int = 0
    recovered_leases: int = 0
    lease_dlq: int = 0
    purged_sandboxes: int = 0


def resolve_cb_target(job: OutboxJob) -> tuple[str, uuid.UUID | None]:
    """Map an OutboxJob to its Circuit Breaker target_key and optional owning sandbox_id."""
    if job.job_type == OutboxJobType.WEBHOOK_DELIVER.value:
        mode = str((job.payload_json or {}).get("target_mode") or WebhookTargetMode.INSPECTOR_SINK)
        if mode == WebhookTargetMode.ALLOWLISTED_HOST.value:
            return WEBHOOK_ALLOWLISTED_CB_KEY, None
        return inspector_cb_key(job.sandbox_id), job.sandbox_id
    if job.job_type in (
        OutboxJobType.TELEGRAM_SEND_CARD.value,
        OutboxJobType.TELEGRAM_EDIT_CARD.value,
    ):
        return TELEGRAM_BOT_CB_KEY, None
    return f"job:{job.job_type}", job.sandbox_id


def default_worker_id() -> str:
    """Build a compact deterministic-format worker instance identifier."""
    host = socket.gethostname()[:24]
    return f"{host}-{os.getpid()}-{uuid.uuid4().hex[:6]}"


class OutboxWorker:
    """Lightweight asyncio worker backed exclusively by PostgreSQL 16 (zero Redis/Celery)."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        *,
        handlers: dict[str, JobHandler] | None = None,
        worker_id: str | None = None,
        batch_size: int = 5,
        base_backoff_seconds: float = 2.0,
        cap_backoff_seconds: float = 300.0,
        use_jitter: bool = True,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._handlers: dict[str, JobHandler] = dict(handlers or {})
        self.worker_id = worker_id or default_worker_id()
        self._batch_size = batch_size
        self._base_backoff_seconds = base_backoff_seconds
        self._cap_backoff_seconds = cap_backoff_seconds
        self._use_jitter = use_jitter

    def register_handler(self, job_type: str, handler: JobHandler) -> None:
        """Register or replace the async handler for an outbox job_type."""
        self._handlers[job_type] = handler

    async def process_job(
        self,
        job: OutboxJob,
        *,
        now: datetime | None = None,
    ) -> tuple[OutboxStatus, bool]:
        """Execute one already-claimed OutboxJob under Circuit Breaker protection.

        Returns (final_status, deferred_by_cb).
        """
        current_time = now or datetime.now(UTC)
        handler = self._handlers.get(job.job_type)
        if handler is None:
            async with self._session_factory() as session:
                final_status = await mark_job_failed_or_dlq(
                    session,
                    job_id=job.id,
                    error_message=f"No handler registered for job_type={job.job_type!r}.",
                    force_dlq=True,
                    now=current_time,
                )
                await session.commit()
            return final_status, False

        cb_key, cb_sandbox_id = resolve_cb_target(job)
        async with self._session_factory() as session:
            decision = await allow_request(
                session,
                target_key=cb_key,
                sandbox_id=cb_sandbox_id,
                recovery_seconds=self._settings.worker_cb_recovery_seconds,
                now=current_time,
            )
            if not decision.allowed:
                retry_at = decision.retry_at or current_time
                await mark_job_deferred_by_cb(
                    session,
                    job_id=job.id,
                    retry_at=retry_at,
                    reason=f"Circuit breaker '{cb_key}' is {decision.state.value}; deferred.",
                    now=current_time,
                )
                await session.commit()
                return OutboxStatus.FAILED, True
            await session.commit()

        # Execute handler in its own session (outside outbox row lock)
        try:
            async with self._session_factory() as session:
                await handler(session, job, self._settings)
                await record_success(
                    session,
                    target_key=cb_key,
                    sandbox_id=cb_sandbox_id,
                    now=current_time,
                )
                await mark_job_succeeded(session, job_id=job.id, now=current_time)
                await session.commit()
            return OutboxStatus.SUCCEEDED, False

        except NonRetryableJobError as exc:
            logger.warning(
                "Non-retryable outbox job %s (%s) moved to DLQ: %s",
                job.id,
                job.job_type,
                exc,
            )
            async with self._session_factory() as session:
                final_status = await mark_job_failed_or_dlq(
                    session,
                    job_id=job.id,
                    error_message=str(exc),
                    force_dlq=True,
                    now=current_time,
                )
                await session.commit()
            return final_status, False

        except Exception as exc:
            logger.warning(
                "Outbox job %s (%s) attempt %s/%s failed: %s",
                job.id,
                job.job_type,
                job.attempts,
                job.max_attempts,
                exc,
            )
            async with self._session_factory() as session:
                await record_failure(
                    session,
                    target_key=cb_key,
                    sandbox_id=cb_sandbox_id,
                    error_message=str(exc),
                    failure_threshold=self._settings.worker_cb_failure_threshold,
                    recovery_seconds=self._settings.worker_cb_recovery_seconds,
                    now=current_time,
                )
                final_status = await mark_job_failed_or_dlq(
                    session,
                    job_id=job.id,
                    error_message=str(exc),
                    base_backoff_seconds=self._base_backoff_seconds,
                    cap_backoff_seconds=self._cap_backoff_seconds,
                    jitter=self._use_jitter,
                    now=current_time,
                )
                await session.commit()
            return final_status, False

    async def run_once(
        self,
        *,
        run_gc: bool = False,
        now: datetime | None = None,
    ) -> WorkerTickSummary:
        """Run one deterministic worker tick: lease recovery, SKIP LOCKED claim, dispatch, GC."""
        current_time = now or datetime.now(UTC)

        # 1. Recover expired leases, claim due batch, and record worker heartbeat (short ACID tx)
        async with self._session_factory() as session:
            requeued, lease_dlq = await recover_stale_leases(
                session,
                lease_seconds=self._settings.worker_lease_seconds,
                now=current_time,
            )
            claimed_jobs = await claim_due_jobs(
                session,
                worker_id=self.worker_id,
                batch_size=self._batch_size,
                now=current_time,
            )
            purged = 0
            if run_gc:
                purged = await purge_expired_sandboxes(session, now=current_time)
            await record_worker_heartbeat(session, worker_id=self.worker_id, now=current_time)
            await session.commit()

        succeeded = 0
        failed = 0
        dlq = 0
        deferred_cb = 0

        for job in claimed_jobs:
            final_status, was_deferred = await self.process_job(job, now=current_time)
            if was_deferred:
                deferred_cb += 1
            elif final_status == OutboxStatus.SUCCEEDED:
                succeeded += 1
            elif final_status == OutboxStatus.DLQ:
                dlq += 1
            else:
                failed += 1

        return WorkerTickSummary(
            claimed=len(claimed_jobs),
            succeeded=succeeded,
            failed=failed,
            dlq=dlq,
            deferred_cb=deferred_cb,
            recovered_leases=requeued,
            lease_dlq=lease_dlq,
            purged_sandboxes=purged,
        )

    async def run_forever(self, stop_event: asyncio.Event) -> None:
        """Poll PostgreSQL Outbox and periodic sandbox TTL GC until stop_event is set."""
        logger.info("AnomalyDesk OutboxWorker started (worker_id=%s)", self.worker_id)
        last_gc_ts = 0.0
        gc_interval = float(self._settings.worker_gc_interval_seconds)
        poll_interval = float(self._settings.worker_poll_interval_seconds)

        while not stop_event.is_set():
            mono_now = monotonic()
            should_gc = (mono_now - last_gc_ts) >= gc_interval
            try:
                summary = await self.run_once(run_gc=should_gc)
                if should_gc:
                    last_gc_ts = mono_now
                if summary.claimed > 0 or summary.purged_sandboxes > 0:
                    logger.info("Worker tick: %s", summary)
                # If a full batch was processed, loop immediately without idle sleep
                if summary.claimed >= self._batch_size:
                    continue
            except Exception:
                logger.exception("OutboxWorker tick error; continuing after backoff.")

            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=poll_interval)

        logger.info("AnomalyDesk OutboxWorker stopped cleanly (worker_id=%s)", self.worker_id)
