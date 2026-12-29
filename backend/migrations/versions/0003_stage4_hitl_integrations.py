"""Add Stage 4 HITL idempotency, sandbox inspector mode, Telegram links, and runtime CB table.

Revision ID: 0003_stage4_hitl_integrations
Revises: 0002_llm_usage_daily
Create Date: 2026-12-29 12:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_stage4_hitl_integrations"
down_revision: str | Sequence[str] | None = "0002_llm_usage_daily"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. sandboxes.webhook_inspector_mode (per-sandbox failure simulation toggle)
    op.add_column(
        "sandboxes",
        sa.Column(
            "webhook_inspector_mode",
            sa.String(length=20),
            server_default="normal",
            nullable=False,
        ),
    )
    op.create_check_constraint(
        op.f("ck_sandboxes_webhook_inspector_mode_enum"),
        "sandboxes",
        "webhook_inspector_mode IN ('normal', 'fail_500', 'timeout')",
    )

    # 2. anomaly_audit_log.sandbox_id + idempotency_key + scoped partial unique index
    op.add_column(
        "anomaly_audit_log",
        sa.Column("sandbox_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "anomaly_audit_log",
        sa.Column("idempotency_key", sa.String(length=160), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_anomaly_audit_log_sandbox_id_sandboxes"),
        "anomaly_audit_log",
        "sandboxes",
        ["sandbox_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_anomaly_audit_log_sandbox_id",
        "anomaly_audit_log",
        ["sandbox_id"],
        unique=False,
    )
    op.create_index(
        "uq_anomaly_audit_log_sandbox_idem",
        "anomaly_audit_log",
        ["sandbox_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
        postgresql_nulls_not_distinct=True,
    )

    # 3. sandbox_telegram_links (1:1 personal Telegram deep-link mapping)
    op.create_table(
        "sandbox_telegram_links",
        sa.Column("sandbox_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("link_token_hash", sa.String(length=64), nullable=False),
        sa.Column("telegram_chat_id", sa.BigInteger(), nullable=True),
        sa.Column("telegram_username", sa.String(length=64), nullable=True),
        sa.Column("linked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["sandbox_id"],
            ["sandboxes.id"],
            name=op.f("fk_sandbox_telegram_links_sandbox_id_sandboxes"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("sandbox_id", name=op.f("pk_sandbox_telegram_links")),
        sa.UniqueConstraint(
            "link_token_hash",
            name=op.f("uq_sandbox_telegram_links_link_token_hash"),
        ),
        sa.UniqueConstraint(
            "telegram_chat_id",
            name=op.f("uq_sandbox_telegram_links_telegram_chat_id"),
        ),
    )

    # 4. runtime_circuit_breakers (cross-process CB state + worker heartbeat, per-sandbox GC)
    op.create_table(
        "runtime_circuit_breakers",
        sa.Column("target_key", sa.String(length=128), nullable=False),
        sa.Column("sandbox_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("state", sa.String(length=16), server_default="closed", nullable=False),
        sa.Column(
            "consecutive_failures",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column("opened_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "half_open_probe_in_flight",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("worker_id", sa.String(length=64), nullable=True),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "state IN ('closed', 'open', 'half_open')",
            name=op.f("ck_runtime_circuit_breakers_state_enum"),
        ),
        sa.CheckConstraint(
            "consecutive_failures >= 0",
            name=op.f("ck_runtime_circuit_breakers_consecutive_failures_nonneg"),
        ),
        sa.ForeignKeyConstraint(
            ["sandbox_id"],
            ["sandboxes.id"],
            name=op.f("fk_runtime_circuit_breakers_sandbox_id_sandboxes"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("target_key", name=op.f("pk_runtime_circuit_breakers")),
    )
    op.create_index(
        "ix_runtime_circuit_breakers_sandbox_id",
        "runtime_circuit_breakers",
        ["sandbox_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_runtime_circuit_breakers_sandbox_id", table_name="runtime_circuit_breakers")
    op.drop_table("runtime_circuit_breakers")
    op.drop_table("sandbox_telegram_links")
    op.drop_index("uq_anomaly_audit_log_sandbox_idem", table_name="anomaly_audit_log")
    op.drop_index("ix_anomaly_audit_log_sandbox_id", table_name="anomaly_audit_log")
    op.drop_constraint(
        op.f("fk_anomaly_audit_log_sandbox_id_sandboxes"),
        "anomaly_audit_log",
        type_="foreignkey",
    )
    op.drop_column("anomaly_audit_log", "idempotency_key")
    op.drop_column("anomaly_audit_log", "sandbox_id")
    op.drop_constraint(
        op.f("ck_sandboxes_webhook_inspector_mode_enum"),
        "sandboxes",
        type_="check",
    )
    op.drop_column("sandboxes", "webhook_inspector_mode")
