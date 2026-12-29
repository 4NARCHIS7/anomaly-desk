"""Unit tests for Additive P&L Waterfall, 3-factor Shapley, and Robust MAD/DOW detector."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from backend.app.analytics.decimal_utils import ZERO, format_ru
from backend.app.analytics.mad_dow import (
    DailyPoint,
    MadDowConfig,
    evaluate_point_mad_dow,
    scan_series_mad_dow,
)
from backend.app.analytics.shapley import RevenuePeriodInput, compute_shapley_revenue
from backend.app.analytics.waterfall import (
    PnlRow,
    compute_pnl_waterfall,
    pnl_row_from_mapping,
)
from backend.app.domain.promo_calendar import match_rf_promo
from backend.app.seed.rf_dataset import build_seed_dataset


def test_format_ru_exact_formatting() -> None:
    assert format_ru(Decimal("-184210.00"), "rub") == "\u2212184\u00a0210,00\u00a0₽"
    assert format_ru(Decimal("3.25"), "pct", signed=True) == "+325,0%"
    assert format_ru(Decimal("-0.2400"), "pp") == "\u221224,0\u00a0п.п."
    assert format_ru(Decimal("8.500"), "liters") == "8,50\u00a0л"
    assert format_ru(Decimal("0.00"), "rub") == "0,00\u00a0₽"


def test_waterfall_reconciles_on_negative_margin_ozon_scenario() -> None:
    """Scenario #3 (Ozon Khorugvino NT-JK-003): profit flips negative, waterfall balances 0.00."""
    dataset = build_seed_dataset()
    ozon_rows = [
        r
        for r in dataset.daily_ops
        if r["channel_code"] == "ozon"
        and r["sku_code"] == "NT-JK-003"
        and r["warehouse_code"] == "ozon_khorugvino"
    ]
    baseline = [
        pnl_row_from_mapping(r)
        for r in ozon_rows
        if date(2026, 12, 4) <= r["op_date"] <= date(2026, 12, 15)
    ]
    current = [
        pnl_row_from_mapping(r)
        for r in ozon_rows
        if date(2026, 12, 16) <= r["op_date"] <= date(2026, 12, 27)
    ]

    wf = compute_pnl_waterfall(baseline, current, group_by="channel_sku_warehouse")

    assert wf.baseline.net_profit_rub > ZERO
    assert wf.current.net_profit_rub < ZERO  # Negative margin: LMDI would blow up!
    assert wf.current.net_margin_pct is not None and wf.current.net_margin_pct < ZERO
    assert wf.reconciliation_residual_rub == ZERO
    assert wf.slices_residual_rub == ZERO
    assert sum((c.delta_rub for c in wf.components), ZERO) == wf.delta_net_profit_rub
    assert sum((s.delta_profit_rub for s in wf.slices), ZERO) == wf.delta_net_profit_rub
    # Logistics surcharge must be a major negative impact on profit
    comp_by_name = {c.name: c.delta_rub for c in wf.components}
    assert comp_by_name["logistics"] < ZERO


