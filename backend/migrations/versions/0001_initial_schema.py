"""Create initial 13-table PostgreSQL 16 ledger schema (NUMERIC(14,2), zero FLOAT).

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-29 09:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "channels",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("code", sa.String(length=24), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("settlement_lag_days", sa.Integer(), server_default="0", nullable=False),
        sa.Column("tax_scheme", sa.String(length=32), nullable=False),
        sa.Column("tax_rate", sa.Numeric(precision=6, scale=4), nullable=False),
        sa.Column("vat_rate", sa.Numeric(precision=6, scale=4), nullable=False),
        sa.Column("currency", sa.String(length=3), server_default="RUB", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("code IN ('wb', 'ozon', 'b2b_1c')", name=op.f("ck_channels_code_enum")),
        sa.CheckConstraint(
            "settlement_lag_days >= 0", name=op.f("ck_channels_settlement_lag_nonneg")
        ),
        sa.CheckConstraint(
            "tax_rate >= 0 AND tax_rate <= 1", name=op.f("ck_channels_tax_rate_range")
        ),
        sa.CheckConstraint(
            "vat_rate >= 0 AND vat_rate <= 1", name=op.f("ck_channels_vat_rate_range")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_channels")),
        sa.UniqueConstraint("code", name=op.f("uq_channels_code")),
    )

    op.create_table(
        "skus",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("sku_code", sa.String(length=48), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=80), nullable=False),
        sa.Column("cogs_rub", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("base_retail_price_rub", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("base_b2b_price_rub", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("declared_length_cm", sa.Numeric(precision=8, scale=2), nullable=False),
        sa.Column("declared_width_cm", sa.Numeric(precision=8, scale=2), nullable=False),
        sa.Column("declared_height_cm", sa.Numeric(precision=8, scale=2), nullable=False),
        sa.Column("declared_volume_l", sa.Numeric(precision=10, scale=3), nullable=False),
        sa.Column(
            "core_sizes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("cogs_rub >= 0", name=op.f("ck_skus_cogs_nonneg")),
        sa.CheckConstraint("base_retail_price_rub > 0", name=op.f("ck_skus_retail_price_pos")),
        sa.CheckConstraint("base_b2b_price_rub > 0", name=op.f("ck_skus_b2b_price_pos")),
        sa.CheckConstraint("declared_length_cm > 0", name=op.f("ck_skus_length_pos")),
        sa.CheckConstraint("declared_width_cm > 0", name=op.f("ck_skus_width_pos")),
        sa.CheckConstraint("declared_height_cm > 0", name=op.f("ck_skus_height_pos")),
        sa.CheckConstraint("declared_volume_l > 0", name=op.f("ck_skus_volume_pos")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_skus")),
        sa.UniqueConstraint("sku_code", name=op.f("uq_skus_sku_code")),
    )

    op.create_table(
        "sandboxes",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("client_ip_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("override_row_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("total_upload_bytes", sa.Integer(), server_default="0", nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('active', 'expired', 'deleted')", name=op.f("ck_sandboxes_status_enum")
        ),
        sa.CheckConstraint(
            "override_row_count >= 0", name=op.f("ck_sandboxes_override_rows_nonneg")
        ),
        sa.CheckConstraint(
            "total_upload_bytes >= 0", name=op.f("ck_sandboxes_upload_bytes_nonneg")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sandboxes")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_sandboxes_token_hash")),
    )
    op.create_index(
        "ix_sandboxes_active_ip",
        "sandboxes",
        ["client_ip_hash"],
        unique=False,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.create_index("ix_sandboxes_expires_at", "sandboxes", ["expires_at"], unique=False)

    op.create_table(
        "ingest_batches",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sandbox_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("channel_code", sa.String(length=24), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("detected_encoding", sa.String(length=32), nullable=False),
        sa.Column("file_sha256", sa.String(length=64), nullable=False),
        sa.Column("row_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("accepted_rows", sa.Integer(), server_default="0", nullable=False),
        sa.Column("rejected_rows", sa.Integer(), server_default="0", nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column(
            "breaker_reasons",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("promo_context", sa.String(length=64), nullable=True),
        sa.Column("staged_rows", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("confirmed_by", sa.String(length=64), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "channel_code IN ('wb', 'ozon', 'b2b_1c')", name=op.f("ck_ingest_batches_channel_enum")
        ),
        sa.CheckConstraint(
            "status IN ('accepted', 'soft_quarantine', 'hard_blocked', 'confirmed', 'rejected')",
            name=op.f("ck_ingest_batches_status_enum"),
        ),
        sa.CheckConstraint("row_count >= 0", name=op.f("ck_ingest_batches_row_count_nonneg")),
        sa.CheckConstraint(
            "accepted_rows >= 0", name=op.f("ck_ingest_batches_accepted_rows_nonneg")
        ),
        sa.CheckConstraint(
            "rejected_rows >= 0", name=op.f("ck_ingest_batches_rejected_rows_nonneg")
        ),
        sa.ForeignKeyConstraint(
            ["sandbox_id"],
            ["sandboxes.id"],
            name=op.f("fk_ingest_batches_sandbox_id_sandboxes"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ingest_batches")),
        sa.UniqueConstraint(
            "sandbox_id",
            "file_sha256",
            name="uq_ingest_batches_sandbox_sha256",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index("ix_ingest_batches_sandbox_id", "ingest_batches", ["sandbox_id"], unique=False)

    op.create_table(
        "daily_ops",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("op_date", sa.Date(), nullable=False),
        sa.Column("channel_id", sa.Integer(), nullable=False),
        sa.Column("sku_id", sa.Integer(), nullable=False),
        sa.Column("size_code", sa.String(length=16), nullable=False),
        sa.Column("warehouse_code", sa.String(length=64), nullable=False),
        sa.Column("orders_count", sa.Integer(), nullable=False),
        sa.Column("buyouts_est_count", sa.Integer(), nullable=False),
        sa.Column("returns_count", sa.Integer(), nullable=False),
        sa.Column("orders_revenue_rub", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("net_sales_rub", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("cogs_rub", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("logistics_rub", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("storage_rub", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("commission_rub", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("fines_rub", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("ad_spend_rub", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("tax_est_rub", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("stock_qty", sa.Integer(), nullable=False),
        sa.Column("is_oos", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("localization_index", sa.Numeric(precision=6, scale=4), nullable=True),
        sa.Column("measured_volume_l", sa.Numeric(precision=10, scale=3), nullable=True),
        sa.Column(
            "drr_pct", sa.Numeric(precision=8, scale=4), server_default="0.0000", nullable=False
        ),
        sa.Column("avg_price_rub", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column(
            "discount_pct",
            sa.Numeric(precision=6, scale=4),
            server_default="0.0000",
            nullable=False,
        ),
        sa.Column("source_batch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.CheckConstraint("orders_count >= 0", name=op.f("ck_daily_ops_orders_nonneg")),
        sa.CheckConstraint("buyouts_est_count >= 0", name=op.f("ck_daily_ops_buyouts_est_nonneg")),
        sa.CheckConstraint("returns_count >= 0", name=op.f("ck_daily_ops_returns_nonneg")),
        sa.CheckConstraint(
            "orders_revenue_rub >= 0", name=op.f("ck_daily_ops_orders_revenue_nonneg")
        ),
        sa.CheckConstraint("net_sales_rub >= 0", name=op.f("ck_daily_ops_net_sales_nonneg")),
        sa.CheckConstraint("cogs_rub >= 0", name=op.f("ck_daily_ops_cogs_nonneg")),
        sa.CheckConstraint("logistics_rub >= 0", name=op.f("ck_daily_ops_logistics_nonneg")),
        sa.CheckConstraint("storage_rub >= 0", name=op.f("ck_daily_ops_storage_nonneg")),
        sa.CheckConstraint("commission_rub >= 0", name=op.f("ck_daily_ops_commission_nonneg")),
        sa.CheckConstraint("fines_rub >= 0", name=op.f("ck_daily_ops_fines_nonneg")),
        sa.CheckConstraint("ad_spend_rub >= 0", name=op.f("ck_daily_ops_ad_spend_nonneg")),
        sa.CheckConstraint("tax_est_rub >= 0", name=op.f("ck_daily_ops_tax_est_nonneg")),
        sa.CheckConstraint("stock_qty >= 0", name=op.f("ck_daily_ops_stock_qty_nonneg")),
        sa.CheckConstraint(
            "localization_index IS NULL OR (localization_index >= 0 AND localization_index <= 1)",
            name=op.f("ck_daily_ops_loc_index_range"),
        ),
        sa.CheckConstraint(
            "measured_volume_l IS NULL OR measured_volume_l > 0",
            name=op.f("ck_daily_ops_measured_volume_pos"),
        ),
        sa.CheckConstraint("drr_pct >= 0", name=op.f("ck_daily_ops_drr_nonneg")),
        sa.CheckConstraint("avg_price_rub >= 0", name=op.f("ck_daily_ops_avg_price_nonneg")),
        sa.CheckConstraint(
            "discount_pct >= 0 AND discount_pct <= 1", name=op.f("ck_daily_ops_discount_range")
        ),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["channels.id"],
            name=op.f("fk_daily_ops_channel_id_channels"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["sku_id"],
            ["skus.id"],
            name=op.f("fk_daily_ops_sku_id_skus"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["source_batch_id"],
            ["ingest_batches.id"],
            name=op.f("fk_daily_ops_source_batch_id_ingest_batches"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_daily_ops")),
        sa.UniqueConstraint(
            "op_date",
            "channel_id",
            "sku_id",
            "size_code",
            "warehouse_code",
            name="uq_daily_ops_grain",
        ),
    )
    op.create_index(
        "ix_daily_ops_channel_date", "daily_ops", ["channel_id", "op_date"], unique=False
    )
    op.create_index("ix_daily_ops_sku_date", "daily_ops", ["sku_id", "op_date"], unique=False)

    op.create_table(
        "weekly_settlement",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("order_cohort_week", sa.Date(), nullable=False),
        sa.Column("settlement_date", sa.Date(), nullable=False),
        sa.Column("channel_id", sa.Integer(), nullable=False),
        sa.Column("sku_id", sa.Integer(), nullable=False),
        sa.Column("size_code", sa.String(length=16), nullable=False),
        sa.Column("warehouse_code", sa.String(length=64), nullable=False),
        sa.Column(
            "is_cohort_closed", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("ordered_units", sa.Integer(), nullable=False),
        sa.Column("settled_buyout_units", sa.Integer(), nullable=False),
        sa.Column("settled_return_units", sa.Integer(), nullable=False),
        sa.Column("settled_buyout_rate", sa.Numeric(precision=6, scale=4), nullable=True),
        sa.Column("settled_sales_rub", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("settled_commission_rub", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("settled_logistics_rub", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("settled_storage_rub", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("settled_fines_rub", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("settled_payout_rub", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("source_batch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.CheckConstraint(
            "ordered_units >= 0", name=op.f("ck_weekly_settlement_ordered_units_nonneg")
        ),
        sa.CheckConstraint(
            "settled_buyout_units >= 0", name=op.f("ck_weekly_settlement_settled_buyouts_nonneg")
        ),
        sa.CheckConstraint(
            "settled_return_units >= 0", name=op.f("ck_weekly_settlement_settled_returns_nonneg")
        ),
        sa.CheckConstraint(
            "settled_buyout_rate IS NULL OR "
            "(settled_buyout_rate >= 0 AND settled_buyout_rate <= 1)",
            name=op.f("ck_weekly_settlement_buyout_rate_range"),
        ),
        sa.CheckConstraint(
            "settled_sales_rub >= 0", name=op.f("ck_weekly_settlement_settled_sales_nonneg")
        ),
        sa.CheckConstraint(
            "settled_commission_rub >= 0",
            name=op.f("ck_weekly_settlement_settled_commission_nonneg"),
        ),
        sa.CheckConstraint(
            "settled_logistics_rub >= 0",
            name=op.f("ck_weekly_settlement_settled_logistics_nonneg"),
        ),
        sa.CheckConstraint(
            "settled_storage_rub >= 0", name=op.f("ck_weekly_settlement_settled_storage_nonneg")
        ),
        sa.CheckConstraint(
            "settled_fines_rub >= 0", name=op.f("ck_weekly_settlement_settled_fines_nonneg")
        ),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["channels.id"],
            name=op.f("fk_weekly_settlement_channel_id_channels"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["sku_id"],
            ["skus.id"],
            name=op.f("fk_weekly_settlement_sku_id_skus"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["source_batch_id"],
            ["ingest_batches.id"],
            name=op.f("fk_weekly_settlement_source_batch_id_ingest_batches"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_weekly_settlement")),
        sa.UniqueConstraint(
            "order_cohort_week",
            "settlement_date",
            "channel_id",
            "sku_id",
            "size_code",
            "warehouse_code",
            name="uq_weekly_settlement_grain",
        ),
    )
    op.create_index(
        "ix_weekly_settlement_channel_sku_week",
        "weekly_settlement",
        ["channel_id", "sku_id", "order_cohort_week"],
        unique=False,
    )

    op.create_table(
        "sandbox_overrides",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("sandbox_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("op_date", sa.Date(), nullable=False),
        sa.Column("channel_id", sa.Integer(), nullable=False),
        sa.Column("sku_id", sa.Integer(), nullable=False),
        sa.Column("size_code", sa.String(length=16), nullable=False),
        sa.Column("warehouse_code", sa.String(length=64), nullable=False),
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("override_op", sa.String(length=16), server_default="upsert", nullable=False),
        sa.Column("orders_count", sa.Integer(), nullable=True),
        sa.Column("buyouts_est_count", sa.Integer(), nullable=True),
        sa.Column("returns_count", sa.Integer(), nullable=True),
        sa.Column("orders_revenue_rub", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("net_sales_rub", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("cogs_rub", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("logistics_rub", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("storage_rub", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("commission_rub", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("fines_rub", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("ad_spend_rub", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("tax_est_rub", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("stock_qty", sa.Integer(), nullable=True),
        sa.Column("is_oos", sa.Boolean(), nullable=True),
        sa.Column("localization_index", sa.Numeric(precision=6, scale=4), nullable=True),
        sa.Column("measured_volume_l", sa.Numeric(precision=10, scale=3), nullable=True),
        sa.Column("drr_pct", sa.Numeric(precision=8, scale=4), nullable=True),
        sa.Column("avg_price_rub", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("discount_pct", sa.Numeric(precision=6, scale=4), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "override_op IN ('upsert', 'delete')",
            name=op.f("ck_sandbox_overrides_override_op_enum"),
        ),
        sa.CheckConstraint(
            "orders_count IS NULL OR orders_count >= 0",
            name=op.f("ck_sandbox_overrides_orders_nonneg"),
        ),
        sa.CheckConstraint(
            "buyouts_est_count IS NULL OR buyouts_est_count >= 0",
            name=op.f("ck_sandbox_overrides_buyouts_nonneg"),
        ),
        sa.CheckConstraint(
            "returns_count IS NULL OR returns_count >= 0",
            name=op.f("ck_sandbox_overrides_returns_nonneg"),
        ),
        sa.CheckConstraint(
            "orders_revenue_rub IS NULL OR orders_revenue_rub >= 0",
            name=op.f("ck_sandbox_overrides_orders_rev_nonneg"),
        ),
        sa.CheckConstraint(
            "net_sales_rub IS NULL OR net_sales_rub >= 0",
            name=op.f("ck_sandbox_overrides_net_sales_nonneg"),
        ),
        sa.CheckConstraint(
            "cogs_rub IS NULL OR cogs_rub >= 0", name=op.f("ck_sandbox_overrides_cogs_nonneg")
        ),
        sa.CheckConstraint(
            "logistics_rub IS NULL OR logistics_rub >= 0",
            name=op.f("ck_sandbox_overrides_logistics_nonneg"),
        ),
        sa.CheckConstraint(
            "storage_rub IS NULL OR storage_rub >= 0",
            name=op.f("ck_sandbox_overrides_storage_nonneg"),
        ),
        sa.CheckConstraint(
            "commission_rub IS NULL OR commission_rub >= 0",
            name=op.f("ck_sandbox_overrides_commission_nonneg"),
        ),
        sa.CheckConstraint(
            "fines_rub IS NULL OR fines_rub >= 0", name=op.f("ck_sandbox_overrides_fines_nonneg")
        ),
        sa.CheckConstraint(
            "ad_spend_rub IS NULL OR ad_spend_rub >= 0",
            name=op.f("ck_sandbox_overrides_ad_spend_nonneg"),
        ),
        sa.CheckConstraint(
            "tax_est_rub IS NULL OR tax_est_rub >= 0",
            name=op.f("ck_sandbox_overrides_tax_est_nonneg"),
        ),
        sa.CheckConstraint(
            "stock_qty IS NULL OR stock_qty >= 0",
            name=op.f("ck_sandbox_overrides_stock_qty_nonneg"),
        ),
        sa.CheckConstraint(
            "localization_index IS NULL OR (localization_index >= 0 AND localization_index <= 1)",
            name=op.f("ck_sandbox_overrides_loc_index_range"),
        ),
        sa.CheckConstraint(
            "measured_volume_l IS NULL OR measured_volume_l > 0",
            name=op.f("ck_sandbox_overrides_measured_volume_pos"),
        ),
        sa.CheckConstraint(
            "drr_pct IS NULL OR drr_pct >= 0", name=op.f("ck_sandbox_overrides_drr_nonneg")
        ),
        sa.CheckConstraint(
            "avg_price_rub IS NULL OR avg_price_rub >= 0",
            name=op.f("ck_sandbox_overrides_avg_price_nonneg"),
        ),
        sa.CheckConstraint(
            "discount_pct IS NULL OR (discount_pct >= 0 AND discount_pct <= 1)",
            name=op.f("ck_sandbox_overrides_discount_range"),
        ),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["ingest_batches.id"],
            name=op.f("fk_sandbox_overrides_batch_id_ingest_batches"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["channels.id"],
            name=op.f("fk_sandbox_overrides_channel_id_channels"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["sandbox_id"],
            ["sandboxes.id"],
            name=op.f("fk_sandbox_overrides_sandbox_id_sandboxes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["sku_id"],
            ["skus.id"],
            name=op.f("fk_sandbox_overrides_sku_id_skus"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sandbox_overrides")),
        sa.UniqueConstraint(
            "sandbox_id",
            "op_date",
            "channel_id",
            "sku_id",
            "size_code",
            "warehouse_code",
            name="uq_sandbox_overrides_grain",
        ),
    )
    op.create_index(
        "ix_sandbox_overrides_sandbox_date",
        "sandbox_overrides",
        ["sandbox_id", "op_date"],
        unique=False,
    )

    op.create_table(
        "ops_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("event_date", sa.Date(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("channel_id", sa.Integer(), nullable=True),
        sa.Column("sku_id", sa.Integer(), nullable=True),
        sa.Column("size_code", sa.String(length=16), nullable=True),
        sa.Column("warehouse_code", sa.String(length=64), nullable=True),
        sa.Column("event_type", sa.String(length=48), nullable=False),
        sa.Column("actor", sa.String(length=64), nullable=False),
        sa.Column("old_value_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("new_value_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("summary_ru", sa.Text(), nullable=False),
        sa.Column("dedup_key", sa.String(length=128), nullable=False),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["channels.id"],
            name=op.f("fk_ops_events_channel_id_channels"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["sku_id"],
            ["skus.id"],
            name=op.f("fk_ops_events_sku_id_skus"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ops_events")),
        sa.UniqueConstraint("dedup_key", name=op.f("uq_ops_events_dedup_key")),
    )
    op.create_index(
        "ix_ops_events_date_channel_sku",
        "ops_events",
        ["event_date", "channel_id", "sku_id"],
        unique=False,
    )

    op.create_table(
        "customer_reviews",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("review_date", sa.Date(), nullable=False),
        sa.Column("channel_id", sa.Integer(), nullable=False),
        sa.Column("sku_id", sa.Integer(), nullable=False),
        sa.Column("size_code", sa.String(length=16), nullable=True),
        sa.Column("warehouse_code", sa.String(length=64), nullable=True),
        sa.Column("rating", sa.SmallInteger(), nullable=False),
        sa.Column("ticket_kind", sa.String(length=24), nullable=False),
        sa.Column("text_ru", sa.Text(), nullable=False),
        sa.Column("external_ref", sa.String(length=64), nullable=False),
        sa.CheckConstraint(
            "rating >= 1 AND rating <= 5", name=op.f("ck_customer_reviews_rating_range")
        ),
        sa.CheckConstraint(
            "ticket_kind IN ('review', 'return_reason', 'pvz_claim', 'b2b_note')",
            name=op.f("ck_customer_reviews_ticket_kind_enum"),
        ),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["channels.id"],
            name=op.f("fk_customer_reviews_channel_id_channels"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["sku_id"],
            ["skus.id"],
            name=op.f("fk_customer_reviews_sku_id_skus"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customer_reviews")),
        sa.UniqueConstraint("external_ref", name=op.f("uq_customer_reviews_external_ref")),
    )
    op.create_index(
        "ix_customer_reviews_channel_sku_date",
        "customer_reviews",
        ["channel_id", "sku_id", "review_date"],
        unique=False,
    )

    op.create_table(
        "anomalies",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sandbox_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("incident_key", sa.String(length=128), nullable=False),
        sa.Column("title_ru", sa.String(length=200), nullable=False),
        sa.Column("anomaly_kind", sa.String(length=48), nullable=False),
        sa.Column("invariant_code", sa.String(length=32), nullable=True),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=24), server_default="new", nullable=False),
        sa.Column("proposed_action", sa.String(length=48), nullable=True),
        sa.Column("channel_id", sa.Integer(), nullable=False),
        sa.Column("sku_id", sa.Integer(), nullable=True),
        sa.Column("size_code", sa.String(length=16), nullable=True),
        sa.Column("warehouse_code", sa.String(length=64), nullable=True),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("estimated_impact_rub", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("is_abstention", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("evidence_hash", sa.String(length=64), nullable=True),
        sa.Column("fact_ledger_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("ai_cache_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "severity IN ('critical', 'high', 'medium', 'info')",
            name=op.f("ck_anomalies_severity_enum"),
        ),
        sa.CheckConstraint(
            "status IN ('new', 'notified', 'approved', 'dismissed', 'resolved', 'abstained')",
            name=op.f("ck_anomalies_status_enum"),
        ),
        sa.CheckConstraint(
            "proposed_action IS NULL OR proposed_action IN ("
            "'quarantine_import', 'pause_ads_or_cap_bid', "
            "'draft_mp_dimension_dispute', 'draft_price_stoplist_and_task', "
            "'insufficient_evidence')",
            name=op.f("ck_anomalies_proposed_action_enum"),
        ),
        sa.CheckConstraint("period_end >= period_start", name=op.f("ck_anomalies_period_order")),
        sa.CheckConstraint("version >= 1", name=op.f("ck_anomalies_version_pos")),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["channels.id"],
            name=op.f("fk_anomalies_channel_id_channels"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["sandbox_id"],
            ["sandboxes.id"],
            name=op.f("fk_anomalies_sandbox_id_sandboxes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["sku_id"],
            ["skus.id"],
            name=op.f("fk_anomalies_sku_id_skus"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_anomalies")),
        sa.UniqueConstraint(
            "sandbox_id",
            "incident_key",
            name="uq_anomalies_sandbox_incident_key",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index("ix_anomalies_sandbox_id", "anomalies", ["sandbox_id"], unique=False)
    op.create_index(
        "ix_anomalies_status_severity", "anomalies", ["status", "severity"], unique=False
    )

    op.create_table(
        "anomaly_audit_log",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("anomaly_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("from_status", sa.String(length=24), nullable=True),
        sa.Column("to_status", sa.String(length=24), nullable=False),
        sa.Column("action_enum", sa.String(length=48), nullable=True),
        sa.Column("actor", sa.String(length=64), nullable=False),
        sa.Column("actor_channel", sa.String(length=24), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "to_status IN ('new', 'notified', 'approved', 'dismissed', 'resolved', 'abstained')",
            name=op.f("ck_anomaly_audit_log_to_status_enum"),
        ),
        sa.CheckConstraint(
            "actor_channel IN ('system', 'web_ui', 'telegram_preview', 'telegram_bot', 'api')",
            name=op.f("ck_anomaly_audit_log_actor_channel_enum"),
        ),
        sa.ForeignKeyConstraint(
            ["anomaly_id"],
            ["anomalies.id"],
            name=op.f("fk_anomaly_audit_log_anomaly_id_anomalies"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_anomaly_audit_log")),
    )
    op.create_index(
        "ix_anomaly_audit_log_anomaly_id", "anomaly_audit_log", ["anomaly_id"], unique=False
    )

    op.create_table(
        "outbox_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sandbox_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("job_type", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column(
            "payload_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default="5", nullable=False),
        sa.Column(
            "next_run_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("locked_by", sa.String(length=64), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'succeeded', 'failed', 'dlq')",
            name=op.f("ck_outbox_jobs_status_enum"),
        ),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_outbox_jobs_attempts_nonneg")),
        sa.CheckConstraint("max_attempts >= 1", name=op.f("ck_outbox_jobs_max_attempts_pos")),
        sa.ForeignKeyConstraint(
            ["sandbox_id"],
            ["sandboxes.id"],
            name=op.f("fk_outbox_jobs_sandbox_id_sandboxes"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbox_jobs")),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_outbox_jobs_idempotency_key")),
    )
    op.create_index(
        "ix_outbox_jobs_due",
        "outbox_jobs",
        ["next_run_at"],
        unique=False,
        postgresql_where=sa.text("status IN ('pending', 'failed')"),
    )
    op.create_index("ix_outbox_jobs_sandbox_id", "outbox_jobs", ["sandbox_id"], unique=False)

    op.create_table(
        "webhook_deliveries",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sandbox_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("outbox_job_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("anomaly_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("target_mode", sa.String(length=24), nullable=False),
        sa.Column("destination", sa.String(length=255), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("signature_hmac_sha256", sa.String(length=128), nullable=False),
        sa.Column("request_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("response_excerpt", sa.Text(), nullable=True),
        sa.Column("attempt_number", sa.Integer(), server_default="1", nullable=False),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "target_mode IN ('inspector_sink', 'allowlisted_host')",
            name=op.f("ck_webhook_deliveries_target_mode_enum"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'delivered', 'failed', 'dlq')",
            name=op.f("ck_webhook_deliveries_status_enum"),
        ),
        sa.CheckConstraint("attempt_number >= 1", name=op.f("ck_webhook_deliveries_attempt_pos")),
        sa.ForeignKeyConstraint(
            ["anomaly_id"],
            ["anomalies.id"],
            name=op.f("fk_webhook_deliveries_anomaly_id_anomalies"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["outbox_job_id"],
            ["outbox_jobs.id"],
            name=op.f("fk_webhook_deliveries_outbox_job_id_outbox_jobs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["sandbox_id"],
            ["sandboxes.id"],
            name=op.f("fk_webhook_deliveries_sandbox_id_sandboxes"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_webhook_deliveries")),
    )
    op.create_index(
        "ix_webhook_deliveries_sandbox_id", "webhook_deliveries", ["sandbox_id"], unique=False
    )
    op.create_index(
        "ix_webhook_deliveries_anomaly_id", "webhook_deliveries", ["anomaly_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_webhook_deliveries_anomaly_id", table_name="webhook_deliveries")
    op.drop_index("ix_webhook_deliveries_sandbox_id", table_name="webhook_deliveries")
    op.drop_table("webhook_deliveries")

    op.drop_index("ix_outbox_jobs_sandbox_id", table_name="outbox_jobs")
    op.drop_index(
        "ix_outbox_jobs_due",
        table_name="outbox_jobs",
        postgresql_where=sa.text("status IN ('pending', 'failed')"),
    )
    op.drop_table("outbox_jobs")

    op.drop_index("ix_anomaly_audit_log_anomaly_id", table_name="anomaly_audit_log")
    op.drop_table("anomaly_audit_log")

    op.drop_index("ix_anomalies_status_severity", table_name="anomalies")
    op.drop_index("ix_anomalies_sandbox_id", table_name="anomalies")
    op.drop_table("anomalies")

    op.drop_index("ix_customer_reviews_channel_sku_date", table_name="customer_reviews")
    op.drop_table("customer_reviews")

    op.drop_index("ix_ops_events_date_channel_sku", table_name="ops_events")
    op.drop_table("ops_events")

    op.drop_index("ix_sandbox_overrides_sandbox_date", table_name="sandbox_overrides")
    op.drop_table("sandbox_overrides")

    op.drop_index("ix_weekly_settlement_channel_sku_week", table_name="weekly_settlement")
    op.drop_table("weekly_settlement")

    op.drop_index("ix_daily_ops_sku_date", table_name="daily_ops")
    op.drop_index("ix_daily_ops_channel_date", table_name="daily_ops")
    op.drop_table("daily_ops")

    op.drop_index("ix_ingest_batches_sandbox_id", table_name="ingest_batches")
    op.drop_table("ingest_batches")

    op.drop_index("ix_sandboxes_expires_at", table_name="sandboxes")
    op.drop_index(
        "ix_sandboxes_active_ip",
        table_name="sandboxes",
        postgresql_where=sa.text("status = 'active'"),
    )
    op.drop_table("sandboxes")

    op.drop_table("skus")
    op.drop_table("channels")
