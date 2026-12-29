"""GET /api/v1/anomalies and GET /api/v1/anomalies/{id} with read-only FactLedger detail."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.analytics.audit import run_period_audit
from backend.app.analytics.decimal_utils import ZERO
from backend.app.analytics.scanner import build_evidence_for_anomaly
from backend.app.api.deps import get_db_session, get_optional_sandbox
from backend.app.api.presenters import (
    load_channel_sku_maps,
    present_anomaly_detail,
    present_anomaly_item,
    present_evidence_dict,
)
from backend.app.api.schemas import AnomalyDetailResponse, AnomalyListResponse
from backend.app.domain.enums import AnomalySeverity, AnomalyStatus, ChannelCode
from backend.app.models import Anomaly, AnomalyAuditLog, Channel, Sandbox
from backend.app.sandbox.cow import build_effective_daily_ops_cte

router = APIRouter(prefix="/api/v1", tags=["anomalies"])


@router.get("/anomalies", response_model=AnomalyListResponse)
async def list_anomalies(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox | None, Depends(get_optional_sandbox)],
    status_filter: Annotated[AnomalyStatus | None, Query(alias="status")] = None,
    severity: Annotated[AnomalySeverity | None, Query()] = None,
    channel: Annotated[ChannelCode | None, Query()] = None,
    invariant_code: Annotated[str | None, Query(max_length=32)] = None,
    include_abstentions: Annotated[bool, Query()] = True,
) -> AnomalyListResponse:
    """List incidents visible to the caller (base + own sandbox if token provided)."""
    sandbox_id = sandbox.id if sandbox is not None else None
    channels_by_id, skus_by_id = await load_channel_sku_maps(session)

    scope_filter = (
        Anomaly.sandbox_id.is_(None)
        if sandbox_id is None
        else or_(Anomaly.sandbox_id.is_(None), Anomaly.sandbox_id == sandbox_id)
    )
    filters: list[Any] = [scope_filter]

    if status_filter is not None:
        filters.append(Anomaly.status == status_filter.value)
    if severity is not None:
        filters.append(Anomaly.severity == severity.value)
    if invariant_code is not None:
        filters.append(Anomaly.invariant_code == invariant_code)
    if not include_abstentions:
        filters.append(Anomaly.is_abstention.is_(False))
    if channel is not None:
        ch_id = await session.scalar(select(Channel.id).where(Channel.code == channel.value))
        if ch_id is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Channel {channel.value!r} not found.",
            )
        filters.append(Anomaly.channel_id == ch_id)

    rows = (await session.execute(select(Anomaly).where(*filters))).scalars().all()

    # Sort: sandbox incidents first, then non-abstentions by worst impact, abstentions last
    ordered = sorted(
        rows,
        key=lambda a: (
            0 if a.sandbox_id is not None else 1,
            1 if a.is_abstention else 0,
            a.estimated_impact_rub if a.estimated_impact_rub is not None else ZERO,
            a.incident_key,
        ),
    )

    counts_by_status: dict[str, int] = {}
    counts_by_severity: dict[str, int] = {}
    for a in ordered:
        counts_by_status[a.status] = counts_by_status.get(a.status, 0) + 1
        counts_by_severity[a.severity] = counts_by_severity.get(a.severity, 0) + 1

    # Compute current accounting contour badge over trailing 30 days
    anchor_cte = build_effective_daily_ops_cte(sandbox_id)
    max_date = await session.scalar(select(func.max(anchor_cte.c.op_date)))
    end_d = max_date if max_date is not None else date.today()
    audit = await run_period_audit(
        session,
        sandbox_id=sandbox_id,
        start_date=end_d - timedelta(days=29),
        end_date=end_d,
        channel_code=channel.value if channel is not None else None,
    )

    items = [
        present_anomaly_item(a, channels_by_id=channels_by_id, skus_by_id=skus_by_id)
        for a in ordered
    ]
    return AnomalyListResponse(
        items=items,
        total=len(items),
        counts_by_status=counts_by_status,
        counts_by_severity=counts_by_severity,
        accounting_badge=audit.accounting_badge,
        is_sandbox=sandbox is not None,
    )


@router.get("/anomalies/{anomaly_id}", response_model=AnomalyDetailResponse)
async def get_anomaly_detail(
    anomaly_id: uuid.UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox | None, Depends(get_optional_sandbox)],
) -> AnomalyDetailResponse:
    """Return full incident card with FactLedger, Waterfall, Shapley, events, reviews, and audit."""
    anomaly = await session.scalar(select(Anomaly).where(Anomaly.id == anomaly_id))
    if anomaly is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Anomaly not found.",
        )

    # Anti-IDOR boundary: sandbox-owned incidents are visible only to the owning sandbox token
    if anomaly.sandbox_id is not None and (sandbox is None or sandbox.id != anomaly.sandbox_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Anomaly not found.",
        )

    channels_by_id, skus_by_id = await load_channel_sku_maps(session)
    audit_logs = (
        (
            await session.execute(
                select(AnomalyAuditLog)
                .where(AnomalyAuditLog.anomaly_id == anomaly.id)
                .order_by(AnomalyAuditLog.created_at.asc(), AnomalyAuditLog.id.asc())
            )
        )
        .scalars()
        .all()
    )

    if anomaly.fact_ledger_json is not None:
        evidence_dict: dict[str, Any] = anomaly.fact_ledger_json
    else:
        # Strict read-only fallback: compute on the fly without mutating DB state on GET
        packet = await build_evidence_for_anomaly(
            session,
            anomaly=anomaly,
            sandbox_id=anomaly.sandbox_id,
        )
        evidence_dict = present_evidence_dict(packet)

    return present_anomaly_detail(
        anomaly,
        evidence_dict=evidence_dict,
        audit_logs=audit_logs,
        channels_by_id=channels_by_id,
        skus_by_id=skus_by_id,
    )
