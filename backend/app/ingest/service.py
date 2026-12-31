"""Transactional CSV ingest service with SHA-256 idempotency and soft_quarantine staging."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import Settings
from backend.app.domain.enums import ChannelCode, IngestBatchStatus, SandboxStatus
from backend.app.ingest.circuit_breaker import (
    BaselineStats,
    CircuitBreakerDecision,
    evaluate_circuit_breaker,
)
from backend.app.ingest.parser import (
    CsvQuotaError,
    ParsedOpsRow,
    format_csv_size_limit_ru,
    parse_csv_bytes,
)
from backend.app.models import Channel, DailyOps, IngestBatch, Sandbox, SandboxOverride, Sku
from backend.app.sandbox.manager import SandboxExpiredError, SandboxNotFoundError

TWO_PLACES = Decimal("0.01")


class IngestBatchStateError(ValueError):
    """Raised when attempting an invalid transition on an ingest batch."""


@dataclass(frozen=True, slots=True)
class IngestResult:
    """Outcome of ingest_sandbox_csv()."""

    batch: IngestBatch
    is_duplicate: bool
    decision: CircuitBreakerDecision | None


def _q2(val: Decimal) -> Decimal:
    return val.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _decimal_median(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / Decimal("2")


def _serialize_override_row(
    row: ParsedOpsRow,
    *,
    channel_id: int,
    sku_id: int,
    sku: Sku,
) -> dict[str, Any]:
    """Convert ParsedOpsRow into JSON-safe staged dict preserving exact Decimal strings."""
    orders_rev = (
        _q2(row.orders_revenue_rub)
        if row.orders_revenue_rub is not None
        else _q2(Decimal(row.orders_count) * row.avg_price_rub)
    )
    buyouts = row.buyouts_est_count
    net_sales = (
        _q2(row.net_sales_rub)
        if row.net_sales_rub is not None
        else (_q2(Decimal(buyouts) * row.avg_price_rub) if buyouts is not None else None)
    )
    cogs_total = (
        _q2(row.cogs_rub)
        if row.cogs_rub is not None
        else (
            _q2(Decimal(buyouts) * (row.unit_cogs_rub or sku.cogs_rub))
            if buyouts is not None
            else None
        )
    )

    def _str_or_none(val: Decimal | None) -> str | None:
        return str(val) if val is not None else None

    return {
        "op_date": row.op_date.isoformat(),
        "channel_id": channel_id,
        "sku_id": sku_id,
        "size_code": row.size_code,
        "warehouse_code": row.warehouse_code,
        "override_op": row.override_op,
        "orders_count": row.orders_count if row.override_op == "upsert" else None,
        "buyouts_est_count": buyouts if row.override_op == "upsert" else None,
        "returns_count": row.returns_count if row.override_op == "upsert" else None,
        "orders_revenue_rub": _str_or_none(orders_rev) if row.override_op == "upsert" else None,
        "net_sales_rub": _str_or_none(net_sales) if row.override_op == "upsert" else None,
        "cogs_rub": _str_or_none(cogs_total) if row.override_op == "upsert" else None,
        "logistics_rub": _str_or_none(row.logistics_rub) if row.override_op == "upsert" else None,
        "storage_rub": _str_or_none(row.storage_rub) if row.override_op == "upsert" else None,
        "commission_rub": _str_or_none(row.commission_rub) if row.override_op == "upsert" else None,
        "fines_rub": _str_or_none(row.fines_rub) if row.override_op == "upsert" else None,
        "ad_spend_rub": _str_or_none(row.ad_spend_rub) if row.override_op == "upsert" else None,
        "tax_est_rub": _str_or_none(row.tax_est_rub) if row.override_op == "upsert" else None,
        "stock_qty": row.stock_qty if row.override_op == "upsert" else None,
        "is_oos": row.is_oos if row.override_op == "upsert" else None,
        "localization_index": (
            _str_or_none(row.localization_index) if row.override_op == "upsert" else None
        ),
        "measured_volume_l": (
            _str_or_none(row.measured_volume_l) if row.override_op == "upsert" else None
        ),
        "drr_pct": _str_or_none(row.drr_pct) if row.override_op == "upsert" else None,
        "avg_price_rub": _str_or_none(_q2(row.avg_price_rub))
        if row.override_op == "upsert"
        else None,
        "discount_pct": _str_or_none(row.discount_pct) if row.override_op == "upsert" else None,
    }


def _deserialize_override_values(
    staged: list[dict[str, Any]],
    *,
    sandbox_id: uuid.UUID,
    batch_id: uuid.UUID,
    updated_at: datetime,
) -> list[dict[str, Any]]:
    decimal_fields = {
        "orders_revenue_rub",
        "net_sales_rub",
        "cogs_rub",
        "logistics_rub",
        "storage_rub",
        "commission_rub",
        "fines_rub",
        "ad_spend_rub",
        "tax_est_rub",
        "localization_index",
        "measured_volume_l",
        "drr_pct",
        "avg_price_rub",
        "discount_pct",
    }
    payload: list[dict[str, Any]] = []
    for item in staged:
        record: dict[str, Any] = {
            "sandbox_id": sandbox_id,
            "batch_id": batch_id,
            "op_date": date.fromisoformat(item["op_date"]),
            "channel_id": int(item["channel_id"]),
            "sku_id": int(item["sku_id"]),
            "size_code": str(item["size_code"]),
            "warehouse_code": str(item["warehouse_code"]),
            "override_op": str(item["override_op"]),
            "orders_count": item["orders_count"],
            "buyouts_est_count": item["buyouts_est_count"],
            "returns_count": item["returns_count"],
            "stock_qty": item["stock_qty"],
            "is_oos": item["is_oos"],
            "updated_at": updated_at,
        }
        for field in decimal_fields:
            raw_val = item[field]
            record[field] = Decimal(raw_val) if raw_val is not None else None
        payload.append(record)
    return payload


async def _upsert_sandbox_overrides(
    session: AsyncSession,
    *,
    sandbox: Sandbox,
    batch_id: uuid.UUID,
    staged_rows: list[dict[str, Any]],
    now: datetime,
) -> int:
    if not staged_rows:
        return 0
    values = _deserialize_override_values(
        staged_rows, sandbox_id=sandbox.id, batch_id=batch_id, updated_at=now
    )
    stmt = pg_insert(SandboxOverride).values(values)
    update_cols = {
        "batch_id": stmt.excluded.batch_id,
        "override_op": stmt.excluded.override_op,
        "orders_count": stmt.excluded.orders_count,
        "buyouts_est_count": stmt.excluded.buyouts_est_count,
        "returns_count": stmt.excluded.returns_count,
        "orders_revenue_rub": stmt.excluded.orders_revenue_rub,
        "net_sales_rub": stmt.excluded.net_sales_rub,
        "cogs_rub": stmt.excluded.cogs_rub,
        "logistics_rub": stmt.excluded.logistics_rub,
        "storage_rub": stmt.excluded.storage_rub,
        "commission_rub": stmt.excluded.commission_rub,
        "fines_rub": stmt.excluded.fines_rub,
        "ad_spend_rub": stmt.excluded.ad_spend_rub,
        "tax_est_rub": stmt.excluded.tax_est_rub,
        "stock_qty": stmt.excluded.stock_qty,
        "is_oos": stmt.excluded.is_oos,
        "localization_index": stmt.excluded.localization_index,
        "measured_volume_l": stmt.excluded.measured_volume_l,
        "drr_pct": stmt.excluded.drr_pct,
        "avg_price_rub": stmt.excluded.avg_price_rub,
        "discount_pct": stmt.excluded.discount_pct,
        "updated_at": stmt.excluded.updated_at,
    }
    await session.execute(
        stmt.on_conflict_do_update(constraint="uq_sandbox_overrides_grain", set_=update_cols)
    )
    count_after = await session.scalar(
        select(func.count())
        .select_from(SandboxOverride)
        .where(SandboxOverride.sandbox_id == sandbox.id)
    )
    sandbox.override_row_count = int(count_after or 0)
    return len(values)


async def _load_28d_baselines(
    session: AsyncSession,
    *,
    channel: Channel,
    skus_by_code: dict[str, Sku],
    rows: list[ParsedOpsRow],
) -> tuple[dict[tuple[str, str, str], BaselineStats], dict[str, BaselineStats]]:
    is_b2b = channel.code == ChannelCode.B2B_1C.value
    catalog_by_sku: dict[str, BaselineStats] = {
        code: BaselineStats(
            sku_cogs_rub=sku.cogs_rub,
            catalog_base_price_rub=sku.base_b2b_price_rub if is_b2b else sku.base_retail_price_rub,
        )
        for code, sku in skus_by_code.items()
    }
    if not rows:
        return {}, catalog_by_sku

    sku_ids = [skus_by_code[r.sku_code].id for r in rows if r.sku_code in skus_by_code]
    if not sku_ids:
        return {}, catalog_by_sku

    min_upload_date = min(r.op_date for r in rows)
    lookback_start = min_upload_date - timedelta(days=28)
    max_upload_date = max(r.op_date for r in rows)

    # Pull prior 28-day non-OOS base history from daily_ops
    history_rows = (
        await session.execute(
            select(
                DailyOps.sku_id,
                DailyOps.size_code,
                DailyOps.warehouse_code,
                DailyOps.orders_count,
                DailyOps.orders_revenue_rub,
                DailyOps.avg_price_rub,
            ).where(
                DailyOps.channel_id == channel.id,
                DailyOps.sku_id.in_(set(sku_ids)),
                DailyOps.op_date >= lookback_start,
                DailyOps.op_date < max_upload_date,
                DailyOps.is_oos.is_(False),
            )
        )
    ).all()

    code_by_sku_id = {sku.id: code for code, sku in skus_by_code.items()}
    orders_bucket: dict[tuple[str, str, str], list[Decimal]] = {}
    rev_bucket: dict[tuple[str, str, str], list[Decimal]] = {}
    price_bucket: dict[tuple[str, str, str], list[Decimal]] = {}

    for sku_id, size_code, warehouse_code, orders_cnt, orders_rev, avg_price in history_rows:
        sku_code = code_by_sku_id[sku_id]
        key = (sku_code, size_code, warehouse_code)
        orders_bucket.setdefault(key, []).append(Decimal(orders_cnt))
        rev_bucket.setdefault(key, []).append(Decimal(orders_rev))
        price_bucket.setdefault(key, []).append(Decimal(avg_price))

    baselines_by_grain: dict[tuple[str, str, str], BaselineStats] = {}
    for key, ord_vals in orders_bucket.items():
        sku_code = key[0]
        base = catalog_by_sku[sku_code]
        med_orders = _decimal_median(ord_vals)
        med_rev = _decimal_median(rev_bucket[key])
        med_price = _decimal_median(price_bucket[key])
        baselines_by_grain[key] = BaselineStats(
            sku_cogs_rub=base.sku_cogs_rub,
            catalog_base_price_rub=base.catalog_base_price_rub,
            median_orders=med_orders,
            median_revenue=med_rev,
            median_avg_price=med_price,
        )
    return baselines_by_grain, catalog_by_sku


async def ingest_sandbox_csv(
    session: AsyncSession,
    *,
    sandbox_id: uuid.UUID,
    channel_code: ChannelCode,
    filename: str,
    raw_bytes: bytes,
    settings: Settings,
    now: datetime | None = None,
) -> IngestResult:
    """Parse, validate via 2-tier Circuit Breaker, and ingest CSV idempotently into a sandbox."""
    current_time = now or datetime.now(UTC)

    sandbox = await session.scalar(
        select(Sandbox).where(Sandbox.id == sandbox_id).with_for_update()
    )
    if sandbox is None:
        raise SandboxNotFoundError(f"Sandbox {sandbox_id} not found.")
    if sandbox.status != SandboxStatus.ACTIVE.value or sandbox.expires_at <= current_time:
        raise SandboxExpiredError(f"Sandbox {sandbox_id} is expired or inactive.")

    if len(raw_bytes) > settings.sandbox_max_csv_bytes:
        raise CsvQuotaError(
            "Файл слишком большой: превышен лимит размера CSV — "
            f"{format_csv_size_limit_ru(settings.sandbox_max_csv_bytes)}. "
            "Сократите период выгрузки или оставьте только нужные колонки."
        )

    parsed = parse_csv_bytes(
        raw_bytes,
        max_bytes=settings.sandbox_max_csv_bytes,
        max_rows=settings.sandbox_max_csv_rows,
    )

    # Idempotency check on (sandbox_id, file_sha256)
    existing = await session.scalar(
        select(IngestBatch).where(
            IngestBatch.sandbox_id == sandbox_id,
            IngestBatch.file_sha256 == parsed.file_sha256,
        )
    )
    if existing is not None:
        return IngestResult(batch=existing, is_duplicate=True, decision=None)

    channel = await session.scalar(select(Channel).where(Channel.code == channel_code.value))
    if channel is None:
        raise ValueError(f"Channel {channel_code.value!r} not found in database.")

    sku_rows = (await session.execute(select(Sku))).scalars().all()
    skus_by_code = {s.sku_code: s for s in sku_rows}

    baselines_by_grain, catalog_by_sku = await _load_28d_baselines(
        session, channel=channel, skus_by_code=skus_by_code, rows=parsed.rows
    )
    decision = evaluate_circuit_breaker(
        parsed,
        channel_code=channel_code,
        channel_expected_vat_pct=channel.vat_rate * Decimal("100"),
        baselines_by_grain=baselines_by_grain,
        catalog_by_sku=catalog_by_sku,
    )

    batch_id = uuid.uuid4()
    sandbox.total_upload_bytes += len(raw_bytes)
    sandbox.last_seen_at = current_time

    if decision.status == IngestBatchStatus.HARD_BLOCKED:
        batch = IngestBatch(
            id=batch_id,
            sandbox_id=sandbox.id,
            channel_code=channel.code,
            filename=filename,
            detected_encoding=parsed.detected_encoding,
            file_sha256=parsed.file_sha256,
            row_count=parsed.total_rows,
            accepted_rows=0,
            rejected_rows=parsed.total_rows,
            status=IngestBatchStatus.HARD_BLOCKED.value,
            breaker_reasons=[v.to_dict() for v in decision.violations],
            promo_context=None,
            staged_rows=None,
            created_at=current_time,
        )
        session.add(batch)
        await session.flush()
        return IngestResult(batch=batch, is_duplicate=False, decision=decision)

    serialized_rows = [
        _serialize_override_row(
            row,
            channel_id=channel.id,
            sku_id=skus_by_code[row.sku_code].id,
            sku=skus_by_code[row.sku_code],
        )
        for row in parsed.rows
    ]

    if decision.status == IngestBatchStatus.SOFT_QUARANTINE:
        batch = IngestBatch(
            id=batch_id,
            sandbox_id=sandbox.id,
            channel_code=channel.code,
            filename=filename,
            detected_encoding=parsed.detected_encoding,
            file_sha256=parsed.file_sha256,
            row_count=parsed.total_rows,
            accepted_rows=0,
            rejected_rows=0,
            status=IngestBatchStatus.SOFT_QUARANTINE.value,
            breaker_reasons=[v.to_dict() for v in decision.violations],
            promo_context=decision.promo_context,
            staged_rows=serialized_rows,
            created_at=current_time,
        )
        session.add(batch)
        await session.flush()
        return IngestResult(batch=batch, is_duplicate=False, decision=decision)

    # ACCEPTED -> merge immediately into sandbox_overrides (staged_rows stays NULL)
    batch = IngestBatch(
        id=batch_id,
        sandbox_id=sandbox.id,
        channel_code=channel.code,
        filename=filename,
        detected_encoding=parsed.detected_encoding,
        file_sha256=parsed.file_sha256,
        row_count=parsed.total_rows,
        accepted_rows=len(serialized_rows),
        rejected_rows=0,
        status=IngestBatchStatus.ACCEPTED.value,
        breaker_reasons=[],
        promo_context=decision.promo_context,
        staged_rows=None,
        created_at=current_time,
    )
    session.add(batch)
    await session.flush()
    await _upsert_sandbox_overrides(
        session,
        sandbox=sandbox,
        batch_id=batch.id,
        staged_rows=serialized_rows,
        now=current_time,
    )
    await session.flush()
    return IngestResult(batch=batch, is_duplicate=False, decision=decision)


async def confirm_quarantined_batch(
    session: AsyncSession,
    *,
    batch_id: uuid.UUID,
    actor: str,
    now: datetime | None = None,
) -> IngestBatch:
    """Confirm a soft_quarantine batch with strict lock order: sandboxes -> ingest_batches."""
    current_time = now or datetime.now(UTC)

    # Read owning sandbox_id WITHOUT locking ingest_batches first (prevents AB-BA deadlock with GC)
    owner_sandbox_id = await session.scalar(
        select(IngestBatch.sandbox_id).where(IngestBatch.id == batch_id)
    )
    if owner_sandbox_id is None:
        raise IngestBatchStateError(f"Ingest batch {batch_id} not found or has no sandbox.")

    # Lock Sandbox FIRST (matches CASCADE DELETE FROM sandboxes lock order)
    sandbox = await session.scalar(
        select(Sandbox).where(Sandbox.id == owner_sandbox_id).with_for_update()
    )
    if sandbox is None:
        raise SandboxNotFoundError(f"Sandbox {owner_sandbox_id} not found.")
    if sandbox.status != SandboxStatus.ACTIVE.value or sandbox.expires_at <= current_time:
        raise SandboxExpiredError(f"Sandbox {owner_sandbox_id} is expired or inactive.")

    # Lock IngestBatch SECOND and re-verify ownership/status/staged_rows
    batch = await session.scalar(
        select(IngestBatch).where(IngestBatch.id == batch_id).with_for_update()
    )
    if batch is None or batch.sandbox_id != sandbox.id:
        raise IngestBatchStateError(f"Ingest batch {batch_id} not found.")
    if batch.status != IngestBatchStatus.SOFT_QUARANTINE.value:
        raise IngestBatchStateError(
            f"Batch {batch_id} has status {batch.status!r}, expected 'soft_quarantine'."
        )
    if batch.staged_rows is None:
        raise IngestBatchStateError(f"Batch {batch_id} has no staged_rows to confirm.")

    merged = await _upsert_sandbox_overrides(
        session,
        sandbox=sandbox,
        batch_id=batch.id,
        staged_rows=batch.staged_rows,
        now=current_time,
    )
    batch.status = IngestBatchStatus.CONFIRMED.value
    batch.accepted_rows = merged
    batch.rejected_rows = 0
    batch.staged_rows = None
    batch.confirmed_by = actor
    batch.confirmed_at = current_time
    await session.flush()
    return batch


async def reject_quarantined_batch(
    session: AsyncSession,
    *,
    batch_id: uuid.UUID,
    actor: str,
    now: datetime | None = None,
) -> IngestBatch:
    """Reject a soft_quarantine batch with strict lock order: sandboxes -> ingest_batches."""
    current_time = now or datetime.now(UTC)

    owner_sandbox_id = await session.scalar(
        select(IngestBatch.sandbox_id).where(IngestBatch.id == batch_id)
    )
    if owner_sandbox_id is None:
        raise IngestBatchStateError(f"Ingest batch {batch_id} not found.")

    sandbox = await session.scalar(
        select(Sandbox).where(Sandbox.id == owner_sandbox_id).with_for_update()
    )
    if sandbox is None:
        raise SandboxNotFoundError(f"Sandbox {owner_sandbox_id} not found.")

    batch = await session.scalar(
        select(IngestBatch).where(IngestBatch.id == batch_id).with_for_update()
    )
    if batch is None or batch.sandbox_id != sandbox.id:
        raise IngestBatchStateError(f"Ingest batch {batch_id} not found.")
    if batch.status != IngestBatchStatus.SOFT_QUARANTINE.value:
        raise IngestBatchStateError(
            f"Batch {batch_id} has status {batch.status!r}, expected 'soft_quarantine'."
        )

    batch.status = IngestBatchStatus.REJECTED.value
    batch.accepted_rows = 0
    batch.rejected_rows = batch.row_count
    batch.staged_rows = None
    batch.confirmed_by = actor
    batch.confirmed_at = current_time
    await session.flush()
    return batch
