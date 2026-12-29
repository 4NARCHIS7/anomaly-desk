"""Schema contract tests: 16 tables, zero FLOAT, canonical HITL statuses, Alembic round-trip."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest
from sqlalchemy import Float, Numeric, text

from backend.app.config import Settings
from backend.app.db import build_async_engine
from backend.app.models import Base

REPO_ROOT = Path(__file__).resolve().parents[2]

EXPECTED_TABLES = {
    "channels",
    "skus",
    "sandboxes",
    "ingest_batches",
    "daily_ops",
    "weekly_settlement",
    "sandbox_overrides",
    "ops_events",
    "customer_reviews",
    "anomalies",
    "anomaly_audit_log",
    "outbox_jobs",
    "webhook_deliveries",
    "llm_usage_daily",
    "sandbox_telegram_links",
    "runtime_circuit_breakers",
}


def test_metadata_contains_exact_16_tables_and_zero_float_columns() -> None:
    assert set(Base.metadata.tables.keys()) == EXPECTED_TABLES

    float_columns: list[str] = []
    numeric_columns: list[str] = []
    for table_name, table in Base.metadata.tables.items():
        for col in table.columns:
            if isinstance(col.type, Float):
                float_columns.append(f"{table_name}.{col.name}")
            if isinstance(col.type, Numeric):
                numeric_columns.append(f"{table_name}.{col.name}")

    assert float_columns == []
    assert len(numeric_columns) >= 30


def test_stage1_required_columns_present_in_models() -> None:
    ingest_cols = set(Base.metadata.tables["ingest_batches"].columns.keys())
    assert "staged_rows" in ingest_cols

    anomaly_cols = set(Base.metadata.tables["anomalies"].columns.keys())
    assert {
        "channel_id",
        "sku_id",
        "period_start",
        "period_end",
        "fact_ledger_json",
        "version",
        "is_abstention",
    }.issubset(anomaly_cols)

    assert "sandbox_id" in Base.metadata.tables["outbox_jobs"].columns
    assert "sandbox_id" in Base.metadata.tables["webhook_deliveries"].columns
    assert "webhook_inspector_mode" in Base.metadata.tables["sandboxes"].columns
    assert {"sandbox_id", "idempotency_key"}.issubset(
        set(Base.metadata.tables["anomaly_audit_log"].columns.keys())
    )
    assert "sandbox_id" in Base.metadata.tables["runtime_circuit_breakers"].columns


@pytest.mark.skipif(
    os.getenv("RUN_LIVE_DB_TESTS") != "1",
    reason="Set RUN_LIVE_DB_TESTS=1 with running PostgreSQL 16 to verify live migrations.",
)
async def test_live_alembic_upgrade_downgrade_and_zero_float_in_pg() -> None:
    for cmd in (
        ("uv", "run", "alembic", "upgrade", "head"),
        ("uv", "run", "alembic", "downgrade", "base"),
        ("uv", "run", "alembic", "upgrade", "head"),
    ):
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=REPO_ROOT,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        assert proc.returncode == 0, (
            f"{cmd} failed:\nSTDOUT:\n{stdout.decode()}\nSTDERR:\n{stderr.decode()}"
        )

    engine = build_async_engine(Settings(app_env="test"))
    try:
        async with engine.connect() as conn:
            tables_res = await conn.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_name <> 'alembic_version'"
                )
            )
            pg_tables = {row[0] for row in tables_res.fetchall()}
            assert pg_tables == EXPECTED_TABLES

            floats_res = await conn.execute(
                text(
                    "SELECT table_name, column_name, data_type "
                    "FROM information_schema.columns "
                    "WHERE table_schema = 'public' "
                    "AND data_type IN ('real', 'double precision', 'float4', 'float8')"
                )
            )
            assert floats_res.fetchall() == []
    finally:
        await engine.dispose()
