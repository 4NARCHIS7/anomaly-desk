"""CoW-aware analytics scanner persisting deterministic FactLedgers and sandbox incidents."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.analytics.audit import run_period_audit
from backend.app.analytics.fact_ledger import EvidencePacket, build_evidence_packet
from backend.app.analytics.invariants import (
    ChannelMeta,
    InvariantFinding,
    OpsRecord,
    SettlementRecord,
    SkuMeta,
    detect_rf_invariants,
    ops_record_from_mapping,
)
from backend.app.analytics.shapley import RevenuePeriodInput, compute_shapley_revenue
from backend.app.analytics.waterfall import compute_pnl_waterfall
from backend.app.domain.enums import ActorChannel
from backend.app.models import (
    Anomaly,
    AnomalyAuditLog,
    Channel,
    CustomerReview,
    OpsEvent,
    Sku,
    WeeklySettlement,
)
from backend.app.sandbox.cow import fetch_effective_daily_ops


@dataclass(frozen=True, slots=True)
class ScanSummary:
    """Outcome of run_analytics_scan()."""

    sandbox_id: uuid.UUID | None
    findings_count: int
    anomalies_enriched: int
    anomalies_created: int
    anomaly_ids: tuple[uuid.UUID, ...]


async def _load_catalog(
    session: AsyncSession,
) -> tuple[
    dict[str, ChannelMeta],
    dict[int, ChannelMeta],
    dict[str, SkuMeta],
    dict[int, SkuMeta],
]:
    channels = (await session.execute(select(Channel))).scalars().all()
    skus = (await session.execute(select(Sku))).scalars().all()

    ch_by_code = {
        c.code: ChannelMeta(
            channel_id=c.id,
            channel_code=c.code,
            name=c.name,
            settlement_lag_days=c.settlement_lag_days,
        )
        for c in channels
    }
    ch_by_id = {m.channel_id: m for m in ch_by_code.values()}
    sku_by_code = {
        s.sku_code: SkuMeta(
            sku_id=s.id,
            sku_code=s.sku_code,
            title=s.title,
            cogs_rub=s.cogs_rub,
            declared_volume_l=s.declared_volume_l,
            core_sizes=tuple(str(sz) for sz in s.core_sizes),
        )
        for s in skus
    }
    sku_by_id = {m.sku_id: m for m in sku_by_code.values()}
    return ch_by_code, ch_by_id, sku_by_code, sku_by_id


async def _load_ops_and_settlements(
    session: AsyncSession,
    *,
    sandbox_id: uuid.UUID | None,
    ch_by_id: dict[int, ChannelMeta],
    sku_by_id: dict[int, SkuMeta],
    start_date: date | None = None,
    end_date: date | None = None,
    channel_id: int | None = None,
    sku_id: int | None = None,
) -> tuple[list[OpsRecord], list[SettlementRecord]]:
    raw_ops = await fetch_effective_daily_ops(
        session,
        sandbox_id,
        start_date=start_date,
        end_date=end_date,
        channel_id=channel_id,
        sku_id=sku_id,
    )
    ops_records = [
        ops_record_from_mapping(
            r,
            channel_code=ch_by_id[int(r["channel_id"])].channel_code,
            sku_code=sku_by_id[int(r["sku_id"])].sku_code,
        )
        for r in raw_ops
    ]

    ws_filters: list[Any] = []
    if channel_id is not None:
        ws_filters.append(WeeklySettlement.channel_id == channel_id)
    if sku_id is not None:
        ws_filters.append(WeeklySettlement.sku_id == sku_id)
    ws_stmt = select(WeeklySettlement)
    if ws_filters:
        ws_stmt = ws_stmt.where(*ws_filters)
    ws_rows = (await session.execute(ws_stmt)).scalars().all()
    settlements = [
        SettlementRecord(
            order_cohort_week=w.order_cohort_week,
            settlement_date=w.settlement_date,
            channel_code=ch_by_id[w.channel_id].channel_code,
            sku_code=sku_by_id[w.sku_id].sku_code,
            size_code=w.size_code,
            warehouse_code=w.warehouse_code,
            is_cohort_closed=w.is_cohort_closed,
            ordered_units=w.ordered_units,
            settled_buyout_units=w.settled_buyout_units,
            settled_return_units=w.settled_return_units,
            settled_buyout_rate=w.settled_buyout_rate,
            settled_sales_rub=w.settled_sales_rub,
            settled_payout_rub=w.settled_payout_rub,
        )
        for w in ws_rows
    ]
    return ops_records, settlements


def _baseline_window_for(period_start: date, period_end: date) -> tuple[date, date]:
    """Compute an equal-length immediately preceding baseline window."""
    span_days = max(1, (period_end - period_start).days + 1)
    baseline_end = period_start - timedelta(days=1)
    baseline_start = baseline_end - timedelta(days=span_days - 1)
    return baseline_start, baseline_end


async def _fetch_related_events_and_reviews(
    session: AsyncSession,
    *,
    channel_id: int,
    sku_id: int | None,
    size_code: str | None,
    warehouse_code: str | None,
    period_start: date,
    period_end: date,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ev_start = period_start - timedelta(days=3)
    ev_end = period_end + timedelta(days=2)

    ev_filters: list[Any] = [
        OpsEvent.event_date >= ev_start,
        OpsEvent.event_date <= ev_end,
        or_(OpsEvent.channel_id == channel_id, OpsEvent.channel_id.is_(None)),
    ]
    if sku_id is not None:
        ev_filters.append(or_(OpsEvent.sku_id == sku_id, OpsEvent.sku_id.is_(None)))
    events = (
        (await session.execute(select(OpsEvent).where(*ev_filters).order_by(OpsEvent.event_date)))
        .scalars()
        .all()
    )
    event_dicts = [
        {
            "event_date": e.event_date,
            "event_type": e.event_type,
            "actor": e.actor,
            "summary_ru": e.summary_ru,
            "old_value_json": e.old_value_json,
            "new_value_json": e.new_value_json,
        }
        for e in events
        if (warehouse_code is None or e.warehouse_code in (None, warehouse_code))
    ]

    rev_filters: list[Any] = [
        CustomerReview.channel_id == channel_id,
        CustomerReview.review_date >= ev_start,
        CustomerReview.review_date <= ev_end,
    ]
    if sku_id is not None:
        rev_filters.append(CustomerReview.sku_id == sku_id)
    if size_code is not None:
        rev_filters.append(
            or_(CustomerReview.size_code == size_code, CustomerReview.size_code.is_(None))
        )
    if warehouse_code is not None:
        rev_filters.append(
            or_(
                CustomerReview.warehouse_code == warehouse_code,
                CustomerReview.warehouse_code.is_(None),
            )
        )
    revs = (
        (
            await session.execute(
                select(CustomerReview).where(*rev_filters).order_by(CustomerReview.review_date)
            )
        )
        .scalars()
        .all()
    )
    review_dicts = [
        {
            "id": r.id,
            "external_ref": r.external_ref,
            "review_date": r.review_date,
            "rating": r.rating,
            "ticket_kind": r.ticket_kind,
            "size_code": r.size_code,
            "text_ru": r.text_ru,
        }
        for r in revs
    ]
    return event_dicts, review_dicts


async def build_evidence_for_anomaly(
    session: AsyncSession,
    *,
    anomaly: Anomaly,
    sandbox_id: uuid.UUID | None,
    extra_metrics: dict[str, Any] | None = None,
) -> EvidencePacket:
    """Compute a fresh, read-only EvidencePacket over CoW CTE for any Anomaly row."""
    _, ch_by_id, _, sku_by_id = await _load_catalog(session)
    ch_meta = ch_by_id[anomaly.channel_id]
    sku_meta = sku_by_id[anomaly.sku_id] if anomaly.sku_id is not None else None

    base_start, base_end = _baseline_window_for(anomaly.period_start, anomaly.period_end)
    raw_ops = await fetch_effective_daily_ops(
        session,
        sandbox_id,
        start_date=base_start,
        end_date=anomaly.period_end,
        channel_id=anomaly.channel_id,
        sku_id=anomaly.sku_id,
    )
    ops_records = [
        ops_record_from_mapping(
            r,
            channel_code=ch_by_id[int(r["channel_id"])].channel_code,
            sku_code=sku_by_id[int(r["sku_id"])].sku_code,
        )
        for r in raw_ops
        if (anomaly.size_code is None or str(r["size_code"]) == anomaly.size_code)
        and (anomaly.warehouse_code is None or str(r["warehouse_code"]) == anomaly.warehouse_code)
    ]

    baseline_pnl = [r.to_pnl_row() for r in ops_records if base_start <= r.op_date <= base_end]
    current_pnl = [
        r.to_pnl_row()
        for r in ops_records
        if anomaly.period_start <= r.op_date <= anomaly.period_end
    ]

    wf = compute_pnl_waterfall(baseline_pnl, current_pnl, group_by="channel_sku_warehouse")
    sh = compute_shapley_revenue(
        RevenuePeriodInput.from_pnl_rows(baseline_pnl),
        RevenuePeriodInput.from_pnl_rows(current_pnl),
    )
    audit = await run_period_audit(
        session,
        sandbox_id=sandbox_id,
        start_date=anomaly.period_start,
        end_date=anomaly.period_end,
        channel_code=ch_meta.channel_code,
    )
    events, reviews = await _fetch_related_events_and_reviews(
        session,
        channel_id=anomaly.channel_id,
        sku_id=anomaly.sku_id,
        size_code=anomaly.size_code,
        warehouse_code=anomaly.warehouse_code,
        period_start=anomaly.period_start,
        period_end=anomaly.period_end,
    )

    return build_evidence_packet(
        incident_key=anomaly.incident_key,
        sandbox_id=str(sandbox_id) if sandbox_id is not None else None,
        period_start=anomaly.period_start,
        period_end=anomaly.period_end,
        baseline_start=base_start,
        baseline_end=base_end,
        channel_code=ch_meta.channel_code,
        sku_code=sku_meta.sku_code if sku_meta is not None else None,
        size_code=anomaly.size_code,
        warehouse_code=anomaly.warehouse_code,
        invariant_code=anomaly.invariant_code,
        is_abstention=anomaly.is_abstention,
        estimated_impact_rub=anomaly.estimated_impact_rub,
        waterfall=wf,
        shapley=sh,
        audit=audit,
        extra_metrics=extra_metrics,
        reviews=reviews,
        ops_events=events,
    )


def _slice_key_for_finding(f: InvariantFinding) -> tuple[str, str, str, str | None, str]:
    return (
        f.channel_code,
        f.sku_code,
        f.size_code or "all",
        f.warehouse_code,
        f.anomaly_kind.value,
    )


async def run_analytics_scan(
    session: AsyncSession,
    *,
    sandbox_id: uuid.UUID | None,
    persist: bool = True,
) -> ScanSummary:
    """Scan effective CoW data, detect RF invariants + Abstention, and build FactLedgers."""
    ch_by_code, ch_by_id, sku_by_code, sku_by_id = await _load_catalog(session)
    ops_records, settlements = await _load_ops_and_settlements(
        session,
        sandbox_id=sandbox_id,
        ch_by_id=ch_by_id,
        sku_by_id=sku_by_id,
    )
    findings = detect_rf_invariants(
        ops_records,
        settlements,
        ch_by_code,
        sku_by_code,
        consolidate=True,
    )

    if not persist:
        return ScanSummary(
            sandbox_id=sandbox_id,
            findings_count=len(findings),
            anomalies_enriched=0,
            anomalies_created=0,
            anomaly_ids=(),
        )

    now = datetime.now(UTC)
    enriched = 0
    created = 0
    touched_ids: list[uuid.UUID] = []

    if sandbox_id is None:
        # Enrich canonical base anomalies (preserve UUIDs, statuses, versions, audit log)
        base_anomalies = (
            (await session.execute(select(Anomaly).where(Anomaly.sandbox_id.is_(None))))
            .scalars()
            .all()
        )
        base_by_sig: dict[tuple[str, str, str, str | None, str], Anomaly] = {}
        for a in base_anomalies:
            ch_code = ch_by_id[a.channel_id].channel_code
            sku_code = sku_by_id[a.sku_id].sku_code if a.sku_id is not None else ""
            base_by_sig[
                (ch_code, sku_code, a.size_code or "all", a.warehouse_code, a.anomaly_kind)
            ] = a

        for finding in findings:
            sig = _slice_key_for_finding(finding)
            existing = base_by_sig.get(sig)
            if existing is not None:
                existing.period_start = finding.period_start
                existing.period_end = finding.period_end
                existing.estimated_impact_rub = finding.estimated_impact_rub
                packet = await build_evidence_for_anomaly(
                    session,
                    anomaly=existing,
                    sandbox_id=None,
                    extra_metrics=finding.metrics,
                )
                existing.fact_ledger_json = packet.to_dict()
                existing.evidence_hash = packet.evidence_hash
                existing.updated_at = now
                enriched += 1
                touched_ids.append(existing.id)
            elif not finding.is_abstention:
                # Register any newly detected base anomaly without flooding routine open cohorts
                inc_key = (
                    f"scan:base:{finding.anomaly_kind.value}:{finding.channel_code}:"
                    f"{finding.sku_code}:{finding.size_code or 'all'}:"
                    f"{finding.warehouse_code or 'all'}:"
                    f"{finding.period_start.isoformat()}"
                )
                ch_id = ch_by_code[finding.channel_code].channel_id
                sku_id = sku_by_code[finding.sku_code].sku_id
                new_anom = Anomaly(
                    id=uuid.uuid4(),
                    sandbox_id=None,
                    incident_key=inc_key,
                    title_ru=finding.title_ru,
                    anomaly_kind=finding.anomaly_kind.value,
                    invariant_code=finding.invariant_code,
                    severity=finding.severity.value,
                    status=finding.status.value,
                    proposed_action=finding.proposed_action.value,
                    channel_id=ch_id,
                    sku_id=sku_id,
                    size_code=finding.size_code,
                    warehouse_code=finding.warehouse_code,
                    period_start=finding.period_start,
                    period_end=finding.period_end,
                    estimated_impact_rub=finding.estimated_impact_rub,
                    is_abstention=finding.is_abstention,
                    version=1,
                )
                session.add(new_anom)
                await session.flush()
                packet = await build_evidence_for_anomaly(
                    session,
                    anomaly=new_anom,
                    sandbox_id=None,
                    extra_metrics=finding.metrics,
                )
                new_anom.fact_ledger_json = packet.to_dict()
                new_anom.evidence_hash = packet.evidence_hash
                session.add(
                    AnomalyAuditLog(
                        anomaly_id=new_anom.id,
                        from_status=None,
                        to_status=new_anom.status,
                        action_enum=new_anom.proposed_action,
                        actor="analytics_scanner",
                        actor_channel=ActorChannel.SYSTEM.value,
                        reason="Deterministic analytics scan finding.",
                        metadata_json={"invariant_code": finding.invariant_code},
                    )
                )
                created += 1
                touched_ids.append(new_anom.id)

        await session.flush()
        return ScanSummary(
            sandbox_id=None,
            findings_count=len(findings),
            anomalies_enriched=enriched,
            anomalies_created=created,
            anomaly_ids=tuple(touched_ids),
        )

    # Sandbox scan: persist ONLY findings touched by sandbox overrides (delta vs base!)
    overridden_slices = {
        (r.channel_code, r.sku_code, r.warehouse_code) for r in ops_records if r.is_overridden
    }
    sandbox_findings = [
        f
        for f in findings
        if (f.channel_code, f.sku_code, f.warehouse_code or "") in overridden_slices
    ]

    for finding in sandbox_findings:
        ch_id = ch_by_code[finding.channel_code].channel_id
        sku_id = sku_by_code[finding.sku_code].sku_id
        inc_key = (
            f"sbx:{sandbox_id.hex[:8]}:{finding.anomaly_kind.value}:"
            f"{finding.channel_code}:{finding.sku_code}:{finding.size_code or 'all'}:"
            f"{finding.warehouse_code or 'all'}"
        )
        stmt = pg_insert(Anomaly).values(
            id=uuid.uuid4(),
            sandbox_id=sandbox_id,
            incident_key=inc_key,
            title_ru=finding.title_ru,
            anomaly_kind=finding.anomaly_kind.value,
            invariant_code=finding.invariant_code,
            severity=finding.severity.value,
            status=finding.status.value,
            proposed_action=finding.proposed_action.value,
            channel_id=ch_id,
            sku_id=sku_id,
            size_code=finding.size_code,
            warehouse_code=finding.warehouse_code,
            period_start=finding.period_start,
            period_end=finding.period_end,
            estimated_impact_rub=finding.estimated_impact_rub,
            is_abstention=finding.is_abstention,
            version=1,
            updated_at=now,
        )
        res = await session.execute(
            stmt.on_conflict_do_update(
                constraint="uq_anomalies_sandbox_incident_key",
                set_={
                    "title_ru": stmt.excluded.title_ru,
                    "severity": stmt.excluded.severity,
                    "period_start": stmt.excluded.period_start,
                    "period_end": stmt.excluded.period_end,
                    "estimated_impact_rub": stmt.excluded.estimated_impact_rub,
                    "updated_at": now,
                },
            ).returning(Anomaly.id)
        )
        anom_id = res.scalar_one()
        anom = await session.scalar(select(Anomaly).where(Anomaly.id == anom_id))
        assert anom is not None
        packet = await build_evidence_for_anomaly(
            session,
            anomaly=anom,
            sandbox_id=sandbox_id,
            extra_metrics=finding.metrics,
        )
        anom.fact_ledger_json = packet.to_dict()
        anom.evidence_hash = packet.evidence_hash

        existing_audit = await session.scalar(
            select(AnomalyAuditLog.id).where(and_(AnomalyAuditLog.anomaly_id == anom.id)).limit(1)
        )
        if existing_audit is None:
            session.add(
                AnomalyAuditLog(
                    anomaly_id=anom.id,
                    from_status=None,
                    to_status=anom.status,
                    action_enum=anom.proposed_action,
                    actor="sandbox_scanner",
                    actor_channel=ActorChannel.SYSTEM.value,
                    reason="Detected in Copy-on-Write sandbox analytics scan.",
                    metadata_json={"sandbox_id": str(sandbox_id)},
                )
            )
            created += 1
        else:
            enriched += 1
        touched_ids.append(anom.id)

    await session.flush()
    return ScanSummary(
        sandbox_id=sandbox_id,
        findings_count=len(sandbox_findings),
        anomalies_enriched=enriched,
        anomalies_created=created,
        anomaly_ids=tuple(touched_ids),
    )
