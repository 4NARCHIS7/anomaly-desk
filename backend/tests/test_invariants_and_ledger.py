"""Unit tests for 6 RF invariants (INV-1..INV-6), Abstention, and FactLedger SHA-256 stability."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from backend.app.analytics.audit import PeriodAuditResult, determine_accounting_badge
from backend.app.analytics.decimal_utils import ZERO
from backend.app.analytics.fact_ledger import build_evidence_packet
from backend.app.analytics.invariants import (
    ChannelMeta,
    OpsRecord,
    SettlementRecord,
    SkuMeta,
    detect_rf_invariants,
    evaluate_inv1_margin_breach,
    evaluate_inv2_dimensions_or_logistics,
    evaluate_inv3_zombie_ads_oos,
    evaluate_inv4_buyout_cohort_drop,
    evaluate_inv5_price_below_cogs,
    evaluate_inv6_margin_drift_4w,
    ops_record_from_mapping,
)
from backend.app.analytics.shapley import RevenuePeriodInput, compute_shapley_revenue
from backend.app.analytics.waterfall import compute_pnl_waterfall
from backend.app.domain.enums import AnomalyKind, AnomalyStatus, ProposedAction
from backend.app.seed.rf_dataset import build_seed_dataset


def _seed_inputs() -> tuple[
    list[OpsRecord],
    list[SettlementRecord],
    dict[str, ChannelMeta],
    dict[str, SkuMeta],
]:
    ds = build_seed_dataset()
    channels = {
        c["code"]: ChannelMeta(
            channel_id=idx + 1,
            channel_code=str(c["code"]),
            name=str(c["name"]),
            settlement_lag_days=int(c["settlement_lag_days"]),
        )
        for idx, c in enumerate(ds.channels)
    }
    skus = {
        s["sku_code"]: SkuMeta(
            sku_id=idx + 1,
            sku_code=str(s["sku_code"]),
            title=str(s["title"]),
            cogs_rub=Decimal(str(s["cogs_rub"])),
            declared_volume_l=Decimal(str(s["declared_volume_l"])),
            core_sizes=tuple(str(sz) for sz in s["core_sizes"]),
        )
        for idx, s in enumerate(ds.skus)
    }
    ops = [ops_record_from_mapping(r) for r in ds.daily_ops]
    settlements = [
        SettlementRecord(
            order_cohort_week=w["order_cohort_week"],
            settlement_date=w["settlement_date"],
            channel_code=str(w["channel_code"]),
            sku_code=str(w["sku_code"]),
            size_code=str(w["size_code"]),
            warehouse_code=str(w["warehouse_code"]),
            is_cohort_closed=bool(w["is_cohort_closed"]),
            ordered_units=int(w["ordered_units"]),
            settled_buyout_units=int(w["settled_buyout_units"]),
            settled_return_units=int(w["settled_return_units"]),
            settled_buyout_rate=(
                Decimal(str(w["settled_buyout_rate"]))
                if w["settled_buyout_rate"] is not None
                else None
            ),
            settled_sales_rub=Decimal(str(w["settled_sales_rub"])),
            settled_payout_rub=Decimal(str(w["settled_payout_rub"])),
        )
        for w in ds.weekly_settlements
    ]
    return ops, settlements, channels, skus


def test_each_rf_invariant_fires_on_planted_seed_scenarios() -> None:
    """Verify INV-1..INV-6 individually catch all 5 planted RF anomalies without cross-leak."""
    ops, settlements, _channels, skus = _seed_inputs()

    inv1 = evaluate_inv1_margin_breach(ops, skus)
    assert any(
        f.channel_code == "ozon"
        and f.sku_code == "NT-JK-003"
        and f.warehouse_code == "ozon_khorugvino"
        and f.estimated_impact_rub is not None
        and f.estimated_impact_rub < ZERO
        for f in inv1
    )

    inv2 = evaluate_inv2_dimensions_or_logistics(ops, skus)
    koledino = [
        f
        for f in inv2
        if f.channel_code == "wb" and f.sku_code == "NT-HD-001" and f.warehouse_code == "koledino"
    ]
    assert len(koledino) == 1
    assert koledino[0].anomaly_kind == AnomalyKind.PHANTOM_DIMENSIONS
    assert koledino[0].metrics["declared_volume_l"] == Decimal("2.000")
    assert koledino[0].metrics["measured_volume_l"] == Decimal("8.500")
    assert koledino[0].metrics["volume_delta_pct"] == Decimal("3.2500")

    inv3 = evaluate_inv3_zombie_ads_oos(ops, skus)
    assert len(inv3) == 1
    assert inv3[0].sku_code == "NT-TR-004"
    assert inv3[0].warehouse_code == "kazan"
    assert inv3[0].proposed_action == ProposedAction.PAUSE_ADS_OR_CAP_BID
    assert inv3[0].estimated_impact_rub is not None and inv3[0].estimated_impact_rub < ZERO

    inv4 = evaluate_inv4_buyout_cohort_drop(settlements, ops)
    assert len(inv4) == 1
    assert inv4[0].sku_code == "NT-SW-002"
    assert inv4[0].size_code == "L"
    assert inv4[0].warehouse_code == "koledino"
    assert inv4[0].metrics["buyout_drop_pp"] < Decimal("-0.1000")
    # Crucially: open cohort NT-TS-006 must NEVER trigger INV-4!
    assert all(f.sku_code != "NT-TS-006" for f in inv4)

    inv5 = evaluate_inv5_price_below_cogs(ops, skus)
    assert len(inv5) == 1
    assert inv5[0].channel_code == "b2b_1c"
    assert inv5[0].sku_code == "NT-KN-005"
    assert inv5[0].metrics["min_avg_price_rub"] == Decimal("1190.00")
    assert inv5[0].metrics["sku_cogs_rub"] == Decimal("1480.00")

    inv6 = evaluate_inv6_margin_drift_4w(ops, skus)
    assert any(
        f.channel_code == "b2b_1c"
        and f.sku_code == "NT-KN-005"
        and f.metrics["margin_drift_4w_pp"] < Decimal("-0.0300")
        for f in inv6
    )


def test_consolidated_detection_finds_all_5_anomalies_and_abstention() -> None:
    ops, settlements, channels, skus = _seed_inputs()
    findings = detect_rf_invariants(ops, settlements, channels, skus, consolidate=True)

    real_anomalies = [f for f in findings if not f.is_abstention]
    abstentions = [f for f in findings if f.is_abstention]

    real_sigs = {
        (f.channel_code, f.sku_code, f.warehouse_code, f.anomaly_kind) for f in real_anomalies
    }
    expected_5 = {
        ("wb", "NT-HD-001", "koledino", AnomalyKind.PHANTOM_DIMENSIONS),
        ("wb", "NT-SW-002", "koledino", AnomalyKind.DEFECTIVE_SIZE_BATCH),
        ("ozon", "NT-JK-003", "ozon_khorugvino", AnomalyKind.AUTO_PROMO_LOC_DROP),
        ("wb", "NT-TR-004", "kazan", AnomalyKind.ZOMBIE_ADS_OOS),
        ("b2b_1c", "NT-KN-005", "b2b_main_1c", AnomalyKind.B2B_PRICE_ERROR),
    }
    assert real_sigs == expected_5

    # Honest abstention must detect NT-TS-006 open cohort lag with status=abstained
    ts_abstain = [f for f in abstentions if f.sku_code == "NT-TS-006"]
    assert len(ts_abstain) == 1
    assert ts_abstain[0].status == AnomalyStatus.ABSTAINED
    assert ts_abstain[0].proposed_action == ProposedAction.INSUFFICIENT_EVIDENCE
    assert ts_abstain[0].estimated_impact_rub is None


def test_fact_ledger_evidence_packet_is_deterministic_and_sha256_stable() -> None:
    ops, _, _, _ = _seed_inputs()
    kol = [
        r.to_pnl_row()
        for r in ops
        if r.channel_code == "wb" and r.sku_code == "NT-HD-001" and r.warehouse_code == "koledino"
    ]
    base_pnl = [
        r.to_pnl_row()
        for r in ops
        if r.channel_code == "wb"
        and r.sku_code == "NT-HD-001"
        and r.warehouse_code == "koledino"
        and date(2026, 12, 8) <= r.op_date <= date(2026, 12, 17)
    ]
    cur_pnl = [
        r.to_pnl_row()
        for r in ops
        if r.channel_code == "wb"
        and r.sku_code == "NT-HD-001"
        and r.warehouse_code == "koledino"
        and date(2026, 12, 18) <= r.op_date <= date(2026, 12, 27)
    ]
    assert len(kol) > 0
    wf = compute_pnl_waterfall(base_pnl, cur_pnl, group_by="channel_sku_warehouse")
    sh = compute_shapley_revenue(
        RevenuePeriodInput.from_pnl_rows(base_pnl),
        RevenuePeriodInput.from_pnl_rows(cur_pnl),
    )
    audit = PeriodAuditResult(
        start_date=date(2026, 12, 18),
        end_date=date(2026, 12, 27),
        channel_code="wb",
        sandbox_id=None,
        expected_days=10,
        present_days=10,
        completeness_pct=Decimal("1.0000"),
        missing_dates=(),
        total_rows=40,
        overridden_rows_count=0,
        duplicate_grains=0,
        negative_or_invalid_rows=0,
        oos_rows=0,
        oos_share_pct=Decimal("0.0000"),
        total_cohorts=8,
        open_cohorts=8,
        open_cohort_share_pct=Decimal("1.0000"),
        promo_days_in_window=(),
        promo_codes=(),
        accounting_badge=determine_accounting_badge(8, 8, Decimal("1.0000")),
        audit_status="warning",
        issues_ru=("Открытые когорты выкупа",),
    )
    reviews = [
        {
            "id": 102,
            "external_ref": "WB-REV-2",
            "review_date": date(2026, 12, 20),
            "rating": 5,
            "ticket_kind": "review",
            "size_code": "M",
            "text_ru": "Второй отзыв",
        },
        {
            "id": 101,
            "external_ref": "WB-REV-1",
            "review_date": date(2026, 12, 19),
            "rating": 5,
            "ticket_kind": "review",
            "size_code": "L",
            "text_ru": "Первый отзыв",
        },
    ]
    events = [
        {
            "event_date": date(2026, 12, 18),
            "event_type": "dimension_remeasure",
            "actor": "wb_warehouse_gate",
            "summary_ru": "Автоперемер Коледино 2.0 л → 8.5 л",
            "old_value_json": {"volume_l": "2.000"},
            "new_value_json": {"volume_l": "8.500"},
        }
    ]
    extra = {
        "declared_volume_l": Decimal("2.000"),
        "measured_volume_l": Decimal("8.500"),
        "volume_delta_pct": Decimal("3.2500"),
        "row_count": 40,
    }

    pkt1 = build_evidence_packet(
        incident_key="base:koledino_phantom_dims:2026-12-18",
        sandbox_id=None,
        period_start=date(2026, 12, 18),
        period_end=date(2026, 12, 27),
        baseline_start=date(2026, 12, 8),
        baseline_end=date(2026, 12, 17),
        channel_code="wb",
        sku_code="NT-HD-001",
        size_code=None,
        warehouse_code="koledino",
        invariant_code="INV-2",
        is_abstention=False,
        estimated_impact_rub=Decimal("-200000.00"),
        waterfall=wf,
        shapley=sh,
        audit=audit,
        extra_metrics=extra,
        reviews=reviews,
        ops_events=events,
    )
    # Reversed review input order MUST yield identical SHA-256 hash & Q1..Q2 ordering
    pkt2 = build_evidence_packet(
        incident_key="base:koledino_phantom_dims:2026-12-18",
        sandbox_id=None,
        period_start=date(2026, 12, 18),
        period_end=date(2026, 12, 27),
        baseline_start=date(2026, 12, 8),
        baseline_end=date(2026, 12, 17),
        channel_code="wb",
        sku_code="NT-HD-001",
        size_code=None,
        warehouse_code="koledino",
        invariant_code="INV-2",
        is_abstention=False,
        estimated_impact_rub=Decimal("-200000.00"),
        waterfall=wf,
        shapley=sh,
        audit=audit,
        extra_metrics=extra,
        reviews=list(reversed(reviews)),
        ops_events=events,
    )

    assert len(pkt1.evidence_hash) == 64
    assert pkt1.evidence_hash == pkt2.evidence_hash
    assert [q.id for q in pkt1.quotes] == ["Q1", "Q2"]
    assert pkt1.quotes[0].external_ref == "WB-REV-1"
    assert [e.id for e in pkt1.ops_events] == ["E1"]
    assert pkt1.facts[0].id == "F1"
    assert any(
        f.metric == "measured_volume_l" and f.formatted_ru == "8,50\u00a0л" for f in pkt1.facts
    )
    assert all(f.formula and f.sql_filter for f in pkt1.facts)


def test_v102_inv4_marginal_profit_inv6_cumulative_inv1_inv2_and_scanner_size_dedup() -> None:
    """Commit 3 regressions: P1-16, P1-17, P1-18 (honest math + scanner size_code key)."""
    from datetime import timedelta

    from backend.app.analytics.scanner import _slice_key_for_finding

    ops, settlements, channels, skus = _seed_inputs()

    # P1-16: INV-4 restricts p_end strictly to affected closed cohorts & computes marginal profit
    inv4 = evaluate_inv4_buyout_cohort_drop(settlements, ops)
    assert len(inv4) == 1
    assert inv4[0].period_start == date(2026, 11, 30)
    assert inv4[0].period_end == date(2026, 12, 13)
    assert inv4[0].metrics["impact_basis"] == "marginal_profit"
    assert inv4[0].estimated_impact_rub is not None
    lost_rev = Decimal(str(inv4[0].metrics["lost_net_sales_rub"]))
    assert lost_rev < inv4[0].estimated_impact_rub < ZERO  # |profit loss| < |revenue loss|

    # P1-17: INV-6 checks 28d continuity & computes cumulative weekly loss (no 1.8x inflation)
    inv6 = evaluate_inv6_margin_drift_4w(ops, skus)
    kn_inv6 = [f for f in inv6 if f.sku_code == "NT-KN-005"]
    assert len(kn_inv6) == 1
    assert kn_inv6[0].estimated_impact_rub == Decimal("-42325.12")

    # Gap week breaks continuity -> INV-6 must NOT stitch discontinuous weeks
    gapped_ops = [
        r
        for r in ops
        if not (r.sku_code == "NT-KN-005" and date(2026, 12, 7) <= r.op_date <= date(2026, 12, 13))
    ]
    assert all(f.sku_code != "NT-KN-005" for f in evaluate_inv6_margin_drift_4w(gapped_ops, skus))

    # INV-5 + INV-6 merge sums both disjoint losses
    consolidated = detect_rf_invariants(ops, settlements, channels, skus, consolidate=True)
    kn_merged = next(f for f in consolidated if f.sku_code == "NT-KN-005" and not f.is_abstention)
    assert kn_merged.secondary_invariants == ("INV-6",)
    assert kn_merged.estimated_impact_rub == Decimal("-53945.12")

    # P1-18: INV-1 filters price < cogs BEFORE day aggregation (no false HIGH on healthy row)
    sku_meta = {"T1": SkuMeta(1, "T1", "Test", Decimal("1000.00"), Decimal("2.000"), ("M",))}
    mixed_day = [
        OpsRecord(
            op_date=date(2026, 12, 10),
            channel_code="wb",
            sku_code="T1",
            size_code="M",
            warehouse_code="koledino",
            orders_count=10,
            buyouts_est_count=10,
            returns_count=0,
            orders_revenue_rub=Decimal("40000.00"),
            net_sales_rub=Decimal("40000.00"),
            cogs_rub=Decimal("10000.00"),
            logistics_rub=Decimal("2000.00"),
            storage_rub=Decimal("200.00"),
            commission_rub=Decimal("4000.00"),
            fines_rub=Decimal("0.00"),
            ad_spend_rub=Decimal("1000.00"),
            tax_est_rub=Decimal("2000.00"),
            stock_qty=50,
            is_oos=False,
            localization_index=Decimal("0.9000"),
            measured_volume_l=Decimal("2.000"),
            drr_pct=Decimal("0.0250"),
            avg_price_rub=Decimal("4000.00"),
            discount_pct=Decimal("0.0000"),
        ),
        OpsRecord(
            op_date=date(2026, 12, 10),
            channel_code="wb",
            sku_code="T1",
            size_code="L",
            warehouse_code="koledino",
            orders_count=50,
            buyouts_est_count=50,
            returns_count=0,
            orders_revenue_rub=Decimal("25000.00"),
            net_sales_rub=Decimal("25000.00"),
            cogs_rub=Decimal("50000.00"),
            logistics_rub=Decimal("5000.00"),
            storage_rub=Decimal("200.00"),
            commission_rub=Decimal("2500.00"),
            fines_rub=Decimal("0.00"),
            ad_spend_rub=Decimal("0.00"),
            tax_est_rub=Decimal("0.00"),
            stock_qty=50,
            is_oos=False,
            localization_index=Decimal("0.9000"),
            measured_volume_l=Decimal("2.000"),
            drr_pct=Decimal("0.0000"),
            avg_price_rub=Decimal("500.00"),  # price < cogs -> INV-5 only
            discount_pct=Decimal("0.0000"),
        ),
    ]
    assert evaluate_inv1_margin_breach(mixed_day, sku_meta) == []

    # P1-18: INV-2 does NOT turn savings into losses, flags zero-order fines, requires >=4d base
    zero_order_fine = [
        OpsRecord(
            op_date=date(2026, 12, 1) + timedelta(days=i),
            channel_code="wb",
            sku_code="T1",
            size_code="M",
            warehouse_code="koledino",
            orders_count=0,
            buyouts_est_count=0,
            returns_count=0,
            orders_revenue_rub=ZERO,
            net_sales_rub=ZERO,
            cogs_rub=ZERO,
            logistics_rub=ZERO,
            storage_rub=Decimal("100.00"),
            commission_rub=ZERO,
            fines_rub=Decimal("1500.00") if i == 4 else ZERO,
            ad_spend_rub=ZERO,
            tax_est_rub=ZERO,
            stock_qty=10,
            is_oos=False,
            localization_index=None,
            measured_volume_l=Decimal("2.000"),
            drr_pct=ZERO,
            avg_price_rub=Decimal("3000.00"),
            discount_pct=ZERO,
        )
        for i in range(5)
    ]
    inv2_fine = evaluate_inv2_dimensions_or_logistics(zero_order_fine, sku_meta)
    assert len(inv2_fine) == 1
    assert inv2_fine[0].estimated_impact_rub == Decimal("-1500.00")

    # scanner._slice_key_for_finding separates sizes M vs L
    f_l = inv4[0]
    from dataclasses import replace

    f_m = replace(f_l, size_code="M")
    assert _slice_key_for_finding(f_l) != _slice_key_for_finding(f_m)