@pytest.mark.parametrize("group_by", ["channel", "sku", "warehouse", "channel_sku_warehouse"])
def test_waterfall_reconciles_across_all_groupings_and_empty_slices(
    group_by: str,
) -> None:
    base = [
        PnlRow(
            channel_code="wb",
            sku_code="NT-HD-001",
            warehouse_code="koledino",
            orders_count=10,
            buyouts_est_count=8,
            orders_revenue_rub=Decimal("30000.00"),
            net_sales_rub=Decimal("24000.00"),
            cogs_rub=Decimal("9200.00"),
            logistics_rub=Decimal("1280.00"),
            storage_rub=Decimal("32.00"),
            commission_rub=Decimal("5160.00"),
            fines_rub=Decimal("0.00"),
            ad_spend_rub=Decimal("2550.00"),
            tax_est_rub=Decimal("2640.00"),
        ),
        # Slice present ONLY in baseline
        PnlRow(
            channel_code="b2b_1c",
            sku_code="NT-KN-005",
            warehouse_code="b2b_main_1c",
            orders_count=5,
            buyouts_est_count=5,
            orders_revenue_rub=Decimal("11000.00"),
            net_sales_rub=Decimal("11000.00"),
            cogs_rub=Decimal("7400.00"),
            logistics_rub=Decimal("210.00"),
            storage_rub=Decimal("22.00"),
            commission_rub=Decimal("0.00"),
            fines_rub=Decimal("0.00"),
            ad_spend_rub=Decimal("0.00"),
            tax_est_rub=Decimal("600.00"),
        ),
    ]
    cur = [
        # Zero revenue with active ad spend (zombie ads!)
        PnlRow(
            channel_code="wb",
            sku_code="NT-HD-001",
            warehouse_code="koledino",
            orders_count=0,
            buyouts_est_count=0,
            orders_revenue_rub=Decimal("0.00"),
            net_sales_rub=Decimal("0.00"),
            cogs_rub=Decimal("0.00"),
            logistics_rub=Decimal("50.00"),
            storage_rub=Decimal("196.00"),
            commission_rub=Decimal("0.00"),
            fines_rub=Decimal("850.00"),
            ad_spend_rub=Decimal("3850.00"),
            tax_est_rub=Decimal("0.00"),
        ),
        # New slice present ONLY in current
        PnlRow(
            channel_code="ozon",
            sku_code="NT-JK-003",
            warehouse_code="ozon_khorugvino",
            orders_count=4,
            buyouts_est_count=3,
            orders_revenue_rub=Decimal("14000.00"),
            net_sales_rub=Decimal("10500.00"),
            cogs_rub=Decimal("5850.00"),
            logistics_rub=Decimal("1710.00"),
            storage_rub=Decimal("42.00"),
            commission_rub=Decimal("2310.00"),
            fines_rub=Decimal("0.00"),
            ad_spend_rub=Decimal("2030.00"),
            tax_est_rub=Decimal("1155.00"),
        ),
    ]

    wf = compute_pnl_waterfall(base, cur, group_by=group_by)  # type: ignore[arg-type]
    assert wf.reconciliation_residual_rub == ZERO
    assert wf.slices_residual_rub == ZERO
    assert sum((c.delta_rub for c in wf.components), ZERO) == wf.delta_net_profit_rub
    assert sum((s.delta_profit_rub for s in wf.slices), ZERO) == wf.delta_net_profit_rub
    # Worst profit drop is sorted first
    deltas = [s.delta_profit_rub for s in wf.slices]
    assert deltas == sorted(deltas)


def test_shapley_exact_balance_symmetry_and_zero_safety() -> None:
    base = RevenuePeriodInput(
        orders_count=100,
        buyouts_est_count=80,
        orders_revenue_rub=Decimal("300000.00"),
        net_sales_rub=Decimal("240000.00"),
    )
    cur = RevenuePeriodInput(
        orders_count=123,
        buyouts_est_count=67,
        orders_revenue_rub=Decimal("321111.00"),
        net_sales_rub=Decimal("174921.21"),
    )

    fwd = compute_shapley_revenue(base, cur)
    rev = compute_shapley_revenue(cur, base)

    assert fwd.reconciliation_residual_rub == ZERO
    assert fwd.phi_orders_rub + fwd.phi_aov_rub + fwd.phi_buyout_rub == fwd.delta_model_rub
    assert rev.reconciliation_residual_rub == ZERO
    # Exact antisymmetry when swapping periods
    assert fwd.phi_orders_rub == -rev.phi_orders_rub
    assert fwd.phi_aov_rub == -rev.phi_aov_rub
    assert fwd.phi_buyout_rub == -rev.phi_buyout_rub

    # Zero baseline orders -> no ZeroDivisionError, exact sum
    zero_in = RevenuePeriodInput(
        orders_count=0,
        buyouts_est_count=0,
        orders_revenue_rub=ZERO,
        net_sales_rub=ZERO,
    )
    from_zero = compute_shapley_revenue(zero_in, cur)
    assert from_zero.reconciliation_residual_rub == ZERO
    assert (
        from_zero.phi_orders_rub + from_zero.phi_aov_rub + from_zero.phi_buyout_rub
        == from_zero.delta_model_rub
    )

    both_zero = compute_shapley_revenue(zero_in, zero_in)
    assert both_zero.dominant_driver == "none"
    assert both_zero.delta_model_rub == ZERO


