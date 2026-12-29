"""Tests for RF promo calendar and 90-day deterministic RF seed dataset."""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from backend.app.config import Settings
from backend.app.db import build_async_engine, build_session_factory
from backend.app.domain.promo_calendar import (
    detect_promo_context,
    is_rf_promo_date,
    match_rf_promo,
)
from backend.app.models import (
    Anomaly,
    AnomalyAuditLog,
    CustomerReview,
    DailyOps,
    OpsEvent,
    WeeklySettlement,
)
from backend.app.seed.rf_dataset import (
    SEED_END_DATE,
    SEED_START_DATE,
    build_seed_dataset,
    seed_database,
)


def test_rf_promo_calendar_covers_canonical_dates() -> None:
    assert match_rf_promo(date(2026, 2, 22)) is not None
    assert match_rf_promo(date(2026, 2, 22)).code == "feb_23"  # type: ignore[union-attr]
    assert match_rf_promo(date(2026, 3, 7)) is not None
    assert match_rf_promo(date(2026, 3, 7)).code == "mar_08"  # type: ignore[union-attr]
    assert is_rf_promo_date(date(2026, 11, 11)) is True
    assert is_rf_promo_date(date(2026, 11, 27)) is True  # Black Friday 2026
    assert is_rf_promo_date(date(2026, 10, 14)) is False
    assert detect_promo_context([date(2026, 11, 11), date(2026, 11, 27)]) == "nov_11,black_friday"


def test_seed_dataset_90_days_strict_decimal_and_all_6_cases() -> None:
    ds = build_seed_dataset()
    ds_repeat = build_seed_dataset()
    assert ds.daily_ops == ds_repeat.daily_ops  # Strictly deterministic

    dates = {r["op_date"] for r in ds.daily_ops}
    assert min(dates) == SEED_START_DATE
    assert max(dates) == SEED_END_DATE
    assert len(dates) == 90

    # Zero float values in generated daily_ops or weekly_settlements
    for row in ds.daily_ops:
        for val in row.values():
            assert not isinstance(val, float)
    for row in ds.weekly_settlements:
        for val in row.values():
            assert not isinstance(val, float)

    # Case 1: Koledino phantom dimensions 2.0L -> 8.5L
    koledino_before = [
        r
        for r in ds.daily_ops
        if r["sku_code"] == "NT-HD-001"
        and r["warehouse_code"] == "koledino"
        and r["op_date"] < date(2026, 12, 18)
    ]
    koledino_after = [
        r
        for r in ds.daily_ops
        if r["sku_code"] == "NT-HD-001"
        and r["warehouse_code"] == "koledino"
        and r["op_date"] >= date(2026, 12, 18)
    ]
    assert all(r["measured_volume_l"] == Decimal("2.000") for r in koledino_before)
    assert all(r["measured_volume_l"] == Decimal("8.500") for r in koledino_after)

    # Case 2: Defective batch size L on closed weekly cohorts (>10 pp buyout drop)
    closed_l = [
        r
        for r in ds.weekly_settlements
        if r["sku_code"] == "NT-SW-002"
        and r["warehouse_code"] == "koledino"
        and r["size_code"] == "L"
        and r["is_cohort_closed"] is True
        and r["order_cohort_week"] >= date(2026, 11, 30)
    ]
    assert len(closed_l) >= 2
    assert all(r["settled_buyout_rate"] < Decimal("0.6000") for r in closed_l)

    # Case 3: Ozon auto-promo + localization collapse pushes net profit negative (breaks LMDI!)
    ozon_case = next(a for a in ds.anomalies if a["anomaly_kind"] == "auto_promo_loc_drop")
    assert ozon_case["estimated_impact_rub"] < Decimal("0.00")

    # Case 4: Zombie ads on OOS core sizes M/L
    zombie_rows = [
        r
        for r in ds.daily_ops
        if r["sku_code"] == "NT-TR-004"
        and r["warehouse_code"] == "kazan"
        and r["size_code"] in ("M", "L")
        and r["op_date"] >= date(2026, 12, 19)
    ]
    assert len(zombie_rows) == 18
    assert all(r["is_oos"] is True and r["ad_spend_rub"] > Decimal("0.00") for r in zombie_rows)

    # Case 5: B2B 1C below-COGS rows
    b2b_bad = [
        r
        for r in ds.daily_ops
        if r["channel_code"] == "b2b_1c"
        and r["sku_code"] == "NT-KN-005"
        and r["op_date"] >= date(2026, 12, 25)
    ]
    assert len(b2b_bad) == 3
    assert all(r["avg_price_rub"] < Decimal("1480.00") for r in b2b_bad)

    # Case 6: Honest Abstention on open buyout cohort lag
    abstained = [a for a in ds.anomalies if a["is_abstention"] is True]
    assert len(abstained) == 1
    assert abstained[0]["status"] == "abstained"
    assert abstained[0]["proposed_action"] == "insufficient_evidence"
    assert abstained[0]["estimated_impact_rub"] is None

    open_ts6 = [
        r
        for r in ds.weekly_settlements
        if r["sku_code"] == "NT-TS-006" and r["is_cohort_closed"] is False
    ]
    assert len(open_ts6) >= 3


@pytest.mark.skipif(
    os.getenv("RUN_LIVE_DB_TESTS") != "1",
    reason="Set RUN_LIVE_DB_TESTS=1 with running PostgreSQL 16 to verify live seed idempotency.",
)
async def test_live_seed_database_is_strictly_idempotent() -> None:
    engine = build_async_engine(Settings(app_env="test"))
    session_factory = build_session_factory(engine)
    try:
        async with session_factory() as session:
            first = await seed_database(session)
        async with session_factory() as session:
            second = await seed_database(session)

        assert first.daily_ops == second.daily_ops == 2700
        assert second.audit_logs_created == 0

        async with session_factory() as session:
            daily_count = await session.scalar(select(func.count()).select_from(DailyOps))
            daily_rev = await session.scalar(select(func.sum(DailyOps.orders_revenue_rub)))
            ws_count = await session.scalar(select(func.count()).select_from(WeeklySettlement))
            ev_count = await session.scalar(select(func.count()).select_from(OpsEvent))
            rev_count = await session.scalar(select(func.count()).select_from(CustomerReview))
            anom_count = await session.scalar(
                select(func.count()).select_from(Anomaly).where(Anomaly.sandbox_id.is_(None))
            )
            audit_count = await session.scalar(select(func.count()).select_from(AnomalyAuditLog))

        assert daily_count == 2700
        assert isinstance(daily_rev, Decimal) and daily_rev > Decimal("0.00")
        assert ws_count == first.weekly_settlements
        assert ev_count == first.ops_events
        assert rev_count == first.customer_reviews
        assert anom_count == 6
        assert audit_count == 6
    finally:
        await engine.dispose()
