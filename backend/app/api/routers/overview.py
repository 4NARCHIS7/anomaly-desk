"""GET /api/v1/overview — 30-second executive P&L & anomaly facade over CoW CTE."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.analytics.audit import run_period_audit
from backend.app.analytics.decimal_utils import ZERO, q2
from backend.app.analytics.waterfall import PnlRow, aggregate_pnl, pnl_row_from_mapping
from backend.app.api.deps import get_db_session, get_optional_sandbox
from backend.app.api.presenters import load_channel_sku_maps, present_overview_pnl_summary
from backend.app.api.schemas import (
    OverviewAnomalyMarker,
    OverviewBleederItem,
    OverviewResponse,
    OverviewTimeseriesPoint,
)
from backend.app.domain.enums import AnomalyStatus, ChannelCode
from backend.app.domain.promo_calendar import match_rf_promo
from backend.app.hitl.service import merge_cow_anomalies
from backend.app.models import Anomaly, Channel, Sandbox
from backend.app.sandbox.cow import build_effective_daily_ops_cte, fetch_effective_daily_ops

router = APIRouter(prefix="/api/v1", tags=["overview"])


MAX_OVERVIEW_SPAN_DAYS = 93


@router.get("/overview", response_model=OverviewResponse)
async def get_overview(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox | None, Depends(get_optional_sandbox)],
    days: Annotated[int, Query(ge=7, le=90)] = 30,
    channel: Annotated[ChannelCode | None, Query()] = None,
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> OverviewResponse:
    """Return 4 classic P&L rows, daily timeseries with anomaly markers, and top bleeders."""
    if start_date is not None and end_date is not None:
        if end_date < start_date:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="end_date must be >= start_date.",
            )
        if (end_date - start_date).days > MAX_OVERVIEW_SPAN_DAYS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Date range exceeds maximum of {MAX_OVERVIEW_SPAN_DAYS} days for overview.",
            )

    sandbox_id = sandbox.id if sandbox is not None else None
    channels_by_id, skus_by_id = await load_channel_sku_maps(session)

    channel_id: int | None = None
    if channel is not None:
        ch_obj = await session.scalar(select(Channel).where(Channel.code == channel.value))
        if ch_obj is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Channel {channel.value!r} not found.",
            )
        channel_id = ch_obj.id

    # Anchor end_date to the latest available op_date in CoW CTE when omitted
    if end_date is None:
        anchor_cte = build_effective_daily_ops_cte(sandbox_id, channel_id=channel_id)
        max_date = await session.scalar(select(func.max(anchor_cte.c.op_date)))
        resolved_end = max_date if max_date is not None else date.today()
    else:
        resolved_end = end_date

    resolved_start = (
        start_date if start_date is not None else resolved_end - timedelta(days=days - 1)
    )
    if resolved_end < resolved_start:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="end_date must be >= start_date.",
        )
    if (resolved_end - resolved_start).days > MAX_OVERVIEW_SPAN_DAYS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Date range exceeds maximum of {MAX_OVERVIEW_SPAN_DAYS} days for overview.",
        )

    span_days = (resolved_end - resolved_start).days + 1
    prev_end = resolved_start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=span_days - 1)

    raw_rows = await fetch_effective_daily_ops(
        session,
        sandbox_id,
        start_date=prev_start,
        end_date=resolved_end,
        channel_id=channel_id,
    )

    prev_pnl: list[PnlRow] = []
    cur_pnl: list[PnlRow] = []
    cur_by_date: dict[date, list[PnlRow]] = {}

    for row in raw_rows:
        op_d: date = row["op_date"]
        pnl_row = pnl_row_from_mapping(
            row,
            channel_code=channels_by_id[int(row["channel_id"])].code,
            sku_code=skus_by_id[int(row["sku_id"])].sku_code,
        )
        if prev_start <= op_d <= prev_end:
            prev_pnl.append(pnl_row)
        if resolved_start <= op_d <= resolved_end:
            cur_pnl.append(pnl_row)
            cur_by_date.setdefault(op_d, []).append(pnl_row)

    current_totals = aggregate_pnl(cur_pnl)
    previous_totals = aggregate_pnl(prev_pnl)
    pnl_summary = present_overview_pnl_summary(current_totals, previous_totals)

    # Fetch anomalies visible to this session (CoW clones strictly shadow base rows by incident_key)
    scope_filter = (
        Anomaly.sandbox_id.is_(None)
        if sandbox_id is None
        else or_(Anomaly.sandbox_id.is_(None), Anomaly.sandbox_id == sandbox_id)
    )
    anom_filters = [scope_filter]
    if channel_id is not None:
        anom_filters.append(Anomaly.channel_id == channel_id)
    raw_anomalies = (await session.execute(select(Anomaly).where(*anom_filters))).scalars().all()
    anomalies = merge_cow_anomalies(raw_anomalies, sandbox_id=sandbox_id)

    # Build daily timeseries with promo + anomaly point markers
    timeseries: list[OverviewTimeseriesPoint] = []
    for offset in range(span_days):
        d = resolved_start + timedelta(days=offset)
        day_tot = aggregate_pnl(cur_by_date.get(d, ()))
        promo = match_rf_promo(d)
        markers = [
            OverviewAnomalyMarker(
                anomaly_id=a.id,
                incident_key=a.incident_key,
                title_ru=a.title_ru,
                severity=a.severity,
                invariant_code=a.invariant_code,
                is_abstention=a.is_abstention,
            )
            for a in anomalies
            if a.period_start <= d <= a.period_end
        ]
        timeseries.append(
            OverviewTimeseriesPoint(
                op_date=d,
                net_sales_rub=str(day_tot.net_sales_rub),
                cogs_rub=str(day_tot.cogs_rub),
                channel_and_tax_costs_rub=str(day_tot.channel_and_tax_costs_rub),
                net_profit_rub=str(day_tot.net_profit_rub),
                orders_count=day_tot.orders_count,
                is_promo=promo is not None,
                promo_code=promo.code if promo is not None else None,
                anomaly_markers=markers,
            )
        )

    # Rank top bleeders: worst financial loss (most negative RUB) first, abstentions last
    def _bleeder_sort_key(a: Anomaly) -> tuple[int, Decimal, str]:
        impact = a.estimated_impact_rub if a.estimated_impact_rub is not None else ZERO
        return (1 if a.is_abstention else 0, impact, a.incident_key)

    sorted_anomalies = sorted(anomalies, key=_bleeder_sort_key)
    top_bleeders = [
        OverviewBleederItem(
            anomaly_id=a.id,
            incident_key=a.incident_key,
            title_ru=a.title_ru,
            channel_code=channels_by_id[a.channel_id].code,
            sku_code=skus_by_id[a.sku_id].sku_code if a.sku_id is not None else None,
            warehouse_code=a.warehouse_code,
            severity=a.severity,
            status=a.status,
            invariant_code=a.invariant_code,
            proposed_action=a.proposed_action,
            estimated_impact_rub=(
                str(q2(a.estimated_impact_rub)) if a.estimated_impact_rub is not None else None
            ),
            is_abstention=a.is_abstention,
            period_start=a.period_start,
            period_end=a.period_end,
        )
        for a in sorted_anomalies[:8]
    ]

    active_statuses = {AnomalyStatus.NEW.value, AnomalyStatus.NOTIFIED.value}
    active_count = sum(1 for a in anomalies if a.status in active_statuses and not a.is_abstention)

    audit = await run_period_audit(
        session,
        sandbox_id=sandbox_id,
        start_date=resolved_start,
        end_date=resolved_end,
        channel_code=channel.value if channel is not None else None,
    )

    return OverviewResponse(
        period_start=resolved_start,
        period_end=resolved_end,
        previous_start=prev_start,
        previous_end=prev_end,
        channel_code=channel.value if channel is not None else None,
        accounting_badge=audit.accounting_badge,
        open_cohort_share_pct=str(audit.open_cohort_share_pct),
        audit_status=audit.audit_status,
        is_sandbox=sandbox is not None,
        sandbox_override_count=sandbox.override_row_count if sandbox is not None else 0,
        active_anomalies_count=active_count,
        pnl_summary=pnl_summary,
        timeseries=timeseries,
        top_bleeders=top_bleeders,
    )
