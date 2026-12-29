"""SQLAlchemy 2.0 PostgreSQL 16 ledger models (16 tables, NUMERIC(14,2), zero FLOAT)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

MONEY = Numeric(14, 2)
RATE = Numeric(6, 4)
PCT = Numeric(8, 4)
DIM_CM = Numeric(8, 2)
VOL_L = Numeric(10, 3)
USD_COST = Numeric(10, 6)


class Base(DeclarativeBase):
    """Declarative base with deterministic PostgreSQL constraint names."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Channel(Base):
    """Channel-Agnostic registry covering WB, Ozon, and B2B wholesale (1C)."""

    __tablename__ = "channels"
    __table_args__ = (
        CheckConstraint("code IN ('wb', 'ozon', 'b2b_1c')", name="code_enum"),
        CheckConstraint("settlement_lag_days >= 0", name="settlement_lag_nonneg"),
        CheckConstraint("tax_rate >= 0 AND tax_rate <= 1", name="tax_rate_range"),
        CheckConstraint("vat_rate >= 0 AND vat_rate <= 1", name="vat_rate_range"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(24), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    settlement_lag_days: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    tax_scheme: Mapped[str] = mapped_column(String(32), nullable=False)
    tax_rate: Mapped[Decimal] = mapped_column(RATE, nullable=False)
    vat_rate: Mapped[Decimal] = mapped_column(RATE, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="RUB")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Sku(Base):
    """Master product catalog shared across channels."""

    __tablename__ = "skus"
    __table_args__ = (
        CheckConstraint("cogs_rub >= 0", name="cogs_nonneg"),
        CheckConstraint("base_retail_price_rub > 0", name="retail_price_pos"),
        CheckConstraint("base_b2b_price_rub > 0", name="b2b_price_pos"),
        CheckConstraint("declared_length_cm > 0", name="length_pos"),
        CheckConstraint("declared_width_cm > 0", name="width_pos"),
        CheckConstraint("declared_height_cm > 0", name="height_pos"),
        CheckConstraint("declared_volume_l > 0", name="volume_pos"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sku_code: Mapped[str] = mapped_column(String(48), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(80), nullable=False)
    cogs_rub: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    base_retail_price_rub: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    base_b2b_price_rub: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    declared_length_cm: Mapped[Decimal] = mapped_column(DIM_CM, nullable=False)
    declared_width_cm: Mapped[Decimal] = mapped_column(DIM_CM, nullable=False)
    declared_height_cm: Mapped[Decimal] = mapped_column(DIM_CM, nullable=False)
    declared_volume_l: Mapped[Decimal] = mapped_column(VOL_L, nullable=False)
    core_sizes: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Sandbox(Base):
    """Copy-on-Write visitor sandbox with TTL and VPS disk/session quotas."""

    __tablename__ = "sandboxes"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'expired', 'deleted')", name="status_enum"),
        CheckConstraint(
            "webhook_inspector_mode IN ('normal', 'fail_500', 'timeout')",
            name="webhook_inspector_mode_enum",
        ),
        CheckConstraint("override_row_count >= 0", name="override_rows_nonneg"),
        CheckConstraint("total_upload_bytes >= 0", name="upload_bytes_nonneg"),
        Index(
            "ix_sandboxes_active_ip",
            "client_ip_hash",
            postgresql_where=text("status = 'active'"),
        ),
        Index("ix_sandboxes_expires_at", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    client_ip_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="active")
    webhook_inspector_mode: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="normal"
    )
    override_row_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    total_upload_bytes: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class IngestBatch(Base):
    """Idempotent CSV import ledger with 2-tier Circuit Breaker and soft-quarantine staging."""

    __tablename__ = "ingest_batches"
    __table_args__ = (
        CheckConstraint("channel_code IN ('wb', 'ozon', 'b2b_1c')", name="channel_enum"),
        CheckConstraint(
            "status IN ('accepted', 'soft_quarantine', 'hard_blocked', 'confirmed', 'rejected')",
            name="status_enum",
        ),
        CheckConstraint("row_count >= 0", name="row_count_nonneg"),
        CheckConstraint("accepted_rows >= 0", name="accepted_rows_nonneg"),
        CheckConstraint("rejected_rows >= 0", name="rejected_rows_nonneg"),
        UniqueConstraint(
            "sandbox_id",
            "file_sha256",
            name="uq_ingest_batches_sandbox_sha256",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_ingest_batches_sandbox_id", "sandbox_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    sandbox_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sandboxes.id", ondelete="CASCADE"), nullable=True
    )
    channel_code: Mapped[str] = mapped_column(String(24), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    detected_encoding: Mapped[str] = mapped_column(String(32), nullable=False)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    accepted_rows: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    rejected_rows: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    breaker_reasons: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    promo_context: Mapped[str | None] = mapped_column(String(64), nullable=True)
    staged_rows: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    confirmed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class DailyOps(Base):
    """Contour 1: read-only 90-day base daily operational metrics."""

    __tablename__ = "daily_ops"
    __table_args__ = (
        CheckConstraint("orders_count >= 0", name="orders_nonneg"),
        CheckConstraint("buyouts_est_count >= 0", name="buyouts_est_nonneg"),
        CheckConstraint("returns_count >= 0", name="returns_nonneg"),
        CheckConstraint("orders_revenue_rub >= 0", name="orders_revenue_nonneg"),
        CheckConstraint("net_sales_rub >= 0", name="net_sales_nonneg"),
        CheckConstraint("cogs_rub >= 0", name="cogs_nonneg"),
        CheckConstraint("logistics_rub >= 0", name="logistics_nonneg"),
        CheckConstraint("storage_rub >= 0", name="storage_nonneg"),
        CheckConstraint("commission_rub >= 0", name="commission_nonneg"),
        CheckConstraint("fines_rub >= 0", name="fines_nonneg"),
        CheckConstraint("ad_spend_rub >= 0", name="ad_spend_nonneg"),
        CheckConstraint("tax_est_rub >= 0", name="tax_est_nonneg"),
        CheckConstraint("stock_qty >= 0", name="stock_qty_nonneg"),
        CheckConstraint(
            "localization_index IS NULL OR (localization_index >= 0 AND localization_index <= 1)",
            name="loc_index_range",
        ),
        CheckConstraint(
            "measured_volume_l IS NULL OR measured_volume_l > 0",
            name="measured_volume_pos",
        ),
        CheckConstraint("drr_pct >= 0", name="drr_nonneg"),
        CheckConstraint("avg_price_rub >= 0", name="avg_price_nonneg"),
        CheckConstraint("discount_pct >= 0 AND discount_pct <= 1", name="discount_range"),
        UniqueConstraint(
            "op_date",
            "channel_id",
            "sku_id",
            "size_code",
            "warehouse_code",
            name="uq_daily_ops_grain",
        ),
        Index("ix_daily_ops_channel_date", "channel_id", "op_date"),
        Index("ix_daily_ops_sku_date", "sku_id", "op_date"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    op_date: Mapped[date] = mapped_column(Date, nullable=False)
    channel_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("channels.id", ondelete="RESTRICT"), nullable=False
    )
    sku_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("skus.id", ondelete="RESTRICT"), nullable=False
    )
    size_code: Mapped[str] = mapped_column(String(16), nullable=False)
    warehouse_code: Mapped[str] = mapped_column(String(64), nullable=False)
    orders_count: Mapped[int] = mapped_column(Integer, nullable=False)
    buyouts_est_count: Mapped[int] = mapped_column(Integer, nullable=False)
    returns_count: Mapped[int] = mapped_column(Integer, nullable=False)
    orders_revenue_rub: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    net_sales_rub: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    cogs_rub: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    logistics_rub: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    storage_rub: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    commission_rub: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    fines_rub: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    ad_spend_rub: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    tax_est_rub: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    stock_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    is_oos: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    localization_index: Mapped[Decimal | None] = mapped_column(RATE, nullable=True)
    measured_volume_l: Mapped[Decimal | None] = mapped_column(VOL_L, nullable=True)
    drr_pct: Mapped[Decimal] = mapped_column(PCT, nullable=False, server_default="0.0000")
    avg_price_rub: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    discount_pct: Mapped[Decimal] = mapped_column(RATE, nullable=False, server_default="0.0000")
    source_batch_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("ingest_batches.id", ondelete="SET NULL"), nullable=True
    )


class WeeklySettlement(Base):
    """Contour 2: settled weekly financial statements with 14-21 day cohort lag."""

    __tablename__ = "weekly_settlement"
    __table_args__ = (
        CheckConstraint("ordered_units >= 0", name="ordered_units_nonneg"),
        CheckConstraint("settled_buyout_units >= 0", name="settled_buyouts_nonneg"),
        CheckConstraint("settled_return_units >= 0", name="settled_returns_nonneg"),
        CheckConstraint(
            "settled_buyout_rate IS NULL OR "
            "(settled_buyout_rate >= 0 AND settled_buyout_rate <= 1)",
            name="buyout_rate_range",
        ),
        CheckConstraint("settled_sales_rub >= 0", name="settled_sales_nonneg"),
        CheckConstraint("settled_commission_rub >= 0", name="settled_commission_nonneg"),
        CheckConstraint("settled_logistics_rub >= 0", name="settled_logistics_nonneg"),
        CheckConstraint("settled_storage_rub >= 0", name="settled_storage_nonneg"),
        CheckConstraint("settled_fines_rub >= 0", name="settled_fines_nonneg"),
        UniqueConstraint(
            "order_cohort_week",
            "settlement_date",
            "channel_id",
            "sku_id",
            "size_code",
            "warehouse_code",
            name="uq_weekly_settlement_grain",
        ),
        Index("ix_weekly_settlement_channel_sku_week", "channel_id", "sku_id", "order_cohort_week"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    order_cohort_week: Mapped[date] = mapped_column(Date, nullable=False)
    settlement_date: Mapped[date] = mapped_column(Date, nullable=False)
    channel_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("channels.id", ondelete="RESTRICT"), nullable=False
    )
    sku_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("skus.id", ondelete="RESTRICT"), nullable=False
    )
    size_code: Mapped[str] = mapped_column(String(16), nullable=False)
    warehouse_code: Mapped[str] = mapped_column(String(64), nullable=False)
    is_cohort_closed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    ordered_units: Mapped[int] = mapped_column(Integer, nullable=False)
    settled_buyout_units: Mapped[int] = mapped_column(Integer, nullable=False)
    settled_return_units: Mapped[int] = mapped_column(Integer, nullable=False)
    settled_buyout_rate: Mapped[Decimal | None] = mapped_column(RATE, nullable=True)
    settled_sales_rub: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    settled_commission_rub: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    settled_logistics_rub: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    settled_storage_rub: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    settled_fines_rub: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    settled_payout_rub: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    source_batch_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("ingest_batches.id", ondelete="SET NULL"), nullable=True
    )


class SandboxOverride(Base):
    """Sparse Copy-on-Write deltas merged over daily_ops via SQL CTE."""

    __tablename__ = "sandbox_overrides"
    __table_args__ = (
        CheckConstraint("override_op IN ('upsert', 'delete')", name="override_op_enum"),
        CheckConstraint("orders_count IS NULL OR orders_count >= 0", name="orders_nonneg"),
        CheckConstraint(
            "buyouts_est_count IS NULL OR buyouts_est_count >= 0", name="buyouts_nonneg"
        ),
        CheckConstraint("returns_count IS NULL OR returns_count >= 0", name="returns_nonneg"),
        CheckConstraint(
            "orders_revenue_rub IS NULL OR orders_revenue_rub >= 0", name="orders_rev_nonneg"
        ),
        CheckConstraint("net_sales_rub IS NULL OR net_sales_rub >= 0", name="net_sales_nonneg"),
        CheckConstraint("cogs_rub IS NULL OR cogs_rub >= 0", name="cogs_nonneg"),
        CheckConstraint("logistics_rub IS NULL OR logistics_rub >= 0", name="logistics_nonneg"),
        CheckConstraint("storage_rub IS NULL OR storage_rub >= 0", name="storage_nonneg"),
        CheckConstraint("commission_rub IS NULL OR commission_rub >= 0", name="commission_nonneg"),
        CheckConstraint("fines_rub IS NULL OR fines_rub >= 0", name="fines_nonneg"),
        CheckConstraint("ad_spend_rub IS NULL OR ad_spend_rub >= 0", name="ad_spend_nonneg"),
        CheckConstraint("tax_est_rub IS NULL OR tax_est_rub >= 0", name="tax_est_nonneg"),
        CheckConstraint("stock_qty IS NULL OR stock_qty >= 0", name="stock_qty_nonneg"),
        CheckConstraint(
            "localization_index IS NULL OR (localization_index >= 0 AND localization_index <= 1)",
            name="loc_index_range",
        ),
        CheckConstraint(
            "measured_volume_l IS NULL OR measured_volume_l > 0", name="measured_volume_pos"
        ),
        CheckConstraint("drr_pct IS NULL OR drr_pct >= 0", name="drr_nonneg"),
        CheckConstraint("avg_price_rub IS NULL OR avg_price_rub >= 0", name="avg_price_nonneg"),
        CheckConstraint(
            "discount_pct IS NULL OR (discount_pct >= 0 AND discount_pct <= 1)",
            name="discount_range",
        ),
        UniqueConstraint(
            "sandbox_id",
            "op_date",
            "channel_id",
            "sku_id",
            "size_code",
            "warehouse_code",
            name="uq_sandbox_overrides_grain",
        ),
        Index("ix_sandbox_overrides_sandbox_date", "sandbox_id", "op_date"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    sandbox_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sandboxes.id", ondelete="CASCADE"), nullable=False
    )
    op_date: Mapped[date] = mapped_column(Date, nullable=False)
    channel_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("channels.id", ondelete="RESTRICT"), nullable=False
    )
    sku_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("skus.id", ondelete="RESTRICT"), nullable=False
    )
    size_code: Mapped[str] = mapped_column(String(16), nullable=False)
    warehouse_code: Mapped[str] = mapped_column(String(64), nullable=False)
    batch_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("ingest_batches.id", ondelete="SET NULL"), nullable=True
    )
    override_op: Mapped[str] = mapped_column(String(16), nullable=False, server_default="upsert")
    orders_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    buyouts_est_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    returns_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    orders_revenue_rub: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    net_sales_rub: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    cogs_rub: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    logistics_rub: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    storage_rub: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    commission_rub: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    fines_rub: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    ad_spend_rub: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    tax_est_rub: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    stock_qty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_oos: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    localization_index: Mapped[Decimal | None] = mapped_column(RATE, nullable=True)
    measured_volume_l: Mapped[Decimal | None] = mapped_column(VOL_L, nullable=True)
    drr_pct: Mapped[Decimal | None] = mapped_column(PCT, nullable=True)
    avg_price_rub: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    discount_pct: Mapped[Decimal | None] = mapped_column(RATE, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class OpsEvent(Base):
    """Append-only operational changelog powering Deterministic-First routing."""

    __tablename__ = "ops_events"
    __table_args__ = (
        Index("ix_ops_events_date_channel_sku", "event_date", "channel_id", "sku_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    event_date: Mapped[date] = mapped_column(Date, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    channel_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("channels.id", ondelete="RESTRICT"), nullable=True
    )
    sku_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("skus.id", ondelete="RESTRICT"), nullable=True
    )
    size_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    warehouse_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    actor: Mapped[str] = mapped_column(String(64), nullable=False)
    old_value_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    new_value_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    summary_ru: Mapped[str] = mapped_column(Text, nullable=False)
    dedup_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)


