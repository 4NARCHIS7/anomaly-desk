"""Strict Pydantic v2 OpenAPI schemas (zero float/number money fields for openapi-typescript)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.analytics.audit import AccountingBadge, AuditStatus
from backend.app.analytics.shapley import ShapleyDriver
from backend.app.analytics.waterfall import WaterfallGroupBy
from backend.app.domain.enums import ChannelCode

# All monetary and rate fields serialize strictly as exact decimal strings (0 FLOAT)
DecimalString = str

SimulatePreset = Literal[
    "phantom_dims_spike",
    "zombie_ads_oos",
    "b2b_price_below_cogs",
    "ozon_loc_collapse",
]

SampleCsvPreset = Literal[
    "normal_wb",
    "promo_11_11_soft",
    "broken_below_cogs_hard",
    "cp1251_semicolon",
]


class StrictSchema(BaseModel):
    """Base schema with strict OpenAPI metadata hygiene."""

    model_config = ConfigDict(from_attributes=True)


# --- Overview (30-second facade) ---


class OverviewCostBreakdown(StrictSchema):
    """Inner breakdown of channel_and_tax_costs_rub (strictly excluding COGS)."""

    logistics_rub: DecimalString
    storage_rub: DecimalString
    commission_rub: DecimalString
    fines_rub: DecimalString
    ad_spend_rub: DecimalString
    tax_est_rub: DecimalString


class OverviewPnlRow(StrictSchema):
    """One of the 4 classic P&L facade rows."""

    key: Literal["net_sales", "cogs", "channel_and_tax_costs", "net_profit"]
    label_ru: str
    current_rub: DecimalString
    previous_rub: DecimalString
    delta_rub: DecimalString
    delta_pct: DecimalString | None = None
    margin_pct: DecimalString | None = None
    previous_margin_pct: DecimalString | None = None
    cost_breakdown: OverviewCostBreakdown | None = None


class OverviewPnlSummary(StrictSchema):
    """Headline 4-line P&L summary preserving strict COGS vs channel-costs separation."""

    net_sales_rub: DecimalString
    cogs_rub: DecimalString
    channel_and_tax_costs_rub: DecimalString
    net_profit_rub: DecimalString
    net_margin_pct: DecimalString | None
    cost_breakdown: OverviewCostBreakdown
    rows: list[OverviewPnlRow]


class OverviewAnomalyMarker(StrictSchema):
    """Anomaly point overlaid on a timeseries day."""

    anomaly_id: uuid.UUID
    incident_key: str
    title_ru: str
    severity: str
    invariant_code: str | None
    is_abstention: bool


class OverviewTimeseriesPoint(StrictSchema):
    """Single day in the executive overview chart."""

    op_date: date
    net_sales_rub: DecimalString
    cogs_rub: DecimalString
    channel_and_tax_costs_rub: DecimalString
    net_profit_rub: DecimalString
    orders_count: int
    is_promo: bool
    promo_code: str | None
    anomaly_markers: list[OverviewAnomalyMarker]


class OverviewBleederItem(StrictSchema):
    """Top financial loss incident ranked in RUB."""

    anomaly_id: uuid.UUID
    incident_key: str
    title_ru: str
    channel_code: str
    sku_code: str | None
    warehouse_code: str | None
    severity: str
    status: str
    invariant_code: str | None
    proposed_action: str | None
    estimated_impact_rub: DecimalString | None
    is_abstention: bool
    period_start: date
    period_end: date


class OverviewResponse(StrictSchema):
    """Response payload for GET /api/v1/overview."""

    period_start: date
    period_end: date
    previous_start: date
    previous_end: date
    channel_code: str | None
    accounting_badge: AccountingBadge
    open_cohort_share_pct: DecimalString
    audit_status: AuditStatus
    is_sandbox: bool
    sandbox_override_count: int
    active_anomalies_count: int
    pnl_summary: OverviewPnlSummary
    timeseries: list[OverviewTimeseriesPoint]
    top_bleeders: list[OverviewBleederItem]


# --- Waterfall, Shapley & FactLedger ---


class WaterfallComponentSchema(StrictSchema):
    name: str
    label_ru: str
    baseline_rub: DecimalString
    current_rub: DecimalString
    delta_rub: DecimalString


class WaterfallSliceSchema(StrictSchema):
    slice_key: str
    channel_code: str | None
    sku_code: str | None
    warehouse_code: str | None
    baseline_profit_rub: DecimalString
    current_profit_rub: DecimalString
    delta_profit_rub: DecimalString
    baseline_margin_pct: DecimalString | None
    current_margin_pct: DecimalString | None


class WaterfallPayloadSchema(StrictSchema):
    group_by: WaterfallGroupBy
    baseline_net_sales_rub: DecimalString
    current_net_sales_rub: DecimalString
    baseline_net_profit_rub: DecimalString
    current_net_profit_rub: DecimalString
    delta_net_profit_rub: DecimalString
    baseline_margin_pct: DecimalString | None
    current_margin_pct: DecimalString | None
    reconciliation_residual_rub: DecimalString
    slices_residual_rub: DecimalString
    components: list[WaterfallComponentSchema]
    slices: list[WaterfallSliceSchema]


class ShapleyPayloadSchema(StrictSchema):
    baseline_orders: int
    current_orders: int
    baseline_aov_rub: DecimalString
    current_aov_rub: DecimalString
    baseline_buyout_rate: DecimalString
    current_buyout_rate: DecimalString
    baseline_model_revenue_rub: DecimalString
    current_model_revenue_rub: DecimalString
    delta_model_rub: DecimalString
    phi_orders_rub: DecimalString
    phi_aov_rub: DecimalString
    phi_buyout_rub: DecimalString
    reconciliation_residual_rub: DecimalString
    baseline_actual_net_sales_rub: DecimalString
    current_actual_net_sales_rub: DecimalString
    actual_net_sales_delta_rub: DecimalString
    mix_price_residual_rub: DecimalString
    dominant_driver: ShapleyDriver


class FactEntrySchema(StrictSchema):
    id: str
    metric: str
    raw_value: DecimalString
    unit: str
    formatted_ru: str
    formula: str
    sql_filter: str
    row_count: int


class QuoteCandidateSchema(StrictSchema):
    id: str
    review_id: int
    external_ref: str
    review_date: date
    rating: int
    ticket_kind: str
    size_code: str | None
    exact_text_ru: str


class OpsEventEvidenceSchema(StrictSchema):
    id: str
    event_date: date
    event_type: str
    actor: str
    summary_ru: str
    old_value_json: dict[str, Any] | None
    new_value_json: dict[str, Any] | None


class AuditSummarySchema(StrictSchema):
    start_date: date
    end_date: date
    completeness_pct: DecimalString
    missing_days: int
    oos_share_pct: DecimalString
    open_cohorts: int
    total_cohorts: int
    open_cohort_share_pct: DecimalString
    accounting_badge: AccountingBadge
    audit_status: AuditStatus


class FactLedgerSchema(StrictSchema):
    evidence_hash: str
    baseline_start: date
    baseline_end: date
    facts: list[FactEntrySchema]
    audit_summary: AuditSummarySchema


class AuditLogItemSchema(StrictSchema):
    id: int
    from_status: str | None
    to_status: str
    action_enum: str | None
    actor: str
    actor_channel: str
    reason: str | None
    metadata_json: dict[str, Any]
    created_at: datetime


# --- Anomalies ---


class AnomalyListItem(StrictSchema):
    id: uuid.UUID
    sandbox_id: uuid.UUID | None
    incident_key: str
    title_ru: str
    anomaly_kind: str
    invariant_code: str | None
    severity: str
    status: str
    proposed_action: str | None
    channel_code: str
    sku_code: str | None
    sku_title: str | None
    size_code: str | None
    warehouse_code: str | None
    period_start: date
    period_end: date
    estimated_impact_rub: DecimalString | None
    is_abstention: bool
    evidence_hash: str | None
    version: int
    has_fact_ledger: bool
    created_at: datetime
    updated_at: datetime


class AnomalyListResponse(StrictSchema):
    items: list[AnomalyListItem]
    total: int
    counts_by_status: dict[str, int]
    counts_by_severity: dict[str, int]
    accounting_badge: AccountingBadge
    is_sandbox: bool


class AnomalyDetailResponse(AnomalyListItem):
    fact_ledger: FactLedgerSchema
    waterfall: WaterfallPayloadSchema
    shapley: ShapleyPayloadSchema
    ops_events: list[OpsEventEvidenceSchema]
    reviews: list[QuoteCandidateSchema]
    audit_trail: list[AuditLogItemSchema]


# --- Interactive Analytics ---


class DecomposeRequest(StrictSchema):
    baseline_start: date
    baseline_end: date
    current_start: date
    current_end: date
    channel_code: ChannelCode | None = None
    sku_code: str | None = Field(default=None, max_length=48)
    warehouse_code: str | None = Field(default=None, max_length=64)
    group_by: WaterfallGroupBy = "channel_sku_warehouse"

    @model_validator(mode="after")
    def _validate_date_ranges(self) -> DecomposeRequest:
        if self.baseline_end < self.baseline_start:
            raise ValueError("baseline_end must be >= baseline_start.")
        if self.current_end < self.current_start:
            raise ValueError("current_end must be >= current_start.")
        return self


class DecomposeResponse(StrictSchema):
    baseline_start: date
    baseline_end: date
    current_start: date
    current_end: date
    is_sandbox: bool
    waterfall: WaterfallPayloadSchema
    shapley: ShapleyPayloadSchema


class PeriodAuditResponse(StrictSchema):
    start_date: date
    end_date: date
    channel_code: str | None
    sandbox_id: str | None
    expected_days: int
    present_days: int
    completeness_pct: DecimalString
    missing_dates: list[date]
    total_rows: int
    overridden_rows_count: int
    duplicate_grains: int
    negative_or_invalid_rows: int
    oos_rows: int
    oos_share_pct: DecimalString
    total_cohorts: int
    open_cohorts: int
    open_cohort_share_pct: DecimalString
    promo_days_in_window: list[date]
    promo_codes: list[str]
    accounting_badge: AccountingBadge
    audit_status: AuditStatus
    issues_ru: list[str]


# --- Sandboxes & CSV Ingest ---


class CreateSandboxResponse(StrictSchema):
    sandbox_id: uuid.UUID
    sandbox_token: str
    expires_at: datetime
    ttl_minutes: int
    max_csv_bytes: int
    max_csv_rows: int


class SimulateSandboxRequest(StrictSchema):
    preset: SimulatePreset


class SimulateSandboxResponse(StrictSchema):
    sandbox_id: uuid.UUID
    preset: SimulatePreset
    description_ru: str
    override_row_count: int
    detected_anomalies: list[AnomalyListItem]


class IngestViolationSchema(StrictSchema):
    tier: str
    rule_code: str
    row_number: int | None = None
    field: str | None = None
    detail: str
    promo_context: str | None = None


class IngestBatchResponse(StrictSchema):
    batch_id: uuid.UUID
    sandbox_id: uuid.UUID | None
    channel_code: str
    filename: str
    detected_encoding: str
    file_sha256: str
    status: str
    is_duplicate: bool
    row_count: int
    accepted_rows: int
    rejected_rows: int
    promo_context: str | None
    breaker_reasons: list[IngestViolationSchema]
    confirmed_by: str | None
    confirmed_at: datetime | None
    created_at: datetime
    detected_anomalies: list[AnomalyListItem]


class BatchDecisionRequest(StrictSchema):
    actor: str = Field(default="sandbox_user", min_length=1, max_length=64)
