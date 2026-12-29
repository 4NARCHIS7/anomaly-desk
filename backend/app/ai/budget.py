"""Atomic PostgreSQL daily LLM budget cap (NUMERIC(10,6)) and per-IP sliding-window limiter."""

from __future__ import annotations

import hashlib
import hmac
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import LlmUsageDaily

USD_QUANT = Decimal("0.000001")
ZERO_USD = Decimal("0.000000")


def q_usd(value: Decimal) -> Decimal:
    """Quantize USD spend to 6 decimal places (NUMERIC(10,6), zero FLOAT)."""
    return value.quantize(USD_QUANT, rounding=ROUND_HALF_UP)


def hash_client_ip(client_ip: str, *, secret: str) -> str:
    """Compute keyed HMAC-SHA256 of client IP so raw IPs are never stored."""
    return hmac.new(
        secret.encode("utf-8"),
        client_ip.strip().encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class DailyBudgetReservation:
    """Result of an atomic budget reservation in llm_usage_daily."""

    usage_date: date
    reserved_usd: Decimal
    daily_spent_usd: Decimal


async def get_daily_spent_usd(
    session: AsyncSession,
    *,
    usage_date: date | None = None,
) -> Decimal:
    """Read current UTC daily USD spend (read-only safe)."""
    target_date = usage_date or datetime.now(UTC).date()
    spent = await session.scalar(
        select(LlmUsageDaily.spent_usd).where(LlmUsageDaily.usage_date == target_date)
    )
    if spent is None:
        return ZERO_USD
    return q_usd(Decimal(spent))


async def reserve_daily_budget(
    session: AsyncSession,
    *,
    reserve_usd: Decimal,
    daily_cap_usd: Decimal,
    usage_date: date | None = None,
    commit: bool = True,
) -> DailyBudgetReservation | None:
    """Atomically reserve USD budget against llm_usage_daily; returns None if cap exceeded."""
    target_date = usage_date or datetime.now(UTC).date()
    reserve = q_usd(max(ZERO_USD, reserve_usd))
    cap = q_usd(max(ZERO_USD, daily_cap_usd))

    stmt = text(
        """
        INSERT INTO llm_usage_daily (
            usage_date, request_count, input_tokens, output_tokens, spent_usd, updated_at
        )
        SELECT :usage_date, 1, 0, 0, :reserve_usd, now()
        WHERE :reserve_usd <= :daily_cap_usd
        ON CONFLICT (usage_date) DO UPDATE
        SET request_count = llm_usage_daily.request_count + 1,
            spent_usd = llm_usage_daily.spent_usd + EXCLUDED.spent_usd,
            updated_at = now()
        WHERE llm_usage_daily.spent_usd + EXCLUDED.spent_usd <= :daily_cap_usd
        RETURNING spent_usd
        """
    )
    res = await session.execute(
        stmt,
        {
            "usage_date": target_date,
            "reserve_usd": reserve,
            "daily_cap_usd": cap,
        },
    )
    row = res.first()
    if commit:
        await session.commit()
    if row is None:
        return None
    return DailyBudgetReservation(
        usage_date=target_date,
        reserved_usd=reserve,
        daily_spent_usd=q_usd(Decimal(row[0])),
    )


async def reconcile_daily_budget(
    session: AsyncSession,
    *,
    usage_date: date,
    reserved_usd: Decimal,
    actual_usd: Decimal,
    input_tokens: int,
    output_tokens: int,
    commit: bool = True,
) -> Decimal:
    """Replace reserved upper-bound cost with actual billed token usage and Decimal USD."""
    delta = q_usd(max(ZERO_USD, actual_usd) - max(ZERO_USD, reserved_usd))
    stmt = text(
        """
        UPDATE llm_usage_daily
        SET input_tokens = input_tokens + :in_tok,
            output_tokens = output_tokens + :out_tok,
            spent_usd = GREATEST(0.000000, spent_usd + :delta_usd),
            updated_at = now()
        WHERE usage_date = :usage_date
        RETURNING spent_usd
        """
    )
    res = await session.execute(
        stmt,
        {
            "usage_date": usage_date,
            "in_tok": max(0, int(input_tokens)),
            "out_tok": max(0, int(output_tokens)),
            "delta_usd": delta,
        },
    )
    row = res.first()
    if commit:
        await session.commit()
    if row is None:
        return ZERO_USD
    return q_usd(Decimal(row[0]))


async def refund_daily_budget(
    session: AsyncSession,
    *,
    usage_date: date,
    reserved_usd: Decimal,
    commit: bool = True,
) -> Decimal:
    """Refund an unused budget reservation when a provider call fails before billing."""
    reserve = q_usd(max(ZERO_USD, reserved_usd))
    stmt = text(
        """
        UPDATE llm_usage_daily
        SET request_count = GREATEST(0, request_count - 1),
            spent_usd = GREATEST(0.000000, spent_usd - :reserve_usd),
            updated_at = now()
        WHERE usage_date = :usage_date
        RETURNING spent_usd
        """
    )
    res = await session.execute(
        stmt,
        {
            "usage_date": usage_date,
            "reserve_usd": reserve,
        },
    )
    row = res.first()
    if commit:
        await session.commit()
    if row is None:
        return ZERO_USD
    return q_usd(Decimal(row[0]))


class IpHourlyRateLimiter:
    """Lightweight bounded in-memory sliding-window per-IP rate limiter for live LLM calls."""

    def __init__(
        self,
        *,
        max_requests: int = 5,
        window_seconds: float = 3600.0,
        max_tracked_keys: int = 10_000,
    ) -> None:
        self.max_requests = max(1, max_requests)
        self.window_seconds = window_seconds
        self.max_tracked_keys = max(100, max_tracked_keys)
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def try_consume(self, ip_hash: str, *, now_monotonic: float | None = None) -> bool:
        """Record a call if below the hourly quota; returns False when rate-limited."""
        now = time.monotonic() if now_monotonic is None else now_monotonic
        cutoff = now - self.window_seconds

        with self._lock:
            # Bound memory footprint on small VPS
            if len(self._hits) >= self.max_tracked_keys and ip_hash not in self._hits:
                stale_keys = [k for k, dq in self._hits.items() if not dq or dq[-1] < cutoff]
                for k in stale_keys:
                    del self._hits[k]
                if len(self._hits) >= self.max_tracked_keys:
                    oldest_key = next(iter(self._hits))
                    del self._hits[oldest_key]

            bucket = self._hits.setdefault(ip_hash, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                return False
            bucket.append(now)
            return True

    def remaining(self, ip_hash: str, *, now_monotonic: float | None = None) -> int:
        """Inspect remaining quota for an IP hash without consuming a slot."""
        now = time.monotonic() if now_monotonic is None else now_monotonic
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._hits.get(ip_hash)
            if not bucket:
                return self.max_requests
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            return max(0, self.max_requests - len(bucket))
