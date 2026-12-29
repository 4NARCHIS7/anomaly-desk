"""Canonical domain string enums shared across ORM, seed, ingest, and HITL."""

from __future__ import annotations

from enum import StrEnum


class ChannelCode(StrEnum):
    WB = "wb"
    OZON = "ozon"
    B2B_1C = "b2b_1c"


class SandboxStatus(StrEnum):
    ACTIVE = "active"
    EXPIRED = "expired"
    DELETED = "deleted"


class IngestBatchStatus(StrEnum):
    ACCEPTED = "accepted"
    SOFT_QUARANTINE = "soft_quarantine"
    HARD_BLOCKED = "hard_blocked"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


class OverrideOp(StrEnum):
    UPSERT = "upsert"
    DELETE = "delete"


class OpsEventType(StrEnum):
    PRICE_CHANGE = "price_change"
    SPP_CHANGE = "spp_change"
    PROMO_AUTO_JOIN = "promo_auto_join"
    PROMO_CALENDAR = "promo_calendar"
    DIMENSION_REMEASURE = "dimension_remeasure"
    TARIFF_CHANGE = "tariff_change"
    AD_BID_CHANGE = "ad_bid_change"
    STOCK_RECEIPT = "stock_receipt"
    B2B_DISCOUNT_OVERRIDE = "b2b_discount_override"
    QUALITY_ALERT = "quality_alert"


class TicketKind(StrEnum):
    REVIEW = "review"
    RETURN_REASON = "return_reason"
    PVZ_CLAIM = "pvz_claim"
    B2B_NOTE = "b2b_note"


class AnomalyKind(StrEnum):
    PHANTOM_DIMENSIONS = "phantom_dimensions"
    DEFECTIVE_SIZE_BATCH = "defective_size_batch"
    AUTO_PROMO_LOC_DROP = "auto_promo_loc_drop"
    ZOMBIE_ADS_OOS = "zombie_ads_oos"
    B2B_PRICE_ERROR = "b2b_price_error"
    COHORT_LAG_ABSTENTION = "cohort_lag_abstention"
    MAD_OUTLIER = "mad_outlier"
    MARGIN_DRIFT = "margin_drift"


class AnomalySeverity(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    INFO = "info"


class AnomalyStatus(StrEnum):
    """Canonical HITL incident statuses (Stage 1+ contract)."""

    NEW = "new"
    NOTIFIED = "notified"
    APPROVED = "approved"
    DISMISSED = "dismissed"
    RESOLVED = "resolved"
    ABSTAINED = "abstained"


class ProposedAction(StrEnum):
    """Strict allowlist of bounded blast-radius HITL actions (ADR-0002)."""

    QUARANTINE_IMPORT = "quarantine_import"
    PAUSE_ADS_OR_CAP_BID = "pause_ads_or_cap_bid"
    DRAFT_MP_DIMENSION_DISPUTE = "draft_mp_dimension_dispute"
    DRAFT_PRICE_STOPLIST_AND_TASK = "draft_price_stoplist_and_task"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class ActorChannel(StrEnum):
    SYSTEM = "system"
    WEB_UI = "web_ui"
    TELEGRAM_PREVIEW = "telegram_preview"
    TELEGRAM_BOT = "telegram_bot"
    API = "api"


class OutboxStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    DLQ = "dlq"


class WebhookTargetMode(StrEnum):
    INSPECTOR_SINK = "inspector_sink"
    ALLOWLISTED_HOST = "allowlisted_host"


class WebhookDeliveryStatus(StrEnum):
    PENDING = "pending"
    DELIVERED = "delivered"
    FAILED = "failed"
    DLQ = "dlq"


class WebhookInspectorMode(StrEnum):
    NORMAL = "normal"
    FAIL_500 = "fail_500"
    TIMEOUT = "timeout"


class CircuitBreakerState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class OutboxJobType(StrEnum):
    WEBHOOK_DELIVER = "webhook.deliver"
    TELEGRAM_SEND_CARD = "telegram.send_card"
    TELEGRAM_EDIT_CARD = "telegram.edit_card"
