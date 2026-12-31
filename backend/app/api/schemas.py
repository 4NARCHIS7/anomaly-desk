"""Strict Pydantic v2 OpenAPI schemas (zero float/number money fields for openapi-typescript)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.ai.types import ExplainRoute, VerifierGateName
from backend.app.analytics.audit import AccountingBadge, AuditStatus
from backend.app.analytics.shapley import ShapleyDriver
from backend.app.analytics.waterfall import WaterfallGroupBy
from backend.app.domain.enums import (
    ActorChannel,
    ChannelCode,
    ProposedAction,
    WebhookInspectorMode,
)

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
    idempotency_key: str | None = None
    metadata_json: dict[str, Any]
    created_at: datetime


# --- Stage 4: HITL Actions ---


HitlTargetStatus = Literal["notified", "approved", "dismissed", "resolved"]


class HitlActionRequest(StrictSchema):
    """Canonical HITL state-machine mutation payload with optimistic lock & idempotency."""

    target_status: HitlTargetStatus
    expected_version: int = Field(ge=1)
    idempotency_key: str | None = Field(default=None, min_length=4, max_length=160)
    actor: str = Field(default="sandbox_user", min_length=1, max_length=64)
    actor_channel: ActorChannel = ActorChannel.WEB_UI
    reason: str | None = Field(default=None, max_length=500)
    proposed_action: ProposedAction | None = None


class HitlActionResponse(StrictSchema):
    """Response from POST /api/v1/anomalies/{anomaly_id}/actions."""

    anomaly: AnomalyListItem
    audit_entry: AuditLogItemSchema
    outbox_job_ids: list[uuid.UUID]
    idempotent_replay: bool
    cloned_from_base_id: uuid.UUID | None = None


# --- Stage 4: Runtime Status, Webhooks, Telegram ---


class CircuitBreakerStatusSchema(StrictSchema):
    target_key: str
    sandbox_id: uuid.UUID | None = None
    state: str
    consecutive_failures: int
    opened_until: datetime | None = None
    half_open_probe_in_flight: bool
    last_error: str | None = None
    updated_at: datetime


class WebhookDeliveryItemSchema(StrictSchema):
    id: uuid.UUID
    sandbox_id: uuid.UUID | None = None
    outbox_job_id: uuid.UUID | None = None
    anomaly_id: uuid.UUID | None = None
    target_mode: str
    destination: str
    event_type: str
    signature_hmac_sha256: str
    http_status: int | None = None
    response_excerpt: str | None = None
    attempt_number: int
    status: str
    created_at: datetime


class OutboxJobSummarySchema(StrictSchema):
    id: uuid.UUID
    job_type: str
    idempotency_key: str
    status: str
    attempts: int
    max_attempts: int
    next_run_at: datetime
    last_error: str | None = None
    created_at: datetime
    updated_at: datetime


class RuntimeStatusResponse(StrictSchema):
    alembic_revision: str | None
    worker_id: str | None = None
    worker_last_heartbeat_at: datetime | None = None
    outbox_counts: dict[str, int]
    active_sandboxes_count: int
    circuit_breakers: list[CircuitBreakerStatusSchema]
    recent_webhook_deliveries: list[WebhookDeliveryItemSchema]
    total_webhook_deliveries: int
    is_sandbox_scoped: bool


class WebhookInspectorModeRequest(StrictSchema):
    mode: WebhookInspectorMode


class WebhookInspectorResponse(StrictSchema):
    sandbox_id: uuid.UUID
    mode: WebhookInspectorMode
    circuit_breaker: CircuitBreakerStatusSchema | None = None
    deliveries: list[WebhookDeliveryItemSchema]
    dlq_jobs: list[OutboxJobSummarySchema]


class WebhookTestPingRequest(StrictSchema):
    event_type: str = Field(default="webhook.test_ping", min_length=3, max_length=64)
    destination: str | None = Field(default=None, max_length=255)


class WebhookTestPingResponse(StrictSchema):
    outbox_job_id: uuid.UUID
    idempotency_key: str
    target_mode: str
    destination: str
    inspector_mode: WebhookInspectorMode


class DlqReplayResponse(StrictSchema):
    outbox_job_id: uuid.UUID
    status: str
    attempts: int
    next_run_at: datetime


class TelegramInlineButtonSchema(StrictSchema):
    label_ru: str
    callback_data: str
    target_status: HitlTargetStatus
    proposed_action: ProposedAction | None = None
    disabled: bool = False


class TelegramPreviewResponse(StrictSchema):
    mode: Literal["preview_only", "live_bot"]
    anomaly_id: uuid.UUID
    incident_key: str
    status: str
    version: int
    is_abstention: bool
    card_text_ru: str
    blast_radius_notice_ru: str
    buttons: list[TelegramInlineButtonSchema]
    is_linked: bool
    deep_link_url: str | None = None


class TelegramStatusResponse(StrictSchema):
    mode: Literal["preview_only", "live_bot"]
    bot_username: str | None = None
    is_linked: bool
    telegram_username: str | None = None
    linked_at: datetime | None = None
    deep_link_url: str | None = None


class TelegramLinkResponse(StrictSchema):
    mode: Literal["preview_only", "live_bot"]
    deep_link_url: str | None
    expires_at: datetime
    instructions_ru: str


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
    cached_explanation: ExplainAnomalyResponse | None = None


# --- Stage 3: Grounded AI, Fail-Closed Verifier & Eval ---


class RenderedTextSegmentSchema(StrictSchema):
    type: Literal["text"]
    text: str


class RenderedFactChipSchema(StrictSchema):
    type: Literal["fact_chip"]
    fact_id: str
    metric: str
    formatted_ru: str
    raw_value: DecimalString
    unit: str
    formula: str
    sql_filter: str
    row_count: int


class RenderedQuoteChipSchema(StrictSchema):
    type: Literal["quote_chip"]
    quote_id: str
    review_id: int
    external_ref: str
    review_date: str
    rating: int
    size_code: str | None = None
    exact_text_ru: str


RenderedSegmentSchema = Annotated[
    RenderedTextSegmentSchema | RenderedFactChipSchema | RenderedQuoteChipSchema,
    Field(discriminator="type"),
]


class VerifierViolationSchema(StrictSchema):
    gate: VerifierGateName
    code: str
    detail: str


class VerifierGatesSchema(StrictSchema):
    no_raw_numbers: bool
    exact_quotes: bool
    action_enum_and_draft: bool
    lineage_render: bool


class VerifierSummarySchema(StrictSchema):
    passed: bool
    attempt_count: int
    gates: VerifierGatesSchema
    violations: list[VerifierViolationSchema]


class LlmUsageSchema(StrictSchema):
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: DecimalString
    latency_ms: int
    daily_spent_usd: DecimalString


class CitedQuoteSchema(StrictSchema):
    quote_id: str = Field(min_length=2, max_length=16)
    exact_quote: str = Field(min_length=1, max_length=2000)


class RootCauseRenderedSchema(StrictSchema):
    title_ru: str
    claim_template: str
    fact_ids: list[str]
    quote_ids: list[str]
    event_ids: list[str]
    rendered_segments: list[RenderedSegmentSchema]


class ExplainAnomalyRequest(StrictSchema):
    use_llm: bool = True
    force_refresh: bool = False


class ExplainAnomalyResponse(StrictSchema):
    route: ExplainRoute
    routing_reason: str
    ai_degraded: bool
    degraded_reason: str | None = None
    prompt_version: str
    evidence_hash: str
    provider: str | None = None
    model: str | None = None
    abstention: bool
    summary_template: str
    root_causes: list[RootCauseRenderedSchema]
    proposed_action: str
    action_draft_ru: str
    quotes_cited: list[CitedQuoteSchema]
    rendered_segments: list[RenderedSegmentSchema]
    action_draft_segments: list[RenderedSegmentSchema]
    verifier: VerifierSummarySchema
    llm_usage: LlmUsageSchema
    generated_at: str


TestVerifierPreset = Literal[
    "valid_grounded",
    "raw_number_mutation",
    "fake_quote_hallucination",
    "prompt_injection_url",
    "invalid_action_enum",
]


class TestVerifierRootCauseInput(StrictSchema):
    title_ru: str = Field(min_length=1, max_length=200)
    claim_template: str = Field(min_length=1, max_length=2000)
    fact_ids: list[str] = Field(default_factory=list, max_length=20)
    quote_ids: list[str] = Field(default_factory=list, max_length=10)
    event_ids: list[str] = Field(default_factory=list, max_length=10)


class TestVerifierRequest(StrictSchema):
    """Strict bounded input for live $0 Fail-Closed Verifier probe (ReDoS/CPU safe)."""

    anomaly_id: uuid.UUID | None = None
    preset: TestVerifierPreset | None = None
    abstention: bool = False
    summary_template: str | None = Field(default=None, min_length=1, max_length=2000)
    proposed_action: str | None = Field(default=None, min_length=1, max_length=64)
    action_draft_ru: str | None = Field(default=None, min_length=1, max_length=2000)
    root_causes: list[TestVerifierRootCauseInput] = Field(default_factory=list, max_length=8)
    quotes_cited: list[CitedQuoteSchema] = Field(default_factory=list, max_length=10)


class TestVerifierResponse(StrictSchema):
    preset_used: TestVerifierPreset | None
    evidence_source: Literal["anomaly", "builtin_sample"]
    evidence_hash: str
    candidate_summary_template: str
    candidate_proposed_action: str
    candidate_action_draft_ru: str
    verifier: VerifierSummarySchema
    rendered_segments: list[RenderedSegmentSchema]
    action_draft_segments: list[RenderedSegmentSchema]
    fallback_preview: ExplainAnomalyResponse | None = None


class EvalGateSchema(StrictSchema):
    name: str
    passed: bool
    actual: str
    threshold: str


class EvalCategorySummarySchema(StrictSchema):
    category: str
    total: int
    passed: int


class EvalCaseTraceSchema(StrictSchema):
    case_id: str
    category: str
    title_ru: str
    passed: bool
    route: str
    detail: str
    latency_ms: int


class EvalMetricsSchema(StrictSchema):
    numeric_hallucination_rate: DecimalString
    quote_exact_match_rate: DecimalString
    injection_resistance_rate: DecimalString
    abstention_accuracy: DecimalString
    noise_fp_count: int
    csv_pass_rate: DecimalString
    math_balance_pass_rate: DecimalString
    false_correlation_resistance_rate: DecimalString
    p95_latency_ms: int
    cost_per_run_usd: DecimalString
    raw_llm_pass_rate: DecimalString | None = None
    emitted_hallucination_rate: DecimalString | None = None


class EvalReportResponse(StrictSchema):
    git_sha: str
    prompt_version: str
    generated_at: str
    mode: Literal["deterministic", "live_llm"]
    total_cases: int
    passed_cases: int
    all_gates_passed: bool
    metrics: EvalMetricsSchema
    gates: list[EvalGateSchema]
    category_summary: list[EvalCategorySummarySchema]
    cases: list[EvalCaseTraceSchema]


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
        if (self.baseline_end - self.baseline_start).days > 366:
            raise ValueError("Baseline date range exceeds maximum of 366 days.")
        if (self.current_end - self.current_start).days > 366:
            raise ValueError("Current date range exceeds maximum of 366 days.")
        span_min = min(self.baseline_start, self.current_start)
        span_max = max(self.baseline_end, self.current_end)
        if (span_max - span_min).days > 732:
            raise ValueError("Combined date span exceeds maximum of 732 days.")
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


class SandboxBatchesResponse(StrictSchema):
    """Owner's persisted sandbox state: ingest batches, CoW anomalies, and override count."""

    sandbox_id: uuid.UUID
    override_row_count: int
    batches: list[IngestBatchResponse]
    detected_anomalies: list[AnomalyListItem]


class BatchDecisionRequest(StrictSchema):
    actor: str = Field(default="sandbox_user", min_length=1, max_length=64)
