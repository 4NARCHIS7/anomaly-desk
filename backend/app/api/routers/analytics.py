"""POST /api/v1/analytics/decompose and GET /api/v1/analytics/audit over CoW CTE."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.analytics.audit import run_period_audit
from backend.app.analytics.shapley import RevenuePeriodInput, compute_shapley_revenue
from backend.app.analytics.waterfall import PnlRow, compute_pnl_waterfall, pnl_row_from_mapping
from backend.app.api.deps import get_db_session, get_optional_sandbox
from backend.app.api.presenters import (
    load_channel_sku_maps,
    present_period_audit,
    present_shapley,
    present_waterfall,
)
from backend.app.api.schemas import (
    DecomposeRequest,
    DecomposeResponse,
    PeriodAuditResponse,
)
from backend.app.domain.enums import ChannelCode
from backend.app.models import Channel, Sandbox, Sku
from backend.app.sandbox.cow import build_effective_daily_ops_cte, fetch_effective_daily_ops

router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"])


@router.post("/decompose", response_model=DecomposeResponse)
async def decompose_periods(
    payload: DecomposeRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox | None, Depends(get_optional_sandbox)],
) -> DecomposeResponse:
    """Compute exact kopek-reconciled Additive P&L Waterfall and 3-factor Shapley over CoW CTE."""
    sandbox_id = sandbox.id if sandbox is not None else None
    channels_by_id, skus_by_id = await load_channel_sku_maps(session)

    channel_id: int | None = None
    if payload.channel_code is not None:
        ch_id = await session.scalar(
            select(Channel.id).where(Channel.code == payload.channel_code.value)
        )
        if ch_id is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Channel {payload.channel_code.value!r} not found.",
            )
        channel_id = ch_id

    sku_id: int | None = None
    if payload.sku_code is not None:
        s_id = await session.scalar(select(Sku.id).where(Sku.sku_code == payload.sku_code))
        if s_id is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"SKU {payload.sku_code!r} not found.",
            )
        sku_id = s_id

    fetch_start = min(payload.baseline_start, payload.current_start)
    fetch_end = max(payload.baseline_end, payload.current_end)

    raw_rows = await fetch_effective_daily_ops(
        session,
        sandbox_id,
        start_date=fetch_start,
        end_date=fetch_end,
        channel_id=channel_id,
        sku_id=sku_id,
    )

    baseline_rows: list[PnlRow] = []
    current_rows: list[PnlRow] = []
    for r in raw_rows:
        if (
            payload.warehouse_code is not None
            and str(r["warehouse_code"]) != payload.warehouse_code
        ):
            continue
        op_d: date = r["op_date"]
        pnl_row = pnl_row_from_mapping(
            r,
            channel_code=channels_by_id[int(r["channel_id"])].code,
            sku_code=skus_by_id[int(r["sku_id"])].sku_code,
        )
        if payload.baseline_start <= op_d <= payload.baseline_end:
            baseline_rows.append(pnl_row)
        if payload.current_start <= op_d <= payload.current_end:
            current_rows.append(pnl_row)

    wf = compute_pnl_waterfall(baseline_rows, current_rows, group_by=payload.group_by)
    sh = compute_shapley_revenue(
        RevenuePeriodInput.from_pnl_rows(baseline_rows),
        RevenuePeriodInput.from_pnl_rows(current_rows),
    )

    return DecomposeResponse(
        baseline_start=payload.baseline_start,
        baseline_end=payload.baseline_end,
        current_start=payload.current_start,
        current_end=payload.current_end,
        is_sandbox=sandbox is not None,
        waterfall=present_waterfall(wf),
        shapley=present_shapley(sh),
    )


@router.get("/audit", response_model=PeriodAuditResponse)
async def get_period_audit(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox | None, Depends(get_optional_sandbox)],
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
    channel: Annotated[ChannelCode | None, Query()] = None,
) -> PeriodAuditResponse:
    """Run deterministic SQL Period Audit over effective CoW daily_ops and weekly_settlement."""
    sandbox_id = sandbox.id if sandbox is not None else None

    if end_date is None:
        anchor_cte = build_effective_daily_ops_cte(sandbox_id)
        max_date = await session.scalar(select(func.max(anchor_cte.c.op_date)))
        resolved_end = max_date if max_date is not None else date.today()
    else:
        resolved_end = end_date

    resolved_start = start_date if start_date is not None else resolved_end - timedelta(days=29)
    if resolved_end < resolved_start:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="end_date must be >= start_date.",
        )
    if (resolved_end - resolved_start).days > 366:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Date range exceeds maximum of 366 days.",
        )

    try:
        audit = await run_period_audit(
            session,
            sandbox_id=sandbox_id,
            start_date=resolved_start,
            end_date=resolved_end,
            channel_code=channel.value if channel is not None else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    return present_period_audit(audit)
