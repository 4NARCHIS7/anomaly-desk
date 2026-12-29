"""Response presenters mapping ORM models and analytics dataclasses to OpenAPI schemas."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.ai.service import is_valid_ai_cache
from backend.app.analytics.audit import PeriodAuditResult
from backend.app.analytics.decimal_utils import ZERO, q2, q4
from backend.app.analytics.fact_ledger import (
    EvidencePacket,
    serialize_shapley,
    serialize_waterfall,
)
from backend.app.analytics.shapley import ShapleyResult
from backend.app.analytics.waterfall import PnlTotals, WaterfallResult
from backend.app.api.schemas import (
    AnomalyDetailResponse,
    AnomalyListItem,
    AuditLogItemSchema,
    AuditSummarySchema,
    ExplainAnomalyResponse,
    FactEntrySchema,
    FactLedgerSchema,
    IngestBatchResponse,
    IngestViolationSchema,
    OpsEventEvidenceSchema,
    OverviewCostBreakdown,
    OverviewPnlRow,
    OverviewPnlSummary,
    PeriodAuditResponse,
    QuoteCandidateSchema,
    ShapleyPayloadSchema,
    WaterfallPayloadSchema,
)
from backend.app.models import Anomaly, AnomalyAuditLog, Channel, IngestBatch, Sku


async def load_channel_sku_maps(
    session: AsyncSession,
) -> tuple[dict[int, Channel], dict[int, Sku]]:
    """Load channel and SKU lookup dictionaries keyed by integer primary key."""
    channels = (await session.execute(select(Channel))).scalars().all()
    skus = (await session.execute(select(Sku))).scalars().all()
    return ({c.id: c for c in channels}, {s.id: s for s in skus})


def present_anomaly_item(
    anomaly: Anomaly,
    *,
    channels_by_id: Mapping[int, Channel],
    skus_by_id: Mapping[int, Sku],
) -> AnomalyListItem:
    """Serialize an Anomaly ORM row to AnomalyListItem."""
    channel = channels_by_id[anomaly.channel_id]
    sku = skus_by_id[anomaly.sku_id] if anomaly.sku_id is not None else None
    return AnomalyListItem(
        id=anomaly.id,
        sandbox_id=anomaly.sandbox_id,
        incident_key=anomaly.incident_key,
        title_ru=anomaly.title_ru,
        anomaly_kind=anomaly.anomaly_kind,
        invariant_code=anomaly.invariant_code,
        severity=anomaly.severity,
        status=anomaly.status,
        proposed_action=anomaly.proposed_action,
        channel_code=channel.code,
        sku_code=sku.sku_code if sku is not None else None,
        sku_title=sku.title if sku is not None else None,
        size_code=anomaly.size_code,
        warehouse_code=anomaly.warehouse_code,
        period_start=anomaly.period_start,
        period_end=anomaly.period_end,
        estimated_impact_rub=(
            str(q2(anomaly.estimated_impact_rub))
            if anomaly.estimated_impact_rub is not None
            else None
        ),
        is_abstention=anomaly.is_abstention,
        evidence_hash=anomaly.evidence_hash,
        version=anomaly.version,
        has_fact_ledger=anomaly.fact_ledger_json is not None,
        created_at=anomaly.created_at,
        updated_at=anomaly.updated_at,
    )


def present_anomaly_detail(
    anomaly: Anomaly,
    *,
    evidence_dict: Mapping[str, Any],
    audit_logs: Sequence[AnomalyAuditLog],
    channels_by_id: Mapping[int, Channel],
    skus_by_id: Mapping[int, Sku],
) -> AnomalyDetailResponse:
    """Serialize Anomaly + EvidencePacket JSON + AuditTrail to AnomalyDetailResponse."""
    base = present_anomaly_item(anomaly, channels_by_id=channels_by_id, skus_by_id=skus_by_id)
    facts = [FactEntrySchema.model_validate(f) for f in evidence_dict["facts"]]
    quotes = [QuoteCandidateSchema.model_validate(q) for q in evidence_dict["quotes"]]
    ops_events = [OpsEventEvidenceSchema.model_validate(e) for e in evidence_dict["ops_events"]]
    waterfall = WaterfallPayloadSchema.model_validate(evidence_dict["waterfall"])
    shapley = ShapleyPayloadSchema.model_validate(evidence_dict["shapley"])
    audit_summary = AuditSummarySchema.model_validate(evidence_dict["audit_summary"])
    evidence_hash = str(evidence_dict["evidence_hash"])

    fact_ledger = FactLedgerSchema(
        evidence_hash=evidence_hash,
        baseline_start=date.fromisoformat(str(evidence_dict["baseline_start"])),
        baseline_end=date.fromisoformat(str(evidence_dict["baseline_end"])),
        facts=facts,
        audit_summary=audit_summary,
    )
    trail = [
        AuditLogItemSchema(
            id=log.id,
            from_status=log.from_status,
            to_status=log.to_status,
            action_enum=log.action_enum,
            actor=log.actor,
            actor_channel=log.actor_channel,
            reason=log.reason,
            idempotency_key=log.idempotency_key,
            metadata_json=log.metadata_json,
            created_at=log.created_at,
        )
        for log in audit_logs
    ]

    cached_expl: ExplainAnomalyResponse | None = None
    if is_valid_ai_cache(anomaly.ai_cache_payload, evidence_hash=evidence_hash):
        cached_expl = ExplainAnomalyResponse.model_validate(anomaly.ai_cache_payload)

    return AnomalyDetailResponse(
        **base.model_dump(exclude={"evidence_hash", "has_fact_ledger"}),
        evidence_hash=evidence_hash,
        has_fact_ledger=True,
        fact_ledger=fact_ledger,
        waterfall=waterfall,
        shapley=shapley,
        ops_events=ops_events,
        reviews=quotes,
        audit_trail=trail,
        cached_explanation=cached_expl,
    )


def present_evidence_dict(packet: EvidencePacket) -> dict[str, Any]:
    """Convert an in-memory EvidencePacket into its canonical dictionary form."""
    return packet.to_dict()


def present_waterfall(wf: WaterfallResult) -> WaterfallPayloadSchema:
    return WaterfallPayloadSchema.model_validate(serialize_waterfall(wf))


def present_shapley(sh: ShapleyResult) -> ShapleyPayloadSchema:
    return ShapleyPayloadSchema.model_validate(serialize_shapley(sh))


def present_period_audit(audit: PeriodAuditResult) -> PeriodAuditResponse:
    return PeriodAuditResponse(
        start_date=audit.start_date,
        end_date=audit.end_date,
        channel_code=audit.channel_code,
        sandbox_id=audit.sandbox_id,
        expected_days=audit.expected_days,
        present_days=audit.present_days,
        completeness_pct=str(audit.completeness_pct),
        missing_dates=list(audit.missing_dates),
        total_rows=audit.total_rows,
        overridden_rows_count=audit.overridden_rows_count,
        duplicate_grains=audit.duplicate_grains,
        negative_or_invalid_rows=audit.negative_or_invalid_rows,
        oos_rows=audit.oos_rows,
        oos_share_pct=str(audit.oos_share_pct),
        total_cohorts=audit.total_cohorts,
        open_cohorts=audit.open_cohorts,
        open_cohort_share_pct=str(audit.open_cohort_share_pct),
        promo_days_in_window=list(audit.promo_days_in_window),
        promo_codes=list(audit.promo_codes),
        accounting_badge=audit.accounting_badge,
        audit_status=audit.audit_status,
        issues_ru=list(audit.issues_ru),
    )


def _delta_pct(current: Decimal, previous: Decimal) -> str | None:
    if previous == ZERO:
        return None
    return str(q4((current - previous) / abs(previous)))


def present_overview_pnl_summary(
    current: PnlTotals,
    previous: PnlTotals,
) -> OverviewPnlSummary:
    """Build the 4 classic P&L facade rows keeping COGS strictly separate from channel costs."""
    breakdown = OverviewCostBreakdown(
        logistics_rub=str(current.logistics_rub),
        storage_rub=str(current.storage_rub),
        commission_rub=str(current.commission_rub),
        fines_rub=str(current.fines_rub),
        ad_spend_rub=str(current.ad_spend_rub),
        tax_est_rub=str(current.tax_est_rub),
    )
    rows = [
        OverviewPnlRow(
            key="net_sales",
            label_ru="Выручка (чистые продажи)",
            current_rub=str(current.net_sales_rub),
            previous_rub=str(previous.net_sales_rub),
            delta_rub=str(q2(current.net_sales_rub - previous.net_sales_rub)),
            delta_pct=_delta_pct(current.net_sales_rub, previous.net_sales_rub),
        ),
        OverviewPnlRow(
            key="cogs",
            label_ru="Себестоимость (COGS)",
            current_rub=str(current.cogs_rub),
            previous_rub=str(previous.cogs_rub),
            delta_rub=str(q2(current.cogs_rub - previous.cogs_rub)),
            delta_pct=_delta_pct(current.cogs_rub, previous.cogs_rub),
        ),
        OverviewPnlRow(
            key="channel_and_tax_costs",
            label_ru="Расходы канала, реклама и налоги",
            current_rub=str(current.channel_and_tax_costs_rub),
            previous_rub=str(previous.channel_and_tax_costs_rub),
            delta_rub=str(
                q2(current.channel_and_tax_costs_rub - previous.channel_and_tax_costs_rub)
            ),
            delta_pct=_delta_pct(
                current.channel_and_tax_costs_rub, previous.channel_and_tax_costs_rub
            ),
            cost_breakdown=breakdown,
        ),
        OverviewPnlRow(
            key="net_profit",
            label_ru="Чистая прибыль",
            current_rub=str(current.net_profit_rub),
            previous_rub=str(previous.net_profit_rub),
            delta_rub=str(q2(current.net_profit_rub - previous.net_profit_rub)),
            delta_pct=_delta_pct(current.net_profit_rub, previous.net_profit_rub),
            margin_pct=(
                str(current.net_margin_pct) if current.net_margin_pct is not None else None
            ),
            previous_margin_pct=(
                str(previous.net_margin_pct) if previous.net_margin_pct is not None else None
            ),
        ),
    ]
    return OverviewPnlSummary(
        net_sales_rub=str(current.net_sales_rub),
        cogs_rub=str(current.cogs_rub),
        channel_and_tax_costs_rub=str(current.channel_and_tax_costs_rub),
        net_profit_rub=str(current.net_profit_rub),
        net_margin_pct=(
            str(current.net_margin_pct) if current.net_margin_pct is not None else None
        ),
        cost_breakdown=breakdown,
        rows=rows,
    )


def present_ingest_batch(
    batch: IngestBatch,
    *,
    is_duplicate: bool,
    detected_anomalies: list[AnomalyListItem],
) -> IngestBatchResponse:
    """Serialize IngestBatch + Circuit Breaker violations into IngestBatchResponse."""
    violations = [IngestViolationSchema.model_validate(v) for v in (batch.breaker_reasons or [])]
    return IngestBatchResponse(
        batch_id=batch.id,
        sandbox_id=batch.sandbox_id,
        channel_code=batch.channel_code,
        filename=batch.filename,
        detected_encoding=batch.detected_encoding,
        file_sha256=batch.file_sha256,
        status=batch.status,
        is_duplicate=is_duplicate,
        row_count=batch.row_count,
        accepted_rows=batch.accepted_rows,
        rejected_rows=batch.rejected_rows,
        promo_context=batch.promo_context,
        breaker_reasons=violations,
        confirmed_by=batch.confirmed_by,
        confirmed_at=batch.confirmed_at,
        created_at=batch.created_at,
        detected_anomalies=detected_anomalies,
    )
