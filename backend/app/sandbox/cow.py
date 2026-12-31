"""SQLAlchemy Core Copy-on-Write CTE merging read-only daily_ops with sandbox_overrides."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import CTE, and_, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.domain.enums import OverrideOp
from backend.app.models import DailyOps, SandboxOverride

# Non-nullable DailyOps metric columns get explicit SQL defaults so FULL OUTER JOIN on a brand-new
# CSV grain never emits NULL into downstream analytics (invariants/waterfall/audit).
_METRIC_DEFAULTS: tuple[tuple[str, Any], ...] = (
    ("orders_count", 0),
    ("buyouts_est_count", 0),
    ("returns_count", 0),
    ("orders_revenue_rub", Decimal("0.00")),
    ("net_sales_rub", Decimal("0.00")),
    ("cogs_rub", Decimal("0.00")),
    ("logistics_rub", Decimal("0.00")),
    ("storage_rub", Decimal("0.00")),
    ("commission_rub", Decimal("0.00")),
    ("fines_rub", Decimal("0.00")),
    ("ad_spend_rub", Decimal("0.00")),
    ("tax_est_rub", Decimal("0.00")),
    ("stock_qty", 0),
    ("is_oos", False),
    ("localization_index", None),
    ("measured_volume_l", None),
    ("drr_pct", Decimal("0.0000")),
    ("avg_price_rub", Decimal("0.00")),
    ("discount_pct", Decimal("0.0000")),
)
_METRIC_COLUMNS: tuple[str, ...] = tuple(col for col, _ in _METRIC_DEFAULTS)


def build_effective_daily_ops_cte(
    sandbox_id: uuid.UUID | None,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    channel_id: int | None = None,
    sku_id: int | None = None,
    cte_name: str = "effective_daily_ops",
) -> CTE:
    """Return a SQL CTE representing read-only daily_ops overlaid with sandbox_overrides.

    - Never mutates the base 90-day `daily_ops` table.
    - Supports partial/full upserts, new grain rows, and `override_op = 'delete'` tombstones.
    """
    base_filters: list[Any] = []
    if start_date is not None:
        base_filters.append(DailyOps.op_date >= start_date)
    if end_date is not None:
        base_filters.append(DailyOps.op_date <= end_date)
    if channel_id is not None:
        base_filters.append(DailyOps.channel_id == channel_id)
    if sku_id is not None:
        base_filters.append(DailyOps.sku_id == sku_id)

    if sandbox_id is None:
        base_stmt = select(
            DailyOps.op_date.label("op_date"),
            DailyOps.channel_id.label("channel_id"),
            DailyOps.sku_id.label("sku_id"),
            DailyOps.size_code.label("size_code"),
            DailyOps.warehouse_code.label("warehouse_code"),
            *(getattr(DailyOps, col).label(col) for col in _METRIC_COLUMNS),
            literal(False).label("is_overridden"),
        )
        if base_filters:
            base_stmt = base_stmt.where(*base_filters)
        return base_stmt.cte(cte_name)

    base_subq = select(DailyOps).where(*base_filters).subquery("base_ops")

    ov_filters: list[Any] = [SandboxOverride.sandbox_id == sandbox_id]
    if start_date is not None:
        ov_filters.append(SandboxOverride.op_date >= start_date)
    if end_date is not None:
        ov_filters.append(SandboxOverride.op_date <= end_date)
    if channel_id is not None:
        ov_filters.append(SandboxOverride.channel_id == channel_id)
    if sku_id is not None:
        ov_filters.append(SandboxOverride.sku_id == sku_id)
    ov_subq = select(SandboxOverride).where(*ov_filters).subquery("sbx_ov")

    join_cond = and_(
        base_subq.c.op_date == ov_subq.c.op_date,
        base_subq.c.channel_id == ov_subq.c.channel_id,
        base_subq.c.sku_id == ov_subq.c.sku_id,
        base_subq.c.size_code == ov_subq.c.size_code,
        base_subq.c.warehouse_code == ov_subq.c.warehouse_code,
    )

    merged_stmt = (
        select(
            func.coalesce(ov_subq.c.op_date, base_subq.c.op_date).label("op_date"),
            func.coalesce(ov_subq.c.channel_id, base_subq.c.channel_id).label("channel_id"),
            func.coalesce(ov_subq.c.sku_id, base_subq.c.sku_id).label("sku_id"),
            func.coalesce(ov_subq.c.size_code, base_subq.c.size_code).label("size_code"),
            func.coalesce(ov_subq.c.warehouse_code, base_subq.c.warehouse_code).label(
                "warehouse_code"
            ),
            *(
                (
                    func.coalesce(
                        getattr(ov_subq.c, col), getattr(base_subq.c, col), literal(default_val)
                    )
                    if default_val is not None
                    else func.coalesce(getattr(ov_subq.c, col), getattr(base_subq.c, col))
                ).label(col)
                for col, default_val in _METRIC_DEFAULTS
            ),
            ov_subq.c.id.is_not(None).label("is_overridden"),
        )
        .select_from(base_subq.outerjoin(ov_subq, join_cond, full=True))
        .where(ov_subq.c.override_op.is_distinct_from(OverrideOp.DELETE.value))
    )
    return merged_stmt.cte(cte_name)


async def fetch_effective_daily_ops(
    session: AsyncSession,
    sandbox_id: uuid.UUID | None,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    channel_id: int | None = None,
    sku_id: int | None = None,
) -> list[dict[str, Any]]:
    """Execute the CoW CTE and return ordered effective daily_ops rows as dicts."""
    cte = build_effective_daily_ops_cte(
        sandbox_id,
        start_date=start_date,
        end_date=end_date,
        channel_id=channel_id,
        sku_id=sku_id,
    )
    stmt = select(cte).order_by(
        cte.c.op_date,
        cte.c.channel_id,
        cte.c.sku_id,
        cte.c.size_code,
        cte.c.warehouse_code,
    )
    rows = (await session.execute(stmt)).mappings().all()
    return [dict(r) for r in rows]
