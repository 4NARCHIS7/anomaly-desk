"""TTL garbage collector for Copy-on-Write visitor sandboxes."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.domain.enums import SandboxStatus
from backend.app.models import Sandbox


async def purge_expired_sandboxes(
    session: AsyncSession,
    *,
    now: datetime | None = None,
    batch_size: int = 5,
) -> int:
    """Delete expired/closed sandboxes in bounded SKIP LOCKED batches; FK CASCADE cleans children.

    Runs in its own short transaction outside outbox claiming/heartbeat to avoid lock contention
    and keep WAL spikes bounded on the 7 GB VPS.
    """
    cutoff = now or datetime.now(UTC)
    candidate_ids = (
        (
            await session.execute(
                select(Sandbox.id)
                .where(
                    or_(
                        Sandbox.expires_at <= cutoff,
                        Sandbox.status.in_(
                            (SandboxStatus.EXPIRED.value, SandboxStatus.DELETED.value)
                        ),
                    )
                )
                .order_by(Sandbox.expires_at.asc())
                .limit(max(1, batch_size))
                .with_for_update(skip_locked=True)
            )
        )
        .scalars()
        .all()
    )
    if not candidate_ids:
        return 0
    stmt = delete(Sandbox).where(Sandbox.id.in_(candidate_ids)).returning(Sandbox.id)
    result = await session.execute(stmt)
    purged_ids = result.scalars().all()
    return len(purged_ids)
