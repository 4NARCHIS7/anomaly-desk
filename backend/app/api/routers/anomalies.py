"""Anomalies list (CoW-merged), detail, and ACID HITL action endpoints."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.analytics.audit import run_period_audit
from backend.app.analytics.decimal_utils import ZERO
from backend.app.analytics.scanner import build_evidence_for_anomaly
from backend.app.api.deps import get_db_session, get_optional_sandbox, get_required_sandbox
from backend.app.api.presenters import (
    load_channel_sku_maps,
    present_anomaly_detail,
    present_anomaly_item,
    present_evidence_dict,
)
from backend.app.api.schemas import (
    AnomalyDetailResponse,
    AnomalyListResponse,
    AuditLogItemSchema,
    HitlActionRequest,
    HitlActionResponse,
)
from backend.app.domain.enums import AnomalySeverity, AnomalyStatus, ChannelCode
from backend.app.hitl.service import apply_hitl_action, merge_cow_anomalies
from backend.app.hitl.state_machine import (
    HitlBadRequestError,
    HitlConflictError,
    HitlNotFoundError,
)
from backend.app.integrations.exports import (
    ExportFormat,
    export_anomalies_list,
    export_incident_detail,
)
from backend.app.models import Anomaly, AnomalyAuditLog, Channel, Sandbox
from backend.app.sandbox.cow import build_effective_daily_ops_cte

router = APIRouter(prefix="/api/v1", tags=["anomalies"])


async def fetch_filtered_cow_anomalies(
    session: AsyncSession,
    *,
    sandbox_id: uuid.UUID | None,
    status_filter: AnomalyStatus | None = None,
    severity: AnomalySeverity | None = None,
    channel: ChannelCode | None = None,
    invariant_code: str | None = None,
    include_abstentions: bool = True,
) -> list[Anomaly]:
    """Fetch CoW-merged anomalies (sandbox clones shadow base rows BEFORE status filtering)."""
    scope_filter = (
        Anomaly.sandbox_id.is_(None)
        if sandbox_id is None
        else or_(Anomaly.sandbox_id.is_(None), Anomaly.sandbox_id == sandbox_id)
    )
    sql_filters: list[Any] = [scope_filter]
    if channel is not None:
        ch_id = await session.scalar(select(Channel.id).where(Channel.code == channel.value))
        if ch_id is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Channel {channel.value!r} not found.",
            )
        sql_filters.append(Anomaly.channel_id == ch_id)

    raw_rows = (await session.execute(select(Anomaly).where(*sql_filters))).scalars().all()
    merged = merge_cow_anomalies(raw_rows, sandbox_id=sandbox_id)

    filtered: list[Anomaly] = []
    for row in merged:
        if status_filter is not None and row.status != status_filter.value:
            continue
        if severity is not None and row.severity != severity.value:
            continue
        if invariant_code is not None and row.invariant_code != invariant_code:
            continue
        if not include_abstentions and row.is_abstention:
            continue
        filtered.append(row)

    return sorted(
        filtered,
        key=lambda a: (
            0 if a.sandbox_id is not None else 1,
            1 if a.is_abstention else 0,
            a.estimated_impact_rub if a.estimated_impact_rub is not None else ZERO,
            a.incident_key,
        ),
    )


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
    """List incidents visible to the caller (CoW-merged base + own sandbox if token provided)."""
    sandbox_id = sandbox.id if sandbox is not None else None
    channels_by_id, skus_by_id = await load_channel_sku_maps(session)

    ordered = await fetch_filtered_cow_anomalies(
        session,
        sandbox_id=sandbox_id,
        status_filter=status_filter,
        severity=severity,
        channel=channel,
        invariant_code=invariant_code,
        include_abstentions=include_abstentions,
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


@router.get("/anomalies/export")
async def export_anomalies_endpoint(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox | None, Depends(get_optional_sandbox)],
    fmt: Annotated[ExportFormat, Query(alias="format")] = "csv",
    status_filter: Annotated[AnomalyStatus | None, Query(alias="status")] = None,
    severity: Annotated[AnomalySeverity | None, Query()] = None,
    channel: Annotated[ChannelCode | None, Query()] = None,
    invariant_code: Annotated[str | None, Query(max_length=32)] = None,
    include_abstentions: Annotated[bool, Query()] = True,
) -> Response:
    """Export CoW-merged incident list as CSV (UTF-8 BOM), XLSX (OOXML), or Markdown.

    Declared BEFORE GET /anomalies/{anomaly_id} so FastAPI never parses 'export' as a UUID.
    """
    sandbox_id = sandbox.id if sandbox is not None else None
    channels_by_id, skus_by_id = await load_channel_sku_maps(session)
    ordered = await fetch_filtered_cow_anomalies(
        session,
        sandbox_id=sandbox_id,
        status_filter=status_filter,
        severity=severity,
        channel=channel,
        invariant_code=invariant_code,
        include_abstentions=include_abstentions,
    )
    items = [
        present_anomaly_item(a, channels_by_id=channels_by_id, skus_by_id=skus_by_id)
        for a in ordered
    ]
    payload_bytes, media_type, filename = export_anomalies_list(items, fmt=fmt)
    return Response(
        content=payload_bytes,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


async def _load_anomaly_detail_response(
    anomaly_id: uuid.UUID,
    *,
    session: AsyncSession,
    sandbox: Sandbox | None,
) -> AnomalyDetailResponse:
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


@router.get("/anomalies/{anomaly_id}", response_model=AnomalyDetailResponse)
async def get_anomaly_detail(
    anomaly_id: uuid.UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox | None, Depends(get_optional_sandbox)],
) -> AnomalyDetailResponse:
    """Return full incident card with FactLedger, Waterfall, Shapley, events, reviews, and audit."""
    return await _load_anomaly_detail_response(anomaly_id, session=session, sandbox=sandbox)


@router.get("/anomalies/{anomaly_id}/export")
async def export_single_anomaly_endpoint(
    anomaly_id: uuid.UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox | None, Depends(get_optional_sandbox)],
    fmt: Annotated[ExportFormat, Query(alias="format")] = "md",
) -> Response:
    """Export one incident with verified FactLedger numbers, quotes, and audit trail."""
    detail = await _load_anomaly_detail_response(anomaly_id, session=session, sandbox=sandbox)
    payload_bytes, media_type, filename = export_incident_detail(detail, fmt=fmt)
    return Response(
        content=payload_bytes,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/anomalies/{anomaly_id}/actions", response_model=HitlActionResponse)
async def execute_hitl_action(
    anomaly_id: uuid.UUID,
    payload: HitlActionRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox, Depends(get_required_sandbox)],
    idempotency_key_header: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> HitlActionResponse:
    """Apply an ACID, version-locked, idempotent HITL state transition inside caller's sandbox."""
    effective_key = (
        idempotency_key_header.strip()
        if idempotency_key_header and idempotency_key_header.strip()
        else (payload.idempotency_key.strip() if payload.idempotency_key else "")
    )
    if not effective_key:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Provide Idempotency-Key header or body.idempotency_key.",
        )

    try:
        result = await apply_hitl_action(
            session,
            anomaly_id=anomaly_id,
            sandbox=sandbox,
            target_status=AnomalyStatus(payload.target_status),
            expected_version=payload.expected_version,
            idempotency_key=effective_key,
            actor=payload.actor,
            actor_channel=payload.actor_channel,
            reason=payload.reason,
            requested_action=payload.proposed_action,
        )
    except HitlNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=exc.detail) from exc
    except HitlConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.detail) from exc
    except HitlBadRequestError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=exc.detail
        ) from exc

    await session.commit()
    channels_by_id, skus_by_id = await load_channel_sku_maps(session)
    return HitlActionResponse(
        anomaly=present_anomaly_item(
            result.anomaly, channels_by_id=channels_by_id, skus_by_id=skus_by_id
        ),
        audit_entry=AuditLogItemSchema(
            id=result.audit_log.id,
            from_status=result.audit_log.from_status,
            to_status=result.audit_log.to_status,
            action_enum=result.audit_log.action_enum,
            actor=result.audit_log.actor,
            actor_channel=result.audit_log.actor_channel,
            reason=result.audit_log.reason,
            idempotency_key=result.audit_log.idempotency_key,
            metadata_json=result.audit_log.metadata_json,
            created_at=result.audit_log.created_at,
        ),
        outbox_job_ids=list(result.outbox_job_ids),
        idempotent_replay=result.idempotent_replay,
        cloned_from_base_id=result.cloned_from_base_id,
    )
