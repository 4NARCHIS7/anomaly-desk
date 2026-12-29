"""TTL garbage collector for Copy-on-Write visitor sandboxes."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import delete, or_
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.domain.enums import SandboxStatus
from backend.app.models import Sandbox


async def purge_expired_sandboxes(
    session: AsyncSession,
    *,
    now: datetime | None = None,
) -> int:
    """Delete expired or closed sandboxes; FK ON DELETE CASCADE removes all child records.

    Cascades cleanly across sandbox_overrides, ingest_batches, anomalies (+ audit log),
    outbox_jobs, and webhook_deliveries.
    """
    cutoff = now or datetime.now(UTC)
    stmt = (
        delete(Sandbox)
        .where(
            or_(
                Sandbox.expires_at <= cutoff,
                Sandbox.status.in_((SandboxStatus.EXPIRED.value, SandboxStatus.DELETED.value)),
            )
        )
        .returning(Sandbox.id)
    )
    result = await session.execute(stmt)
    purged_ids = result.scalars().all()
    return len(purged_ids)