def test_shapley_single_factor_isolation_and_seed_defective_batch() -> None:
    # Only buyout rate changes -> phi_orders == 0 and phi_aov == 0
    b = RevenuePeriodInput(100, 80, Decimal("250000.00"), Decimal("200000.00"))
    c = RevenuePeriodInput(100, 55, Decimal("250000.00"), Decimal("137500.00"))
    res = compute_shapley_revenue(b, c)
    assert res.phi_orders_rub == ZERO
    assert res.phi_aov_rub == ZERO
    assert res.phi_buyout_rub == Decimal("-62500.00")
    assert res.dominant_driver == "buyout_rate"

    # Real Seed Scenario #2: NT-SW-002 WB Koledino size L
    dataset = build_seed_dataset()
    rows = [
        pnl_row_from_mapping(r)
        for r in dataset.daily_ops
        if r["channel_code"] == "wb"
        and r["sku_code"] == "NT-SW-002"
        and r["warehouse_code"] == "koledino"
        and r["size_code"] == "L"
    ]
    base_rows = rows[:28]
    cur_rows = [
        pnl_row_from_mapping(r)
        for r in dataset.daily_ops
        if r["channel_code"] == "wb"
        and r["sku_code"] == "NT-SW-002"
        and r["warehouse_code"] == "koledino"
        and r["size_code"] == "L"
        and r["op_date"] >= date(2026, 11, 30)
    ]
    sh = compute_shapley_revenue(
        RevenuePeriodInput.from_pnl_rows(base_rows),
        RevenuePeriodInput.from_pnl_rows(cur_rows),
    )
    assert sh.reconciliation_residual_rub == ZERO
    assert sh.phi_buyout_rub < ZERO
    assert sh.dominant_driver == "buyout_rate"


