"""Add llm_usage_daily table for atomic USD budget capping (NUMERIC(10,6), zero FLOAT).

Revision ID: 0002_llm_usage_daily
Revises: 0001_initial_schema
Create Date: 2026-12-29 10:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_llm_usage_daily"
down_revision: str | Sequence[str] | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "llm_usage_daily",
        sa.Column("usage_date", sa.Date(), nullable=False),
        sa.Column("request_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("input_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("output_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "spent_usd",
            sa.Numeric(precision=10, scale=6),
            server_default="0.000000",
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "request_count >= 0",
            name=op.f("ck_llm_usage_daily_request_count_nonneg"),
        ),
        sa.CheckConstraint(
            "input_tokens >= 0",
            name=op.f("ck_llm_usage_daily_input_tokens_nonneg"),
        ),
        sa.CheckConstraint(
            "output_tokens >= 0",
            name=op.f("ck_llm_usage_daily_output_tokens_nonneg"),
        ),
        sa.CheckConstraint(
            "spent_usd >= 0",
            name=op.f("ck_llm_usage_daily_spent_usd_nonneg"),
        ),
        sa.PrimaryKeyConstraint("usage_date", name=op.f("pk_llm_usage_daily")),
    )


def downgrade() -> None:
    op.drop_table("llm_usage_daily")