class CustomerReview(Base):
    """Unstructured Russian buyer reviews, return reasons, and PVZ/B2B claims."""

    __tablename__ = "customer_reviews"
    __table_args__ = (
        CheckConstraint("rating >= 1 AND rating <= 5", name="rating_range"),
        CheckConstraint(
            "ticket_kind IN ('review', 'return_reason', 'pvz_claim', 'b2b_note')",
            name="ticket_kind_enum",
        ),
        Index("ix_customer_reviews_channel_sku_date", "channel_id", "sku_id", "review_date"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    review_date: Mapped[date] = mapped_column(Date, nullable=False)
    channel_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("channels.id", ondelete="RESTRICT"), nullable=False
    )
    sku_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("skus.id", ondelete="RESTRICT"), nullable=False
    )
    size_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    warehouse_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    rating: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    ticket_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    text_ru: Mapped[str] = mapped_column(Text, nullable=False)
    external_ref: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)


class Anomaly(Base):
    """Detected incident and HITL state machine with optimistic locking (`version`)."""

    __tablename__ = "anomalies"
    __table_args__ = (
        CheckConstraint("severity IN ('critical', 'high', 'medium', 'info')", name="severity_enum"),
        CheckConstraint(
            "status IN ('new', 'notified', 'approved', 'dismissed', 'resolved', 'abstained')",
            name="status_enum",
        ),
        CheckConstraint(
            "proposed_action IS NULL OR proposed_action IN ("
            "'quarantine_import', 'pause_ads_or_cap_bid', "
            "'draft_mp_dimension_dispute', 'draft_price_stoplist_and_task', "
            "'insufficient_evidence')",
            name="proposed_action_enum",
        ),
        CheckConstraint("period_end >= period_start", name="period_order"),
        CheckConstraint("version >= 1", name="version_pos"),
        UniqueConstraint(
            "sandbox_id",
            "incident_key",
            name="uq_anomalies_sandbox_incident_key",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_anomalies_sandbox_id", "sandbox_id"),
        Index("ix_anomalies_status_severity", "status", "severity"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    sandbox_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sandboxes.id", ondelete="CASCADE"), nullable=True
    )
    incident_key: Mapped[str] = mapped_column(String(128), nullable=False)
    title_ru: Mapped[str] = mapped_column(String(200), nullable=False)
    anomaly_kind: Mapped[str] = mapped_column(String(48), nullable=False)
    invariant_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default="new")
    proposed_action: Mapped[str | None] = mapped_column(String(48), nullable=True)
    channel_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("channels.id", ondelete="RESTRICT"), nullable=False
    )
    sku_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("skus.id", ondelete="RESTRICT"), nullable=True
    )
    size_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    warehouse_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    estimated_impact_rub: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    is_abstention: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    evidence_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fact_ledger_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    ai_cache_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AnomalyAuditLog(Base):
    """Append-only audit trail for HITL decisions and status transitions."""

    __tablename__ = "anomaly_audit_log"
    __table_args__ = (
        CheckConstraint(
            "to_status IN ('new', 'notified', 'approved', 'dismissed', 'resolved', 'abstained')",
            name="to_status_enum",
        ),
        CheckConstraint(
            "actor_channel IN ('system', 'web_ui', 'telegram_preview', 'telegram_bot', 'api')",
            name="actor_channel_enum",
        ),
        Index("ix_anomaly_audit_log_anomaly_id", "anomaly_id"),
        Index("ix_anomaly_audit_log_sandbox_id", "sandbox_id"),
        Index(
            "uq_anomaly_audit_log_sandbox_idem",
            "sandbox_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
            postgresql_nulls_not_distinct=True,
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    anomaly_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("anomalies.id", ondelete="CASCADE"), nullable=False
    )
    sandbox_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sandboxes.id", ondelete="CASCADE"), nullable=True
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    from_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    to_status: Mapped[str] = mapped_column(String(24), nullable=False)
    action_enum: Mapped[str | None] = mapped_column(String(48), nullable=True)
    actor: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_channel: Mapped[str] = mapped_column(String(24), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class OutboxJob(Base):
    """Transactional Outbox for Stage 4 FOR UPDATE SKIP LOCKED asyncio worker."""

    __tablename__ = "outbox_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'processing', 'succeeded', 'failed', 'dlq')",
            name="status_enum",
        ),
        CheckConstraint("attempts >= 0", name="attempts_nonneg"),
        CheckConstraint("max_attempts >= 1", name="max_attempts_pos"),
        Index(
            "ix_outbox_jobs_due",
            "next_run_at",
            postgresql_where=text("status IN ('pending', 'failed')"),
        ),
        Index("ix_outbox_jobs_sandbox_id", "sandbox_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    sandbox_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sandboxes.id", ondelete="CASCADE"), nullable=True
    )
    job_type: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="5")
    next_run_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    locked_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class WebhookDelivery(Base):
    """SSRF-safe HMAC Webhook Inspector & delivery log."""

    __tablename__ = "webhook_deliveries"
    __table_args__ = (
        CheckConstraint(
            "target_mode IN ('inspector_sink', 'allowlisted_host')",
            name="target_mode_enum",
        ),
        CheckConstraint(
            "status IN ('pending', 'delivered', 'failed', 'dlq')",
            name="status_enum",
        ),
        CheckConstraint("attempt_number >= 1", name="attempt_pos"),
        Index("ix_webhook_deliveries_sandbox_id", "sandbox_id"),
        Index("ix_webhook_deliveries_anomaly_id", "anomaly_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    sandbox_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sandboxes.id", ondelete="CASCADE"), nullable=True
    )
    outbox_job_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("outbox_jobs.id", ondelete="SET NULL"), nullable=True
    )
    anomaly_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("anomalies.id", ondelete="SET NULL"), nullable=True
    )
    target_mode: Mapped[str] = mapped_column(String(24), nullable=False)
    destination: Mapped[str] = mapped_column(String(255), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    signature_hmac_sha256: Mapped[str] = mapped_column(String(128), nullable=False)
    request_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    response_excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pending")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class LlmUsageDaily(Base):
    """Daily LLM token and USD spend ledger enforcing the hard daily budget cap."""

    __tablename__ = "llm_usage_daily"
    __table_args__ = (
        CheckConstraint("request_count >= 0", name="request_count_nonneg"),
        CheckConstraint("input_tokens >= 0", name="input_tokens_nonneg"),
        CheckConstraint("output_tokens >= 0", name="output_tokens_nonneg"),
        CheckConstraint("spent_usd >= 0", name="spent_usd_nonneg"),
    )

    usage_date: Mapped[date] = mapped_column(Date, primary_key=True)
    request_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    spent_usd: Mapped[Decimal] = mapped_column(USD_COST, nullable=False, server_default="0.000000")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SandboxTelegramLink(Base):
    """Strict 1:1 personal Telegram deep-link binding scoped to a single visitor sandbox."""

    __tablename__ = "sandbox_telegram_links"

    sandbox_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("sandboxes.id", ondelete="CASCADE"),
        primary_key=True,
    )
    link_token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    telegram_chat_id: Mapped[int | None] = mapped_column(BigInteger, unique=True, nullable=True)
    telegram_username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    linked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RuntimeCircuitBreaker(Base):
    """Cross-process Circuit Breaker state & worker heartbeat shared between worker and API."""

    __tablename__ = "runtime_circuit_breakers"
    __table_args__ = (
        CheckConstraint("state IN ('closed', 'open', 'half_open')", name="state_enum"),
        CheckConstraint("consecutive_failures >= 0", name="consecutive_failures_nonneg"),
        Index("ix_runtime_circuit_breakers_sandbox_id", "sandbox_id"),
    )

    target_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    sandbox_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sandboxes.id", ondelete="CASCADE"), nullable=True
    )
    state: Mapped[str] = mapped_column(String(16), nullable=False, server_default="closed")
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    opened_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    half_open_probe_in_flight: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    worker_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