def test_mad_dow_handles_mad_zero_iqr_floor_oos_and_insufficient_history() -> None:
    # 1. Insufficient history (<4 DOW, <14 pooled)
    short_hist = [
        DailyPoint(date(2026, 10, 5), Decimal("1000.00")),
        DailyPoint(date(2026, 10, 12), Decimal("1010.00")),
    ]
    res_short = evaluate_point_mad_dow(
        short_hist,
        DailyPoint(date(2026, 10, 19), Decimal("5000.00")),
        metric="net_profit",
    )
    assert res_short.status == "insufficient_history"
    assert res_short.is_anomaly is False

    # 2. MAD == 0 with non-zero IQR -> iqr_fallback (no ZeroDivisionError!)
    # 7 Mondays: [100,100,100,100,100,400,500] -> median=100, |dev|=[0,0,0,0,0,300,400] -> MAD=0
    # Q1 = 100, Q3 = 250 -> IQR = 150 -> iqr_scale = 111.19 > floor(50.00 for avg_price_rub)
    mondays = [date(2026, 9, 7) + timedelta(weeks=i) for i in range(7)]
    iqr_vals = [
        Decimal("100.00"),
        Decimal("100.00"),
        Decimal("100.00"),
        Decimal("100.00"),
        Decimal("100.00"),
        Decimal("400.00"),
        Decimal("500.00"),
    ]
    iqr_hist = [DailyPoint(d, v) for d, v in zip(mondays, iqr_vals, strict=True)]
    res_iqr = evaluate_point_mad_dow(
        iqr_hist,
        DailyPoint(mondays[-1] + timedelta(weeks=1), Decimal("120.00")),
        metric="avg_price_rub",
    )
    assert res_iqr.raw_mad == ZERO
    assert res_iqr.scale_source == "iqr_fallback"
    assert res_iqr.is_anomaly is False

    # 3. MAD == 0 and IQR == 0 (constant series) -> floor protects small jitter, flags real jump
    const_hist = [DailyPoint(d, Decimal("118.00")) for d in mondays]
    res_jitter = evaluate_point_mad_dow(
        const_hist,
        DailyPoint(mondays[-1] + timedelta(weeks=1), Decimal("125.00")),
        metric="logistics_per_unit",
    )
    assert res_jitter.scale_source == "floor"
    assert res_jitter.is_anomaly is False

    res_spike = evaluate_point_mad_dow(
        const_hist,
        DailyPoint(mondays[-1] + timedelta(weeks=1), Decimal("398.00")),
        metric="logistics_per_unit",
    )
    assert res_spike.scale_source == "floor"
    assert res_spike.is_anomaly is True
    assert res_spike.direction == "up"

    # 4. OOS rows excluded from baseline AND skipped on target
    oos_polluted = [
        *const_hist,
        DailyPoint(date(2026, 10, 26), Decimal("0.00"), is_oos=True),
        DailyPoint(date(2026, 11, 2), Decimal("0.00"), is_oos=True),
    ]
    res_target_oos = evaluate_point_mad_dow(
        oos_polluted,
        DailyPoint(date(2026, 11, 16), Decimal("0.00"), is_oos=True),
        metric="logistics_per_unit",
    )
    assert res_target_oos.status == "oos_skipped"
    assert res_target_oos.is_anomaly is False

    res_after_oos = evaluate_point_mad_dow(
        oos_polluted,
        DailyPoint(date(2026, 11, 16), Decimal("119.00"), is_oos=False),
        metric="logistics_per_unit",
    )
    assert res_after_oos.baseline_median == Decimal("118.0000")
    assert res_after_oos.is_anomaly is False


def test_mad_dow_zero_false_positives_on_seed_weekends_11_11_and_black_friday() -> None:
    """Zero FP on normal weekends, 11.11, and Black Friday across healthy control series."""
    dataset = build_seed_dataset()
    # Check all series across the pre-anomaly window (includes 8+ weekends, 11.11, Black Friday)
    # Plus all series before Nov 30 (before any planted anomaly starts)
    by_series: dict[tuple[str, str, str, str], list[dict[str, object]]] = {}
    for row in dataset.daily_ops:
        key = (
            str(row["channel_code"]),
            str(row["sku_code"]),
            str(row["size_code"]),
            str(row["warehouse_code"]),
        )
        by_series.setdefault(key, []).append(row)

    cfg = MadDowConfig()
    promo_expected_hits = 0
    false_positives: list[tuple[tuple[str, str, str, str], str, date, Decimal | None]] = []

    for series_key, rows in by_series.items():
        # Evaluate all days up to 2026-11-29 (covers 8+ normal weekends, 11.11, and Black Friday!)
        pre_anomaly_rows = [r for r in rows if r["op_date"] <= date(2026, 11, 29)]  # type: ignore[operator]
        for metric in ("orders_count", "net_profit", "avg_price_rub"):
            points: list[DailyPoint] = []
            for r in pre_anomaly_rows:
                if metric == "net_profit":
                    val = (
                        Decimal(str(r["net_sales_rub"]))
                        - Decimal(str(r["cogs_rub"]))
                        - Decimal(str(r["logistics_rub"]))
                        - Decimal(str(r["storage_rub"]))
                        - Decimal(str(r["commission_rub"]))
                        - Decimal(str(r["fines_rub"]))
                        - Decimal(str(r["ad_spend_rub"]))
                        - Decimal(str(r["tax_est_rub"]))
                    )
                else:
                    val = Decimal(str(r[metric]))
                points.append(
                    DailyPoint(
                        op_date=r["op_date"],  # type: ignore[arg-type]
                        value=val,
                        is_oos=bool(r["is_oos"]),
                    )
                )
            evals = scan_series_mad_dow(points, metric=metric, config=cfg)
            for ev in evals:
                if ev.is_promo_expected:
                    promo_expected_hits += 1
                if ev.is_anomaly:
                    false_positives.append((series_key, metric, ev.op_date, ev.robust_z))

    assert promo_expected_hits > 0, "Expected 11.11 / Black Friday promo spikes to be recognized"
    assert false_positives == [], f"Unexpected FP on weekends/promos: {false_positives}"

    # Verify a real negative-margin crash ON 11.11 is STILL caught (not blindly suppressed!)
    nov_11 = date(2026, 11, 11)
    assert match_rf_promo(nov_11) is not None
    wednesdays = [nov_11 - timedelta(weeks=i) for i in range(6, 0, -1)]
    normal_profit = [DailyPoint(d, Decimal("12000.00")) for d in wednesdays]
    crash_eval = evaluate_point_mad_dow(
        normal_profit,
        DailyPoint(nov_11, Decimal("-8500.00")),
        metric="net_profit",
    )
    assert crash_eval.is_anomaly is True
    assert crash_eval.is_promo_expected is False


