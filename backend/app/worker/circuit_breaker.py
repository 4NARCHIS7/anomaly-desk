"""Cross-process PostgreSQL Circuit Breaker (CLOSED / OPEN / HALF_OPEN) + worker heartbeat."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.domain.enums import CircuitBreakerState
from backend.app.models import RuntimeCircuitBreaker

WORKER_HEARTBEAT_KEY = "worker_heartbeat"
WEBHOOK_ALLOWLISTED_CB_KEY = "webhook_allowlisted"
TELEGRAM_BOT_CB_KEY = "telegram_bot"


def inspector_cb_key(sandbox_id: uuid.UUID | None) -> str:
    """Return per-sandbox CB target_key so visitor A's fail_500 never trips visitor B."""
    if sandbox_id is None:
        return "webhook_inspector:base"
    return f"webhook_inspector:{sandbox_id}"


@dataclass(frozen=True, slots=True)
class CircuitBreakerDecision:
    """Gate decision returned before executing an outbound worker delivery."""

    allowed: bool
    state: CircuitBreakerState
    retry_at: datetime | None = None
    is_half_open_probe: bool = False


async def _ensure_cb_row(
    session: AsyncSession,
    *,
    target_key: str,
    sandbox_id: uuid.UUID | None,
    now: datetime,
) -> RuntimeCircuitBreaker:
    """Upsert and row-lock a runtime_circuit_breakers entry."""
    stmt = (
        pg_insert(RuntimeCircuitBreaker)
        .values(
            target_key=target_key,
            sandbox_id=sandbox_id,
            state=CircuitBreakerState.CLOSED.value,
            consecutive_failures=0,
            opened_until=None,
            half_open_probe_in_flight=False,
            updated_at=now,
        )
        .on_conflict_do_nothing(index_elements=["target_key"])
    )
    await session.execute(stmt)
    row = await session.scalar(
        select(RuntimeCircuitBreaker)
        .where(RuntimeCircuitBreaker.target_key == target_key)
        .with_for_update()
    )
    assert row is not None
    return row


async def allow_request(
    session: AsyncSession,
    *,
    target_key: str,
    sandbox_id: uuid.UUID | None,
    recovery_seconds: int,
    now: datetime | None = None,
) -> CircuitBreakerDecision:
    """Check whether outbound delivery is permitted under CLOSED / OPEN / HALF_OPEN rules."""
    current_time = now or datetime.now(UTC)
    row = await _ensure_cb_row(
        session, target_key=target_key, sandbox_id=sandbox_id, now=current_time
    )
    state = CircuitBreakerState(row.state)

    if state == CircuitBreakerState.CLOSED:
        return CircuitBreakerDecision(allowed=True, state=CircuitBreakerState.CLOSED)

    if state == CircuitBreakerState.OPEN:
        if row.opened_until is not None and row.opened_until > current_time:
            return CircuitBreakerDecision(
                allowed=False,
                state=CircuitBreakerState.OPEN,
                retry_at=row.opened_until,
            )
        # Cooldown elapsed -> allow a single atomic HALF_OPEN probe
        row.state = CircuitBreakerState.HALF_OPEN.value
        row.half_open_probe_in_flight = True
        row.updated_at = current_time
        await session.flush()
        return CircuitBreakerDecision(
            allowed=True,
            state=CircuitBreakerState.HALF_OPEN,
            is_half_open_probe=True,
        )

    # HALF_OPEN: allow only one in-flight probe unless previous probe went stale
    probe_stale_at = row.updated_at + timedelta(seconds=max(recovery_seconds, 5))
    if row.half_open_probe_in_flight and probe_stale_at > current_time:
        return CircuitBreakerDecision(
            allowed=False,
            state=CircuitBreakerState.HALF_OPEN,
            retry_at=current_time + timedelta(seconds=2),
        )

    row.half_open_probe_in_flight = True
    row.updated_at = current_time
    await session.flush()
    return CircuitBreakerDecision(
        allowed=True,
        state=CircuitBreakerState.HALF_OPEN,
        is_half_open_probe=True,
    )


async def record_success(
    session: AsyncSession,
    *,
    target_key: str,
    sandbox_id: uuid.UUID | None,
    now: datetime | None = None,
) -> RuntimeCircuitBreaker:
    """Reset the Circuit Breaker back to CLOSED after a successful delivery."""
    current_time = now or datetime.now(UTC)
    row = await _ensure_cb_row(
        session, target_key=target_key, sandbox_id=sandbox_id, now=current_time
    )
    row.state = CircuitBreakerState.CLOSED.value
    row.consecutive_failures = 0
    row.opened_until = None
    row.half_open_probe_in_flight = False
    row.last_error = None
    row.updated_at = current_time
    await session.flush()
    return row


async def record_failure(
    session: AsyncSession,
    *,
    target_key: str,
    sandbox_id: uuid.UUID | None,
    error_message: str,
    failure_threshold: int,
    recovery_seconds: int,
    now: datetime | None = None,
) -> RuntimeCircuitBreaker:
    """Increment consecutive failures and trip to OPEN when threshold or HALF_OPEN probe fails."""
    current_time = now or datetime.now(UTC)
    row = await _ensure_cb_row(
        session, target_key=target_key, sandbox_id=sandbox_id, now=current_time
    )
    previous_state = CircuitBreakerState(row.state)
    row.consecutive_failures += 1
    row.last_error = error_message[:1000]
    row.half_open_probe_in_flight = False
    row.updated_at = current_time

    if previous_state == CircuitBreakerState.HALF_OPEN or (
        row.consecutive_failures >= failure_threshold
    ):
        row.state = CircuitBreakerState.OPEN.value
        row.opened_until = current_time + timedelta(seconds=recovery_seconds)

    await session.flush()
    return row


async def release_half_open_probe(
    session: AsyncSession,
    *,
    target_key: str,
    now: datetime | None = None,
) -> None:
    """Clear half_open_probe_in_flight after a NonRetryableJobError without mutating CB state."""
    current_time = now or datetime.now(UTC)
    row = await session.scalar(
        select(RuntimeCircuitBreaker)
        .where(RuntimeCircuitBreaker.target_key == target_key)
        .with_for_update()
    )
    if row is not None and row.half_open_probe_in_flight:
        row.half_open_probe_in_flight = False
        row.updated_at = current_time
        await session.flush()


async def record_worker_heartbeat(
    session: AsyncSession,
    *,
    worker_id: str,
    now: datetime | None = None,
) -> None:
    """Upsert global worker liveness heartbeat for GET /api/v1/runtime/status."""
    current_time = now or datetime.now(UTC)
    stmt = (
        pg_insert(RuntimeCircuitBreaker)
        .values(
            target_key=WORKER_HEARTBEAT_KEY,
            sandbox_id=None,
            state=CircuitBreakerState.CLOSED.value,
            consecutive_failures=0,
            opened_until=None,
            half_open_probe_in_flight=False,
            worker_id=worker_id[:64],
            last_heartbeat_at=current_time,
            updated_at=current_time,
        )
        .on_conflict_do_update(
            index_elements=["target_key"],
            set_={
                "worker_id": worker_id[:64],
                "last_heartbeat_at": current_time,
                "updated_at": current_time,
            },
        )
    )
    await session.execute(stmt)
    await session.flush()
