"""PostgreSQL FOR UPDATE SKIP LOCKED Outbox claiming, lease recovery, backoff, and DLQ."""

from __future__ import annotations

import random
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.domain.enums import OutboxStatus, WebhookDeliveryStatus
from backend.app.hitl.service import emit_realtime_event
from backend.app.models import OutboxJob, WebhookDelivery


def compute_backoff_seconds(
    attempts: int,
    *,
    base_seconds: float = 2.0,
    cap_seconds: float = 300.0,
    jitter: bool = True,
) -> float:
    """Compute capped exponential backoff (with optional small positive jitter)."""
    exponent = min(max(0, attempts - 1), 30)
    delay = min(base_seconds * (2**exponent), cap_seconds)
    if jitter and delay > 0:
        jitter_cap = min(1.0, delay * 0.15)
        delay += random.uniform(0.0, jitter_cap)
    return delay


async def claim_due_jobs(
    session: AsyncSession,
    *,
    worker_id: str,
    batch_size: int = 5,
    now: datetime | None = None,
) -> list[OutboxJob]:
    """Atomically claim due pending/failed Outbox jobs via FOR UPDATE SKIP LOCKED."""
    current_time = now or datetime.now(UTC)
    claim_sql = text(
        """
        WITH next_job AS (
            SELECT id
            FROM outbox_jobs
            WHERE status IN ('pending', 'failed')
              AND next_run_at <= :now
            ORDER BY next_run_at ASC, created_at ASC
            LIMIT :batch_size
            FOR UPDATE SKIP LOCKED
        )
        UPDATE outbox_jobs AS j
        SET status = 'processing',
            locked_by = :worker_id,
            locked_at = :now,
            attempts = j.attempts + 1,
            updated_at = :now
        FROM next_job
        WHERE j.id = next_job.id
        RETURNING j.id
        """
    )
    result = await session.execute(
        claim_sql,
        {
            "now": current_time,
            "batch_size": max(1, batch_size),
            "worker_id": worker_id[:64],
        },
    )
    claimed_ids = [row[0] for row in result.fetchall()]
    if not claimed_ids:
        return []

    rows = (
        (
            await session.execute(
                select(OutboxJob)
                .where(OutboxJob.id.in_(claimed_ids))
                .order_by(OutboxJob.next_run_at.asc(), OutboxJob.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    return list(rows)


async def recover_stale_leases(
    session: AsyncSession,
    *,
    lease_seconds: int,
    now: datetime | None = None,
) -> tuple[int, int]:
    """Reclaim stuck processing jobs whose worker lease expired; move exhausted jobs to DLQ."""
    current_time = now or datetime.now(UTC)
    stale_before = current_time - timedelta(seconds=max(1, lease_seconds))

    stale_jobs = (
        (
            await session.execute(
                select(OutboxJob)
                .where(
                    OutboxJob.status == OutboxStatus.PROCESSING.value,
                    OutboxJob.locked_at.is_not(None),
                    OutboxJob.locked_at <= stale_before,
                )
                .with_for_update(skip_locked=True)
            )
        )
        .scalars()
        .all()
    )

    requeued = 0
    moved_dlq = 0
    for job in stale_jobs:
        job.locked_by = None
        job.locked_at = None
        job.updated_at = current_time
        if job.attempts >= job.max_attempts:
            job.status = OutboxStatus.DLQ.value
            job.last_error = "Worker lease expired; max attempts exhausted."
            moved_dlq += 1
            await _mark_deliveries_dlq(session, outbox_job_id=job.id)
            if job.sandbox_id is not None:
                await emit_realtime_event(
                    session,
                    sandbox_id=job.sandbox_id,
                    event_type="outbox.dlq",
                    payload={
                        "outbox_job_id": str(job.id),
                        "job_type": job.job_type,
                        "attempts": job.attempts,
                        "last_error": job.last_error,
                    },
                )
        else:
            job.status = OutboxStatus.FAILED.value
            job.next_run_at = current_time
            job.last_error = "Worker lease expired; job requeued."
            requeued += 1

    await session.flush()
    return requeued, moved_dlq


async def mark_job_succeeded(
    session: AsyncSession,
    *,
    job_id: uuid.UUID,
    locked_by: str | None = None,
    attempts: int | None = None,
    now: datetime | None = None,
) -> bool:
    """Mark an Outbox job completed and clear its worker lease (fenced when locked_by provided)."""
    current_time = now or datetime.now(UTC)
    conditions = [OutboxJob.id == job_id]
    if locked_by is not None and attempts is not None:
        conditions.extend(
            [
                OutboxJob.status == OutboxStatus.PROCESSING.value,
                OutboxJob.locked_by == locked_by[:64],
                OutboxJob.attempts == attempts,
            ]
        )
    res = await session.execute(
        update(OutboxJob)
        .where(*conditions)
        .values(
            status=OutboxStatus.SUCCEEDED.value,
            locked_by=None,
            locked_at=None,
            last_error=None,
            updated_at=current_time,
        )
    )
    await session.flush()
    return (res.rowcount or 0) == 1  # type: ignore[attr-defined]


async def mark_job_deferred_by_cb(
    session: AsyncSession,
    *,
    job_id: uuid.UUID,
    retry_at: datetime,
    reason: str,
    locked_by: str | None = None,
    attempts: int | None = None,
    now: datetime | None = None,
) -> bool:
    """Defer a job while Circuit Breaker is OPEN without burning an attempt (lease-fenced)."""
    current_time = now or datetime.now(UTC)
    conditions = [OutboxJob.id == job_id]
    if locked_by is not None and attempts is not None:
        conditions.extend(
            [
                OutboxJob.status == OutboxStatus.PROCESSING.value,
                OutboxJob.locked_by == locked_by[:64],
                OutboxJob.attempts == attempts,
            ]
        )
    job = await session.scalar(select(OutboxJob).where(*conditions).with_for_update())
    if job is None:
        return False
    job.status = OutboxStatus.FAILED.value
    job.attempts = max(0, job.attempts - 1)
    job.next_run_at = retry_at
    job.locked_by = None
    job.locked_at = None
    job.last_error = reason[:1000]
    job.updated_at = current_time
    await session.flush()
    return True


async def _mark_deliveries_dlq(
    session: AsyncSession,
    *,
    outbox_job_id: uuid.UUID,
) -> None:
    """Transition the latest failed webhook_deliveries attempt for a dead-lettered job to 'dlq'."""
    latest = await session.scalar(
        select(WebhookDelivery)
        .where(WebhookDelivery.outbox_job_id == outbox_job_id)
        .order_by(WebhookDelivery.attempt_number.desc(), WebhookDelivery.created_at.desc())
        .limit(1)
    )
    if latest is not None and latest.status != WebhookDeliveryStatus.DELIVERED.value:
        latest.status = WebhookDeliveryStatus.DLQ.value
        await session.flush()


async def mark_job_failed_or_dlq(
    session: AsyncSession,
    *,
    job_id: uuid.UUID,
    error_message: str,
    force_dlq: bool = False,
    locked_by: str | None = None,
    attempts: int | None = None,
    base_backoff_seconds: float = 2.0,
    cap_backoff_seconds: float = 300.0,
    jitter: bool = True,
    now: datetime | None = None,
) -> tuple[OutboxStatus, bool]:
    """Record delivery failure/backoff or DLQ with lease fencing; returns (status, fenced_ok)."""
    current_time = now or datetime.now(UTC)
    conditions = [OutboxJob.id == job_id]
    if locked_by is not None and attempts is not None:
        conditions.extend(
            [
                OutboxJob.status == OutboxStatus.PROCESSING.value,
                OutboxJob.locked_by == locked_by[:64],
                OutboxJob.attempts == attempts,
            ]
        )
    job = await session.scalar(select(OutboxJob).where(*conditions).with_for_update())
    if job is None:
        return OutboxStatus.FAILED, False

    job.locked_by = None
    job.locked_at = None
    job.last_error = error_message[:1000]
    job.updated_at = current_time

    if force_dlq or job.attempts >= job.max_attempts:
        job.status = OutboxStatus.DLQ.value
        await _mark_deliveries_dlq(session, outbox_job_id=job.id)
        if job.sandbox_id is not None:
            await emit_realtime_event(
                session,
                sandbox_id=job.sandbox_id,
                event_type="outbox.dlq",
                payload={
                    "outbox_job_id": str(job.id),
                    "job_type": job.job_type,
                    "attempts": job.attempts,
                    "last_error": job.last_error,
                },
            )
        await session.flush()
        return OutboxStatus.DLQ, True

    delay_s = compute_backoff_seconds(
        job.attempts,
        base_seconds=base_backoff_seconds,
        cap_seconds=cap_backoff_seconds,
        jitter=jitter,
    )
    job.status = OutboxStatus.FAILED.value
    job.next_run_at = current_time + timedelta(seconds=delay_s)
    await session.flush()
    return OutboxStatus.FAILED, True