def test_mad_dow_detects_real_seed_anomalies() -> None:
    """Ensure MAD/DOW catches genuine planted anomalies while keeping 0 FP on healthy controls."""
    dataset = build_seed_dataset()
    # Scenario #1: WB Koledino NT-HD-001 size M logistics_per_unit surge on Dec 18
    kol_pts = [
        DailyPoint(
            op_date=r["op_date"],
            value=Decimal(str(r["logistics_rub"])) / Decimal(int(r["orders_count"])),
            is_oos=bool(r["is_oos"]),
        )
        for r in dataset.daily_ops
        if r["channel_code"] == "wb"
        and r["sku_code"] == "NT-HD-001"
        and r["warehouse_code"] == "koledino"
        and r["size_code"] == "M"
        and int(r["orders_count"]) > 0
    ]
    kol_evals = scan_series_mad_dow(kol_pts, metric="logistics_per_unit")
    anomalous_dates = [e.op_date for e in kol_evals if e.is_anomaly]
    assert date(2026, 12, 18) in anomalous_dates

    # Scenario #3: Ozon Khorugvino NT-JK-003 size M net_profit plunge on Dec 16
    oz_pts = [
        DailyPoint(
            op_date=r["op_date"],
            value=pnl_row_from_mapping(r).net_profit_rub,
            is_oos=bool(r["is_oos"]),
        )
        for r in dataset.daily_ops
        if r["channel_code"] == "ozon"
        and r["sku_code"] == "NT-JK-003"
        and r["warehouse_code"] == "ozon_khorugvino"
        and r["size_code"] == "M"
    ]
    oz_evals = scan_series_mad_dow(oz_pts, metric="net_profit")
    assert date(2026, 12, 16) in [e.op_date for e in oz_evals if e.is_anomaly]

    # Scenario #5: B2B 1C NT-KN-005 avg_price_rub crash below COGS on Dec 25
    b2b_pts = [
        DailyPoint(
            op_date=r["op_date"],
            value=Decimal(str(r["avg_price_rub"])),
            is_oos=bool(r["is_oos"]),
        )
        for r in dataset.daily_ops
        if r["channel_code"] == "b2b_1c" and r["sku_code"] == "NT-KN-005"
    ]
    b2b_evals = scan_series_mad_dow(b2b_pts, metric="avg_price_rub")
    assert date(2026, 12, 25) in [e.op_date for e in b2b_evals if e.is_anomaly]
