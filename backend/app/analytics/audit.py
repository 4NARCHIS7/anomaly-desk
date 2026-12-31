"""SQL Period Audit running directly over CoW effective_daily_ops CTE & weekly_settlement."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.analytics.decimal_utils import ZERO, q4
from backend.app.domain.promo_calendar import match_rf_promo
from backend.app.models import Channel, DailyOps, SandboxOverride, Sku, WeeklySettlement
from backend.app.sandbox.cow import build_effective_daily_ops_cte

AccountingBadge = Literal["estimated", "settled", "mixed"]
AuditStatus = Literal["ok", "warning", "critical"]


@dataclass(frozen=True, slots=True)
class PeriodAuditResult:
    """Deterministic data quality and accounting contour audit for a date window."""

    start_date: date
    end_date: date
    channel_code: str | None
    sandbox_id: str | None
    expected_days: int
    present_days: int
    completeness_pct: Decimal
    missing_dates: tuple[date, ...]
    total_rows: int
    overridden_rows_count: int
    duplicate_grains: int
    negative_or_invalid_rows: int
    oos_rows: int
    oos_share_pct: Decimal
    total_cohorts: int
    open_cohorts: int
    open_cohort_share_pct: Decimal
    promo_days_in_window: tuple[date, ...]
    promo_codes: tuple[str, ...]
    accounting_badge: AccountingBadge
    audit_status: AuditStatus
    issues_ru: tuple[str, ...]


def determine_accounting_badge(
    total_cohorts: int,
    open_cohorts: int,
    open_cohort_share_pct: Decimal,
) -> AccountingBadge:
    """Classify period accounting contour as settled, mixed, or estimated."""
    if total_cohorts <= 0:
        return "estimated"
    if open_cohorts == 0:
        return "settled"
    if open_cohort_share_pct >= Decimal("0.5000"):
        return "estimated"
    return "mixed"


MAX_AUDIT_SPAN_DAYS = 366


async def run_period_audit(
    session: AsyncSession,
    *,
    sandbox_id: uuid.UUID | None,
    start_date: date,
    end_date: date,
    channel_code: str | None = None,
) -> PeriodAuditResult:
    """Execute SQL Period Audit over build_effective_daily_ops_cte and weekly_settlement."""
    if end_date < start_date:
        raise ValueError("end_date must be >= start_date.")
    if (end_date - start_date).days > MAX_AUDIT_SPAN_DAYS:
        raise ValueError(f"Date range exceeds maximum of {MAX_AUDIT_SPAN_DAYS} days.")
    channel_id: int | None = None
    if channel_code is not None:
        channel_id = await session.scalar(select(Channel.id).where(Channel.code == channel_code))
        if channel_id is None:
            raise ValueError(f"Unknown channel_code: {channel_code!r}")

    cte = build_effective_daily_ops_cte(
        sandbox_id,
        start_date=start_date,
        end_date=end_date,
        channel_id=channel_id,
    )

    invalid_expr = or_(
        cte.c.orders_count < 0,
        cte.c.buyouts_est_count < 0,
        cte.c.net_sales_rub < 0,
        cte.c.cogs_rub < 0,
        cte.c.logistics_rub < 0,
        cte.c.avg_price_rub < 0,
        (cte.c.orders_count > 0) & (cte.c.avg_price_rub == 0),
        (cte.c.orders_count > 0) & (cte.c.avg_price_rub < Sku.cogs_rub),
    )

    agg_stmt = select(
        func.count().label("total_rows"),
        func.coalesce(func.sum(case((cte.c.is_overridden.is_(True), 1), else_=0)), 0).label(
            "overridden_rows"
        ),
        func.coalesce(func.sum(case((cte.c.is_oos.is_(True), 1), else_=0)), 0).label("oos_rows"),
        func.coalesce(func.sum(case((invalid_expr, 1), else_=0)), 0).label("invalid_rows"),
    ).select_from(cte.join(Sku, cte.c.sku_id == Sku.id))
    agg_row = (await session.execute(agg_stmt)).mappings().one()

    total_rows = int(agg_row["total_rows"] or 0)
    overridden_rows = int(agg_row["overridden_rows"] or 0)
    oos_rows = int(agg_row["oos_rows"] or 0)
    invalid_rows = int(agg_row["invalid_rows"] or 0)

    # Distinct present dates inside the CTE
    present_date_rows = (
        (await session.execute(select(cte.c.op_date).distinct().order_by(cte.c.op_date)))
        .scalars()
        .all()
    )
    present_set = set(present_date_rows)

    expected_days = max(0, (end_date - start_date).days + 1)
    all_dates = [start_date + timedelta(days=i) for i in range(expected_days)]
    missing_dates = tuple(d for d in all_dates if d not in present_set)
    present_days = len(present_set)
    completeness_pct = (
        q4(Decimal(present_days) / Decimal(expected_days)) if expected_days > 0 else ZERO
    )
    oos_share_pct = q4(Decimal(oos_rows) / Decimal(total_rows)) if total_rows > 0 else ZERO

    # Duplicate grain check in underlying tables (should be 0 due to UNIQUE constraints)
    dup_base_subq = (
        select(func.count().label("cnt"))
        .select_from(DailyOps)
        .where(DailyOps.op_date >= start_date, DailyOps.op_date <= end_date)
        .group_by(
            DailyOps.op_date,
            DailyOps.channel_id,
            DailyOps.sku_id,
            DailyOps.size_code,
            DailyOps.warehouse_code,
        )
        .having(func.count() > 1)
        .subquery()
    )
    dup_base = int((await session.scalar(select(func.count()).select_from(dup_base_subq))) or 0)
    dup_sbx = 0
    if sandbox_id is not None:
        dup_sbx_subq = (
            select(func.count().label("cnt"))
            .select_from(SandboxOverride)
            .where(
                SandboxOverride.sandbox_id == sandbox_id,
                SandboxOverride.op_date >= start_date,
                SandboxOverride.op_date <= end_date,
            )
            .group_by(
                SandboxOverride.op_date,
                SandboxOverride.channel_id,
                SandboxOverride.sku_id,
                SandboxOverride.size_code,
                SandboxOverride.warehouse_code,
            )
            .having(func.count() > 1)
            .subquery()
        )
        dup_sbx = int((await session.scalar(select(func.count()).select_from(dup_sbx_subq))) or 0)
    duplicate_grains = dup_base + dup_sbx

    # Contour 2 (weekly_settlement) open cohort share overlapping the window
    cohort_start_monday = start_date - timedelta(days=start_date.weekday())
    ws_filters = [
        WeeklySettlement.order_cohort_week >= cohort_start_monday,
        WeeklySettlement.order_cohort_week <= end_date,
    ]
    if channel_id is not None:
        ws_filters.append(WeeklySettlement.channel_id == channel_id)

    ws_agg = (
        (
            await session.execute(
                select(
                    func.count().label("total_cohorts"),
                    func.coalesce(
                        func.sum(case((WeeklySettlement.is_cohort_closed.is_(False), 1), else_=0)),
                        0,
                    ).label("open_cohorts"),
                ).where(*ws_filters)
            )
        )
        .mappings()
        .one()
    )

    total_cohorts = int(ws_agg["total_cohorts"] or 0)
    open_cohorts = int(ws_agg["open_cohorts"] or 0)
    open_cohort_share = (
        q4(Decimal(open_cohorts) / Decimal(total_cohorts)) if total_cohorts > 0 else ZERO
    )
    badge = determine_accounting_badge(total_cohorts, open_cohorts, open_cohort_share)

    # Promo calendar annotation
    promo_days: list[date] = []
    promo_codes_seen: list[str] = []
    for d in all_dates:
        pw = match_rf_promo(d)
        if pw is not None:
            promo_days.append(d)
            if pw.code not in promo_codes_seen:
                promo_codes_seen.append(pw.code)

    issues: list[str] = []
    if missing_dates:
        issues.append(f"Отсутствуют данные за {len(missing_dates)} дн. из {expected_days}.")
    if duplicate_grains > 0:
        issues.append(f"Найдены дубликаты зерна: {duplicate_grains}.")
    if invalid_rows > 0:
        issues.append(f"Обнаружены битые строки или цена ниже себестоимости: {invalid_rows} шт.")
    if oos_share_pct > Decimal("0.1000"):
        issues.append(f"Повышенная доля OOS-строк: {oos_share_pct * Decimal('100'):.1f}%.")
    if open_cohorts > 0:
        issues.append(
            f"Открытые когорты выкупа (лаг 14–21 дн.): {open_cohorts} из {total_cohorts} "
            f"({open_cohort_share * Decimal('100'):.1f}%)."
        )

    if duplicate_grains > 0 or invalid_rows > 0 or completeness_pct < Decimal("0.9000"):
        audit_status: AuditStatus = "critical"
    elif (
        missing_dates or oos_share_pct > Decimal("0.1000") or open_cohort_share > Decimal("0.2000")
    ):
        audit_status = "warning"
    else:
        audit_status = "ok"

    return PeriodAuditResult(
        start_date=start_date,
        end_date=end_date,
        channel_code=channel_code,
        sandbox_id=str(sandbox_id) if sandbox_id is not None else None,
        expected_days=expected_days,
        present_days=present_days,
        completeness_pct=completeness_pct,
        missing_dates=missing_dates,
        total_rows=total_rows,
        overridden_rows_count=overridden_rows,
        duplicate_grains=duplicate_grains,
        negative_or_invalid_rows=invalid_rows,
        oos_rows=oos_rows,
        oos_share_pct=oos_share_pct,
        total_cohorts=total_cohorts,
        open_cohorts=open_cohorts,
        open_cohort_share_pct=open_cohort_share,
        promo_days_in_window=tuple(promo_days),
        promo_codes=tuple(promo_codes_seen),
        accounting_badge=badge,
        audit_status=audit_status,
        issues_ru=tuple(issues),
    )
