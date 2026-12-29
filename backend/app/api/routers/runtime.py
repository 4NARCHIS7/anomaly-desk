"""GET /api/v1/runtime/status powering Stage 5 Eval & Runtime observability screen."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db_session, get_optional_sandbox
from backend.app.api.schemas import (
    CircuitBreakerStatusSchema,
    RuntimeStatusResponse,
    WebhookDeliveryItemSchema,
)
from backend.app.domain.enums import OutboxStatus, SandboxStatus
from backend.app.models import OutboxJob, RuntimeCircuitBreaker, Sandbox, WebhookDelivery
from backend.app.worker.circuit_breaker import WORKER_HEARTBEAT_KEY

router = APIRouter(prefix="/api/v1", tags=["runtime"])


@router.get("/runtime/status", response_model=RuntimeStatusResponse)
async def get_runtime_status(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox | None, Depends(get_optional_sandbox)],
) -> RuntimeStatusResponse:
    """Return Alembic version, Outbox counts, Circuit Breaker state, active sandboxes & webhooks."""
    now = datetime.now(UTC)

    # 1. Current Alembic schema revision
    alembic_rev = await session.scalar(text("SELECT version_num FROM alembic_version LIMIT 1"))

    # 2. Outbox job counts across all canonical statuses
    outbox_counts: dict[str, int] = {st.value: 0 for st in OutboxStatus}
    grouped = (
        await session.execute(select(OutboxJob.status, func.count()).group_by(OutboxJob.status))
    ).all()
    for st_val, cnt in grouped:
        outbox_counts[str(st_val)] = int(cnt)

    # 3. Active visitor sandboxes count
    active_sandboxes = int(
        await session.scalar(
            select(func.count())
            .select_from(Sandbox)
            .where(Sandbox.status == SandboxStatus.ACTIVE.value, Sandbox.expires_at > now)
        )
        or 0
    )

    # 4. Worker heartbeat + global CBs + caller's own sandbox CB (never other visitors')
    cb_scope = (
        RuntimeCircuitBreaker.sandbox_id.is_(None)
        if sandbox is None
        else or_(
            RuntimeCircuitBreaker.sandbox_id.is_(None),
            RuntimeCircuitBreaker.sandbox_id == sandbox.id,
        )
    )
    cb_rows = (
        (
            await session.execute(
                select(RuntimeCircuitBreaker)
                .where(cb_scope)
                .order_by(RuntimeCircuitBreaker.target_key.asc())
            )
        )
        .scalars()
        .all()
    )

    worker_id: str | None = None
    worker_last_heartbeat_at: datetime | None = None
    cb_items: list[CircuitBreakerStatusSchema] = []
    for row in cb_rows:
        if row.target_key == WORKER_HEARTBEAT_KEY:
            worker_id = row.worker_id
            worker_last_heartbeat_at = row.last_heartbeat_at
            continue
        cb_items.append(
            CircuitBreakerStatusSchema(
                target_key=row.target_key,
                sandbox_id=row.sandbox_id,
                state=row.state,
                consecutive_failures=row.consecutive_failures,
                opened_until=row.opened_until,
                half_open_probe_in_flight=row.half_open_probe_in_flight,
                last_error=row.last_error,
                updated_at=row.updated_at,
            )
        )

    # 5. Webhook deliveries (global total count; recent items strictly scoped to prevent leaks)
    total_deliveries = int(
        await session.scalar(select(func.count()).select_from(WebhookDelivery)) or 0
    )
    delivery_filter = (
        WebhookDelivery.sandbox_id == sandbox.id
        if sandbox is not None
        else WebhookDelivery.sandbox_id.is_(None)
    )
    recent_rows = (
        (
            await session.execute(
                select(WebhookDelivery)
                .where(delivery_filter)
                .order_by(WebhookDelivery.created_at.desc())
                .limit(20)
            )
        )
        .scalars()
        .all()
    )
    recent_items = [
        WebhookDeliveryItemSchema(
            id=d.id,
            sandbox_id=d.sandbox_id,
            outbox_job_id=d.outbox_job_id,
            anomaly_id=d.anomaly_id,
            target_mode=d.target_mode,
            destination=d.destination,
            event_type=d.event_type,
            signature_hmac_sha256=d.signature_hmac_sha256,
            http_status=d.http_status,
            response_excerpt=d.response_excerpt,
            attempt_number=d.attempt_number,
            status=d.status,
            created_at=d.created_at,
        )
        for d in recent_rows
    ]

    return RuntimeStatusResponse(
        alembic_revision=str(alembic_rev) if alembic_rev is not None else None,
        worker_id=worker_id,
        worker_last_heartbeat_at=worker_last_heartbeat_at,
        outbox_counts=outbox_counts,
        active_sandboxes_count=active_sandboxes,
        circuit_breakers=cb_items,
        recent_webhook_deliveries=recent_items,
        total_webhook_deliveries=total_deliveries,
        is_sandbox_scoped=sandbox is not None,
    )
