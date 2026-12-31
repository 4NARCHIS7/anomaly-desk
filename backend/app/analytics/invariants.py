"""6 deterministic RF business invariants (INV-1..INV-6) + honest open-cohort Abstention."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from backend.app.analytics.decimal_utils import ZERO, decimal_median, q2, q3, q4
from backend.app.analytics.waterfall import PnlRow, aggregate_pnl
from backend.app.domain.enums import (
    AnomalyKind,
    AnomalySeverity,
    AnomalyStatus,
    ChannelCode,
    ProposedAction,
)

# Canonical thresholds from ADR-0002 & Stage 2 Spec
INV1_MARGIN_FLOOR = Decimal("0.0500")
INV2_VOLUME_DELTA_PCT = Decimal("0.1500")
INV2_LOGISTICS_RATIO = Decimal("1.3500")
INV2_OZON_LOC_FLOOR = Decimal("0.6000")
INV4_BUYOUT_DROP_PP = Decimal("0.1000")
INV6_MARGIN_DRIFT_4W = Decimal("-0.0300")

WAREHOUSE_LABELS_RU: dict[str, str] = {
    "koledino": "Коледино",
    "kazan": "Казань",
    "elektrostal": "Электросталь",
    "ozon_khorugvino": "Озон Хоругвино",
    "ozon_ekb": "Озон Екатеринбург",
    "b2b_main_1c": "1С Основной склад",
}


def _wh_ru(warehouse_code: str) -> str:
    return WAREHOUSE_LABELS_RU.get(warehouse_code.lower(), warehouse_code)


@dataclass(frozen=True, slots=True)
class ChannelMeta:
    """Reference channel attributes."""

    channel_id: int
    channel_code: str
    name: str
    settlement_lag_days: int


@dataclass(frozen=True, slots=True)
class SkuMeta:
    """Reference SKU catalog attributes."""

    sku_id: int
    sku_code: str
    title: str
    cogs_rub: Decimal
    declared_volume_l: Decimal
    core_sizes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class OpsRecord:
    """Normalized daily operational row (from CoW CTE or seed)."""

    op_date: date
    channel_code: str
    sku_code: str
    size_code: str
    warehouse_code: str
    orders_count: int
    buyouts_est_count: int
    returns_count: int
    orders_revenue_rub: Decimal
    net_sales_rub: Decimal
    cogs_rub: Decimal
    logistics_rub: Decimal
    storage_rub: Decimal
    commission_rub: Decimal
    fines_rub: Decimal
    ad_spend_rub: Decimal
    tax_est_rub: Decimal
    stock_qty: int
    is_oos: bool
    localization_index: Decimal | None
    measured_volume_l: Decimal | None
    drr_pct: Decimal
    avg_price_rub: Decimal
    discount_pct: Decimal
    is_overridden: bool = False

    def to_pnl_row(self) -> PnlRow:
        return PnlRow(
            channel_code=self.channel_code,
            sku_code=self.sku_code,
            warehouse_code=self.warehouse_code,
            size_code=self.size_code,
            orders_count=self.orders_count,
            buyouts_est_count=self.buyouts_est_count,
            orders_revenue_rub=self.orders_revenue_rub,
            net_sales_rub=self.net_sales_rub,
            cogs_rub=self.cogs_rub,
            logistics_rub=self.logistics_rub,
            storage_rub=self.storage_rub,
            commission_rub=self.commission_rub,
            fines_rub=self.fines_rub,
            ad_spend_rub=self.ad_spend_rub,
            tax_est_rub=self.tax_est_rub,
        )


@dataclass(frozen=True, slots=True)
class SettlementRecord:
    """Normalized weekly_settlement cohort row."""

    order_cohort_week: date
    settlement_date: date
    channel_code: str
    sku_code: str
    size_code: str
    warehouse_code: str
    is_cohort_closed: bool
    ordered_units: int
    settled_buyout_units: int
    settled_return_units: int
    settled_buyout_rate: Decimal | None
    settled_sales_rub: Decimal
    settled_payout_rub: Decimal


@dataclass(frozen=True, slots=True)
class InvariantFinding:
    """Deterministic business-rule incident or honest abstention."""

    invariant_code: str | None
    secondary_invariants: tuple[str, ...]
    anomaly_kind: AnomalyKind
    severity: AnomalySeverity
    status: AnomalyStatus
    proposed_action: ProposedAction
    channel_code: str
    sku_code: str
    size_code: str | None
    warehouse_code: str | None
    period_start: date
    period_end: date
    title_ru: str
    estimated_impact_rub: Decimal | None
    is_abstention: bool
    metrics: dict[str, Any]


def ops_record_from_mapping(
    row: Mapping[str, Any],
    *,
    channel_code: str | None = None,
    sku_code: str | None = None,
) -> OpsRecord:
    """Construct an OpsRecord from a DB mapping or seed dictionary."""
    loc = row.get("localization_index")
    vol = row.get("measured_volume_l")
    return OpsRecord(
        op_date=row["op_date"],
        channel_code=channel_code or str(row["channel_code"]),
        sku_code=sku_code or str(row["sku_code"]),
        size_code=str(row["size_code"]),
        warehouse_code=str(row["warehouse_code"]),
        orders_count=int(row.get("orders_count") or 0),
        buyouts_est_count=int(row.get("buyouts_est_count") or 0),
        returns_count=int(row.get("returns_count") or 0),
        orders_revenue_rub=q2(Decimal(str(row.get("orders_revenue_rub") or "0"))),
        net_sales_rub=q2(Decimal(str(row.get("net_sales_rub") or "0"))),
        cogs_rub=q2(Decimal(str(row.get("cogs_rub") or "0"))),
        logistics_rub=q2(Decimal(str(row.get("logistics_rub") or "0"))),
        storage_rub=q2(Decimal(str(row.get("storage_rub") or "0"))),
        commission_rub=q2(Decimal(str(row.get("commission_rub") or "0"))),
        fines_rub=q2(Decimal(str(row.get("fines_rub") or "0"))),
        ad_spend_rub=q2(Decimal(str(row.get("ad_spend_rub") or "0"))),
        tax_est_rub=q2(Decimal(str(row.get("tax_est_rub") or "0"))),
        stock_qty=int(row.get("stock_qty") or 0),
        is_oos=bool(row.get("is_oos") or False),
        localization_index=q4(Decimal(str(loc))) if loc is not None else None,
        measured_volume_l=q3(Decimal(str(vol))) if vol is not None else None,
        drr_pct=q4(Decimal(str(row.get("drr_pct") or "0"))),
        avg_price_rub=q2(Decimal(str(row.get("avg_price_rub") or "0"))),
        discount_pct=q4(Decimal(str(row.get("discount_pct") or "0"))),
        is_overridden=bool(row.get("is_overridden", False)),
    )


def _monday_of(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _trailing_contiguous_dates(dates: Sequence[date]) -> tuple[date, date]:
    """Return the latest contiguous (gap <= 2d) date span from a non-empty date sequence."""
    ordered = sorted(set(dates))
    start = ordered[-1]
    end = ordered[-1]
    for prev in reversed(ordered[:-1]):
        if (start - prev).days <= 2:
            start = prev
        else:
            break
    return start, end


def evaluate_inv1_margin_breach(
    ops_rows: Sequence[OpsRecord],
    skus: Mapping[str, SkuMeta],
) -> list[InvariantFinding]:
    """INV-1: net_margin < floor (5%) or non-OOS zero-sales cash burn on (ch, sku, wh)."""
    by_slice: dict[tuple[str, str, str], dict[date, list[OpsRecord]]] = {}
    for r in ops_rows:
        if r.is_oos:
            continue
        sku = skus.get(r.sku_code)
        if sku is None:
            continue
        # Exclude rows whose primary cause is price < COGS (handled by INV-5) BEFORE aggregation
        if r.orders_count > 0 and r.avg_price_rub < sku.cogs_rub:
            continue
        # Skip completely empty zero-activity rows
        if (
            r.net_sales_rub <= ZERO
            and r.orders_count == 0
            and (r.logistics_rub + r.storage_rub + r.fines_rub + r.ad_spend_rub) <= ZERO
        ):
            continue
        by_slice.setdefault((r.channel_code, r.sku_code, r.warehouse_code), {}).setdefault(
            r.op_date, []
        ).append(r)

    findings: list[InvariantFinding] = []
    for (ch, sku_code, wh), by_date in sorted(by_slice.items()):
        breach_dates: list[date] = []
        for d, day_rows in sorted(by_date.items()):
            tot = aggregate_pnl([r.to_pnl_row() for r in day_rows])
            is_low_margin = (
                tot.net_margin_pct is not None and tot.net_margin_pct < INV1_MARGIN_FLOOR
            )
            is_zero_sales_burn = tot.net_sales_rub <= ZERO and tot.net_profit_rub < ZERO
            if is_low_margin or is_zero_sales_burn:
                breach_dates.append(d)

        if not breach_dates:
            continue

        p_start, p_end = _trailing_contiguous_dates(breach_dates)
        window_rows = [r for d, rows in by_date.items() if p_start <= d <= p_end for r in rows]
        if not window_rows:
            continue
        # Require at least 2 days OR negative net profit (allows 1-day critical sandbox overrides)
        day_count = len({r.op_date for r in window_rows})
        tot = aggregate_pnl([r.to_pnl_row() for r in window_rows])
        if day_count < 2 and tot.net_profit_rub >= ZERO:
            continue

        loc_values = [r.localization_index for r in window_rows if r.localization_index is not None]
        avg_loc = q4(sum(loc_values, ZERO) / Decimal(len(loc_values))) if loc_values else None
        is_ozon_loc_combo = (
            ch == ChannelCode.OZON.value and avg_loc is not None and avg_loc < INV2_OZON_LOC_FLOOR
        )
        secondary = ("INV-2",) if is_ozon_loc_combo else ()
        kind = AnomalyKind.AUTO_PROMO_LOC_DROP if is_ozon_loc_combo else AnomalyKind.MARGIN_DRIFT
        severity = AnomalySeverity.CRITICAL if tot.net_profit_rub < ZERO else AnomalySeverity.HIGH
        title = (
            f"Автоакция + обвал локализации Ozon: отрицательная маржа {sku_code}"
            if is_ozon_loc_combo
            else f"Пробой минимальной маржи ({sku_code}, {ch}/{_wh_ru(wh)})"
        )
        findings.append(
            InvariantFinding(
                invariant_code="INV-1",
                secondary_invariants=secondary,
                anomaly_kind=kind,
                severity=severity,
                status=AnomalyStatus.NEW,
                proposed_action=ProposedAction.DRAFT_PRICE_STOPLIST_AND_TASK,
                channel_code=ch,
                sku_code=sku_code,
                size_code=None,
                warehouse_code=wh,
                period_start=p_start,
                period_end=p_end,
                title_ru=title,
                estimated_impact_rub=tot.net_profit_rub,
                is_abstention=False,
                metrics={
                    "net_margin_pct": tot.net_margin_pct,
                    "margin_floor_pct": INV1_MARGIN_FLOOR,
                    "net_profit_rub": tot.net_profit_rub,
                    "net_sales_rub": tot.net_sales_rub,
                    "localization_index": avg_loc,
                    "breach_days": day_count,
                    "row_count": len(window_rows),
                },
            )
        )
    return findings


def evaluate_inv2_dimensions_or_logistics(
    ops_rows: Sequence[OpsRecord],
    skus: Mapping[str, SkuMeta],
) -> list[InvariantFinding]:
    """INV-2: measured_volume_l > +15%, logistics/unit > 1.35x baseline, or storage/fines spike."""
    by_slice: dict[tuple[str, str, str], list[OpsRecord]] = {}
    for r in ops_rows:
        if r.is_oos:
            continue
        if r.orders_count <= 0 and r.storage_rub <= ZERO and r.fines_rub <= ZERO:
            continue
        by_slice.setdefault((r.channel_code, r.sku_code, r.warehouse_code), []).append(r)

    findings: list[InvariantFinding] = []
    for (ch, sku_code, wh), rows in sorted(by_slice.items()):
        sku = skus.get(sku_code)
        if sku is None:
            continue

        by_date: dict[date, list[OpsRecord]] = {}
        for r in rows:
            by_date.setdefault(r.op_date, []).append(r)

        ordered_dates = sorted(by_date.keys())
        order_dates = [d for d in ordered_dates if sum(r.orders_count for r in by_date[d]) > 0]
        daily_log_per_unit: dict[date, Decimal] = {}
        daily_max_vol: dict[date, Decimal | None] = {}
        daily_storage_total: dict[date, Decimal] = {}
        daily_fines_total: dict[date, Decimal] = {}

        for d in ordered_dates:
            day_rows = by_date[d]
            total_orders = sum(r.orders_count for r in day_rows)
            if total_orders > 0:
                total_log = sum((r.logistics_rub for r in day_rows), ZERO)
                daily_log_per_unit[d] = q2(total_log / Decimal(total_orders))
            vols = [r.measured_volume_l for r in day_rows if r.measured_volume_l is not None]
            daily_max_vol[d] = max(vols) if vols else None
            daily_storage_total[d] = sum((r.storage_rub for r in day_rows), ZERO)
            daily_fines_total[d] = sum((r.fines_rub for r in day_rows), ZERO)

        # Baseline logistics/unit from earliest 45% (require >= 4 days to avoid 1-day noise)
        baseline_cutoff = max(1, min(28, len(order_dates) // 2))
        baseline_log_vals = [daily_log_per_unit[d] for d in order_dates[:baseline_cutoff]]
        has_valid_log_baseline = len(baseline_log_vals) >= 4
        base_log_per_unit = (
            q2(decimal_median(baseline_log_vals)) if has_valid_log_baseline else ZERO
        )

        storage_base_cutoff = max(1, min(28, len(ordered_dates) // 2))
        base_storage_daily_vals = [
            daily_storage_total[d] for d in ordered_dates[:storage_base_cutoff]
        ]
        base_storage_daily = (
            q2(decimal_median(base_storage_daily_vals))
            if len(base_storage_daily_vals) >= 4
            else ZERO
        )
        base_storage_per_row_vals = [
            r.storage_rub for d in ordered_dates[:storage_base_cutoff] for r in by_date[d]
        ]
        base_storage_per_row = (
            q2(decimal_median(base_storage_per_row_vals)) if base_storage_per_row_vals else ZERO
        )

        vol_breach_dates: set[date] = set()
        log_breach_dates: set[date] = set()
        zero_order_fee_dates: set[date] = set()

        for d in ordered_dates:
            mvol = daily_max_vol[d]
            if mvol is not None and sku.declared_volume_l > ZERO:
                vol_delta = (mvol - sku.declared_volume_l) / sku.declared_volume_l
                if vol_delta > INV2_VOLUME_DELTA_PCT:
                    vol_breach_dates.add(d)
            if d in daily_log_per_unit and has_valid_log_baseline and base_log_per_unit > ZERO:
                ratio = daily_log_per_unit[d] / base_log_per_unit
                if ratio > INV2_LOGISTICS_RATIO:
                    log_breach_dates.add(d)
            # Flag storage/fines spikes even on zero-order days
            if d not in daily_log_per_unit:
                storage_spike = base_storage_daily > ZERO and daily_storage_total[
                    d
                ] > base_storage_daily * Decimal("2")
                if daily_fines_total[d] > ZERO or storage_spike:
                    zero_order_fee_dates.add(d)

        combined_dates = sorted(vol_breach_dates | log_breach_dates | zero_order_fee_dates)
        if not combined_dates:
            continue

        p_start, p_end = _trailing_contiguous_dates(combined_dates)
        window_rows = [r for d in ordered_dates if p_start <= d <= p_end for r in by_date[d]]

        # Exact excess logistics + storage + fines vs baseline unit logistics (keep honest sign!)
        extra_cost = ZERO
        for r in window_rows:
            if has_valid_log_baseline and r.orders_count > 0:
                expected_log = q2(Decimal(r.orders_count) * base_log_per_unit)
                log_excess = r.logistics_rub - expected_log
            else:
                log_excess = ZERO
            extra_cost += log_excess + max(ZERO, r.storage_rub - base_storage_per_row) + r.fines_rub
        extra_cost = q2(extra_cost)

        cur_orders = sum(r.orders_count for r in window_rows)
        cur_log_per_unit = (
            q2(sum((r.logistics_rub for r in window_rows), ZERO) / Decimal(cur_orders))
            if cur_orders > 0
            else ZERO
        )
        log_ratio = q4(cur_log_per_unit / base_log_per_unit) if base_log_per_unit > ZERO else ZERO
        max_vol = max(
            (r.measured_volume_l for r in window_rows if r.measured_volume_l is not None),
            default=None,
        )
        vol_delta_pct = (
            q4((max_vol - sku.declared_volume_l) / sku.declared_volume_l)
            if max_vol is not None and sku.declared_volume_l > ZERO
            else None
        )
        # Check vol_breach_dates strictly INSIDE [p_start, p_end] (no stale historical phantom dims)
        is_phantom_dims = any(p_start <= d <= p_end for d in vol_breach_dates)
        kind = (
            AnomalyKind.PHANTOM_DIMENSIONS if is_phantom_dims else AnomalyKind.AUTO_PROMO_LOC_DROP
        )
        action = (
            ProposedAction.DRAFT_MP_DIMENSION_DISPUTE
            if is_phantom_dims
            else ProposedAction.DRAFT_PRICE_STOPLIST_AND_TASK
        )
        if is_phantom_dims and max_vol is not None:
            title = (
                f"Фантомные габариты ({_wh_ru(wh)}): {sku_code} "
                f"({sku.declared_volume_l:.1f} л → {max_vol:.1f} л)"
            )
        elif any(p_start <= d <= p_end for d in log_breach_dates):
            title = f"Скачок логистики ({_wh_ru(wh)}): {sku_code} ({log_ratio:.2f}× от базы)"
        else:
            title = f"Штрафы/хранение без заказов ({_wh_ru(wh)}): {sku_code}"
        findings.append(
            InvariantFinding(
                invariant_code="INV-2",
                secondary_invariants=(),
                anomaly_kind=kind,
                severity=AnomalySeverity.CRITICAL,
                status=AnomalyStatus.NEW,
                proposed_action=action,
                channel_code=ch,
                sku_code=sku_code,
                size_code=None,
                warehouse_code=wh,
                period_start=p_start,
                period_end=p_end,
                title_ru=title,
                estimated_impact_rub=q2(-extra_cost),
                is_abstention=False,
                metrics={
                    "declared_volume_l": sku.declared_volume_l,
                    "measured_volume_l": max_vol,
                    "volume_delta_pct": vol_delta_pct,
                    "baseline_logistics_per_unit_rub": base_log_per_unit,
                    "current_logistics_per_unit_rub": cur_log_per_unit,
                    "logistics_ratio": log_ratio,
                    "excess_cost_rub": extra_cost,
                    "row_count": len(window_rows),
                },
            )
        )
    return findings


def evaluate_inv3_zombie_ads_oos(
    ops_rows: Sequence[OpsRecord],
    skus: Mapping[str, SkuMeta],
) -> list[InvariantFinding]:
    """INV-3: core_sizes OOS (stock == 0 or is_oos) while ad_spend_rub > 0."""
    by_slice: dict[tuple[str, str, str], list[OpsRecord]] = {}
    for r in ops_rows:
        sku = skus.get(r.sku_code)
        if sku is None:
            continue
        is_core = r.size_code in sku.core_sizes
        is_out = r.is_oos or r.stock_qty == 0
        if is_core and is_out and r.ad_spend_rub > ZERO:
            by_slice.setdefault((r.channel_code, r.sku_code, r.warehouse_code), []).append(r)

    findings: list[InvariantFinding] = []
    for (ch, sku_code, wh), zombie_rows in sorted(by_slice.items()):
        p_start, p_end = _trailing_contiguous_dates([r.op_date for r in zombie_rows])
        window_rows = [r for r in zombie_rows if p_start <= r.op_date <= p_end]
        burn_rub = q2(sum((r.ad_spend_rub for r in window_rows), ZERO))
        sizes = sorted({r.size_code for r in window_rows})
        sizes_label = "/".join(sizes)
        findings.append(
            InvariantFinding(
                invariant_code="INV-3",
                secondary_invariants=(),
                anomaly_kind=AnomalyKind.ZOMBIE_ADS_OOS,
                severity=AnomalySeverity.HIGH,
                status=AnomalyStatus.NEW,
                proposed_action=ProposedAction.PAUSE_ADS_OR_CAP_BID,
                channel_code=ch,
                sku_code=sku_code,
                size_code=None,
                warehouse_code=wh,
                period_start=p_start,
                period_end=p_end,
                title_ru=(
                    f"Зомби-реклама на выбитую размерную сетку {sizes_label} "
                    f"({sku_code}, {_wh_ru(wh)})"
                ),
                estimated_impact_rub=q2(-abs(burn_rub)),
                is_abstention=False,
                metrics={
                    "zombie_ad_spend_rub": burn_rub,
                    "oos_core_sizes": sizes_label,
                    "oos_days": len({r.op_date for r in window_rows}),
                    "row_count": len(window_rows),
                },
            )
        )
    return findings


def evaluate_inv4_buyout_cohort_drop(
    settlements: Sequence[SettlementRecord],
    ops_rows: Sequence[OpsRecord],
) -> list[InvariantFinding]:
    """INV-4: >10 pp buyout rate drop on CLOSED weekly_settlement cohorts by SKU x size."""
    by_grain: dict[tuple[str, str, str, str], list[SettlementRecord]] = {}
    for s in settlements:
        if not s.is_cohort_closed or s.settled_buyout_rate is None or s.ordered_units <= 0:
            continue
        by_grain.setdefault((s.channel_code, s.sku_code, s.size_code, s.warehouse_code), []).append(
            s
        )

    # Index daily avg_price by grain for exact lost-sales estimation
    price_by_grain: dict[tuple[str, str, str, str], list[Decimal]] = {}
    for r in ops_rows:
        if r.avg_price_rub > ZERO:
            price_by_grain.setdefault(
                (r.channel_code, r.sku_code, r.size_code, r.warehouse_code), []
            ).append(r.avg_price_rub)

    findings: list[InvariantFinding] = []
    for grain, cohorts in sorted(by_grain.items()):
        ordered = sorted(cohorts, key=lambda c: c.order_cohort_week)
        if len(ordered) < 4:
            continue
        # Baseline from earliest half (min 3 closed weeks)
        base_count = max(3, len(ordered) // 2)
        base_rates = [
            c.settled_buyout_rate for c in ordered[:base_count] if c.settled_buyout_rate is not None
        ]
        baseline_rate = q4(decimal_median(base_rates))

        dropped = [
            c
            for c in ordered[base_count:]
            if c.settled_buyout_rate is not None
            and (baseline_rate - c.settled_buyout_rate) > INV4_BUYOUT_DROP_PP
        ]
        if not dropped:
            continue

        ch, sku_code, size_code, wh = grain
        p_start = min(c.order_cohort_week for c in dropped)
        # Strictly bound period_end to the affected closed cohorts (no healthy/open trailing weeks)
        p_end = max(c.order_cohort_week for c in dropped) + timedelta(days=6)

        total_ordered = sum(c.ordered_units for c in dropped)
        total_buyouts = sum(c.settled_buyout_units for c in dropped)
        current_rate = (
            q4(Decimal(total_buyouts) / Decimal(total_ordered)) if total_ordered > 0 else ZERO
        )
        drop_pp = q4(current_rate - baseline_rate)  # Negative value, e.g. -0.2400

        # Estimate lost net revenue strictly inside [p_start, p_end]
        grain_ops = [
            r
            for r in ops_rows
            if r.channel_code == ch
            and r.sku_code == sku_code
            and r.size_code == size_code
            and r.warehouse_code == wh
        ]
        matching_ops = [r for r in grain_ops if p_start <= r.op_date <= p_end]
        if matching_ops:
            lost_sales = q2(
                sum(
                    (
                        Decimal(r.orders_count) * abs(drop_pp) * r.avg_price_rub
                        for r in matching_ops
                    ),
                    ZERO,
                )
            )
        else:
            med_price = (
                q2(decimal_median(price_by_grain[grain])) if grain in price_by_grain else ZERO
            )
            lost_sales = q2(Decimal(total_ordered) * abs(drop_pp) * med_price)

        # Convert lost revenue into honest marginal profit loss using baseline contribution ratio
        # (excludes avoided COGS, commission & tax on returned/unbought units).
        baseline_ops = [r for r in grain_ops if r.op_date < p_start and not r.is_oos]
        econ_source = baseline_ops if baseline_ops else matching_ops
        econ_tot = aggregate_pnl([r.to_pnl_row() for r in econ_source]) if econ_source else None
        if econ_tot is not None and econ_tot.net_sales_rub > ZERO:
            contrib = (
                econ_tot.net_sales_rub
                - econ_tot.cogs_rub
                - econ_tot.commission_rub
                - econ_tot.tax_est_rub
            )
            ratio = max(ZERO, min(Decimal("1"), q4(contrib / econ_tot.net_sales_rub)))
            contrib_ratio: Decimal | None = ratio
            est_impact = q2(-lost_sales * ratio)
            impact_basis = "marginal_profit"
        else:
            contrib_ratio = None
            est_impact = q2(-lost_sales)
            impact_basis = "lost_net_sales"

        findings.append(
            InvariantFinding(
                invariant_code="INV-4",
                secondary_invariants=(),
                anomaly_kind=AnomalyKind.DEFECTIVE_SIZE_BATCH,
                severity=AnomalySeverity.HIGH,
                status=AnomalyStatus.NEW,
                proposed_action=ProposedAction.DRAFT_PRICE_STOPLIST_AND_TASK,
                channel_code=ch,
                sku_code=sku_code,
                size_code=size_code,
                warehouse_code=wh,
                period_start=p_start,
                period_end=p_end,
                title_ru=(
                    f"Битая партия размера {size_code}: провал выкупа {sku_code} на {_wh_ru(wh)}"
                ),
                estimated_impact_rub=est_impact,
                is_abstention=False,
                metrics={
                    "baseline_buyout_rate": baseline_rate,
                    "current_buyout_rate": current_rate,
                    "buyout_drop_pp": drop_pp,
                    "lost_net_sales_rub": q2(-lost_sales),
                    "contribution_margin_ratio": contrib_ratio,
                    "impact_basis": impact_basis,
                    "closed_cohorts_affected": len(dropped),
                    "ordered_units_affected": total_ordered,
                    "row_count": len(dropped),
                },
            )
        )
    return findings


def evaluate_inv5_price_below_cogs(
    ops_rows: Sequence[OpsRecord],
    skus: Mapping[str, SkuMeta],
) -> list[InvariantFinding]:
    """INV-5: avg_price_rub < sku.cogs_rub on active sales rows."""
    by_grain: dict[tuple[str, str, str, str], list[OpsRecord]] = {}
    for r in ops_rows:
        sku = skus.get(r.sku_code)
        if sku is None:
            continue
        if r.orders_count > 0 and r.avg_price_rub < sku.cogs_rub:
            by_grain.setdefault(
                (r.channel_code, r.sku_code, r.size_code, r.warehouse_code), []
            ).append(r)

    findings: list[InvariantFinding] = []
    for (ch, sku_code, size_code, wh), bad_rows in sorted(by_grain.items()):
        sku = skus[sku_code]
        p_start, p_end = _trailing_contiguous_dates([r.op_date for r in bad_rows])
        window_rows = [r for r in bad_rows if p_start <= r.op_date <= p_end]
        loss_rub = q2(
            sum(
                (r.net_sales_rub - r.cogs_rub - r.logistics_rub for r in window_rows),
                ZERO,
            )
        )
        min_price = min(r.avg_price_rub for r in window_rows)
        findings.append(
            InvariantFinding(
                invariant_code="INV-5",
                secondary_invariants=(),
                anomaly_kind=AnomalyKind.B2B_PRICE_ERROR,
                severity=AnomalySeverity.CRITICAL,
                status=AnomalyStatus.NEW,
                proposed_action=ProposedAction.QUARANTINE_IMPORT,
                channel_code=ch,
                sku_code=sku_code,
                size_code=size_code,
                warehouse_code=wh,
                period_start=p_start,
                period_end=p_end,
                title_ru=(
                    f"Цена ниже себестоимости ({ch}): {sku_code} "
                    f"({min_price:.2f} ₽ < COGS {sku.cogs_rub:.2f} ₽)"
                ),
                estimated_impact_rub=loss_rub,
                is_abstention=False,
                metrics={
                    "min_avg_price_rub": min_price,
                    "sku_cogs_rub": sku.cogs_rub,
                    "unit_gap_rub": q2(min_price - sku.cogs_rub),
                    "affected_orders": sum(r.orders_count for r in window_rows),
                    "row_count": len(window_rows),
                },
            )
        )
    return findings


def evaluate_inv6_margin_drift_4w(
    ops_rows: Sequence[OpsRecord],
    skus: Mapping[str, SkuMeta],
) -> list[InvariantFinding]:
    """INV-6: slow 4-week net margin erosion (< -3 pp), invisible to daily z-score."""
    by_slice: dict[tuple[str, str, str], dict[date, list[OpsRecord]]] = {}
    for r in ops_rows:
        sku = skus.get(r.sku_code)
        if sku is None or r.is_oos or r.net_sales_rub <= ZERO:
            continue
        # Exclude sudden price < COGS rows so drift specifically captures gradual erosion
        if r.avg_price_rub < sku.cogs_rub:
            continue
        wk = _monday_of(r.op_date)
        by_slice.setdefault((r.channel_code, r.sku_code, r.warehouse_code), {}).setdefault(
            wk, []
        ).append(r)

    findings: list[InvariantFinding] = []
    for (ch, sku_code, wh), by_week in sorted(by_slice.items()):
        # Keep weeks with at least 4 active days
        valid_weeks = [
            wk for wk in sorted(by_week.keys()) if len({r.op_date for r in by_week[wk]}) >= 4
        ]
        if len(valid_weeks) < 5:
            continue

        # Examine trailing 5 CONTIGUOUS weeks: baseline w0 -> w1 -> w2 -> w3 -> w4 (exactly 28d)
        trailing = valid_weeks[-5:]
        if (trailing[-1] - trailing[0]).days != 28:
            continue
        week_stats: list[tuple[date, Decimal, Decimal]] = []
        for wk in trailing:
            tot = aggregate_pnl([r.to_pnl_row() for r in by_week[wk]])
            if tot.net_margin_pct is not None:
                week_stats.append((wk, tot.net_margin_pct, tot.net_sales_rub))

        if len(week_stats) < 5:
            continue

        _start_wk, start_margin, _start_sales = week_stats[0]
        _end_wk, end_margin, _end_sales = week_stats[-1]
        drift_pp = q4(end_margin - start_margin)
        if drift_pp >= INV6_MARGIN_DRIFT_4W:
            continue

        # Require gradual monotonic/stepwise erosion (at least 3 of 4 week-over-week steps negative)
        neg_steps = sum(
            1
            for i in range(1, len(week_stats))
            if week_stats[i][1] < week_stats[i - 1][1] - Decimal("0.0050")
        )
        if neg_steps < 3:
            continue

        drift_rows = [r for wk in trailing[1:] for r in by_week[wk]]
        # Cumulative weekly margin loss (avoids inflating earlier weeks with final drift_pp)
        est_loss = q2(
            sum(
                (
                    wk_sales * (wk_margin - start_margin)
                    for _wk, wk_margin, wk_sales in week_stats[1:]
                ),
                ZERO,
            )
        )
        p_start = trailing[1]
        p_end = max(r.op_date for r in drift_rows)

        findings.append(
            InvariantFinding(
                invariant_code="INV-6",
                secondary_invariants=(),
                anomaly_kind=AnomalyKind.MARGIN_DRIFT,
                severity=AnomalySeverity.HIGH,
                status=AnomalyStatus.NEW,
                proposed_action=ProposedAction.DRAFT_PRICE_STOPLIST_AND_TASK,
                channel_code=ch,
                sku_code=sku_code,
                size_code=None,
                warehouse_code=wh,
                period_start=p_start,
                period_end=p_end,
                title_ru=(
                    f"Дрейф маржи за 4 недели ({ch}): {sku_code} "
                    f"({drift_pp * Decimal('100'):.1f} п.п.)"
                ),
                estimated_impact_rub=est_loss,
                is_abstention=False,
                metrics={
                    "start_week_margin_pct": start_margin,
                    "end_week_margin_pct": end_margin,
                    "margin_drift_4w_pp": drift_pp,
                    "negative_weekly_steps": neg_steps,
                    "row_count": len(drift_rows),
                },
            )
        )
    return findings


def evaluate_open_cohort_abstention(
    settlements: Sequence[SettlementRecord],
    channels: Mapping[str, ChannelMeta],
    *,
    excluded_slices: set[tuple[str, str, str]],
) -> list[InvariantFinding]:
    """Detect open-cohort buyout lag and emit honest Abstention (insufficient_evidence)."""
    by_slice: dict[tuple[str, str, str], list[SettlementRecord]] = {}
    for s in settlements:
        if s.settled_buyout_rate is None or s.ordered_units <= 0:
            continue
        by_slice.setdefault((s.channel_code, s.sku_code, s.warehouse_code), []).append(s)

    findings: list[InvariantFinding] = []
    for (ch, sku_code, wh), records in sorted(by_slice.items()):
        if (ch, sku_code, wh) in excluded_slices:
            continue
        ch_meta = channels.get(ch)
        if ch_meta is None or ch_meta.settlement_lag_days <= 0:
            continue

        closed = [r for r in records if r.is_cohort_closed and r.settled_buyout_rate is not None]
        opened = [
            r for r in records if not r.is_cohort_closed and r.settled_buyout_rate is not None
        ]
        if len(closed) < 4 or not opened:
            continue

        closed_rate = q4(
            decimal_median(
                [r.settled_buyout_rate for r in closed if r.settled_buyout_rate is not None]
            )
        )
        open_ordered = sum(r.ordered_units for r in opened)
        open_buyouts = sum(r.settled_buyout_units for r in opened)
        open_rate = q4(Decimal(open_buyouts) / Decimal(open_ordered)) if open_ordered > 0 else ZERO

        apparent_drop = closed_rate - open_rate
        if apparent_drop <= INV4_BUYOUT_DROP_PP:
            continue

        p_start = min(r.order_cohort_week for r in opened)
        p_end = max(r.settlement_date for r in opened)

        findings.append(
            InvariantFinding(
                invariant_code=None,
                secondary_invariants=(),
                anomaly_kind=AnomalyKind.COHORT_LAG_ABSTENTION,
                severity=AnomalySeverity.INFO,
                status=AnomalyStatus.ABSTAINED,
                proposed_action=ProposedAction.INSUFFICIENT_EVIDENCE,
                channel_code=ch,
                sku_code=sku_code,
                size_code=None,
                warehouse_code=wh,
                period_start=p_start,
                period_end=p_end,
                title_ru=(
                    f"Незакрытый лаг выкупа ({ch}): {sku_code} — причина не подтверждена данными"
                ),
                estimated_impact_rub=None,
                is_abstention=True,
                metrics={
                    "closed_baseline_buyout_rate": closed_rate,
                    "open_apparent_buyout_rate": open_rate,
                    "apparent_drop_pp": q4(-apparent_drop),
                    "open_cohorts_count": len(opened),
                    "settlement_lag_days": ch_meta.settlement_lag_days,
                    "row_count": len(opened),
                },
            )
        )
    return findings


def detect_rf_invariants(
    ops_rows: Sequence[OpsRecord],
    settlements: Sequence[SettlementRecord],
    channels: Mapping[str, ChannelMeta],
    skus: Mapping[str, SkuMeta],
    *,
    consolidate: bool = True,
) -> list[InvariantFinding]:
    """Run all 6 RF business invariants + honest open-cohort Abstention.

    When `consolidate=True`, merges overlapping multi-invariant causes on the same
    `(channel, sku, warehouse)` slice (e.g., INV-1+INV-2 on Ozon auto-promo+loc drop,
    INV-5+INV-6 on B2B price error following 4-week drift) into clean canonical incidents.
    """
    inv1 = evaluate_inv1_margin_breach(ops_rows, skus)
    inv2 = evaluate_inv2_dimensions_or_logistics(ops_rows, skus)
    inv3 = evaluate_inv3_zombie_ads_oos(ops_rows, skus)
    inv4 = evaluate_inv4_buyout_cohort_drop(settlements, ops_rows)
    inv5 = evaluate_inv5_price_below_cogs(ops_rows, skus)
    inv6 = evaluate_inv6_margin_drift_4w(ops_rows, skus)

    if not consolidate:
        active_slices = {
            (f.channel_code, f.sku_code, f.warehouse_code or "")
            for f in (*inv1, *inv2, *inv3, *inv4, *inv5, *inv6)
        }
        abstentions = evaluate_open_cohort_abstention(
            settlements, channels, excluded_slices=active_slices
        )
        return [*inv1, *inv2, *inv3, *inv4, *inv5, *inv6, *abstentions]

    # Consolidate overlapping slice findings into canonical root-cause incidents
    inv1_slices = {(f.channel_code, f.sku_code, f.warehouse_code) for f in inv1}
    inv2_phantom_slices = {
        (f.channel_code, f.sku_code, f.warehouse_code)
        for f in inv2
        if f.anomaly_kind == AnomalyKind.PHANTOM_DIMENSIONS
    }
    inv5_by_slice = {(f.channel_code, f.sku_code, f.warehouse_code): f for f in inv5}
    inv6_by_slice = {(f.channel_code, f.sku_code, f.warehouse_code): f for f in inv6}

    consolidated: list[InvariantFinding] = []

    # 1. INV-2 (skip non-phantom logistics-only hits already explained by INV-1 Ozon combo)
    for f in inv2:
        key = (f.channel_code, f.sku_code, f.warehouse_code)
        if f.anomaly_kind != AnomalyKind.PHANTOM_DIMENSIONS and key in inv1_slices:
            continue
        consolidated.append(f)

    # 2. INV-1 (attach INV-2 if phantom dims wasn't already primary)
    for f in inv1:
        key = (f.channel_code, f.sku_code, f.warehouse_code)
        if key in inv2_phantom_slices:
            continue
        consolidated.append(f)

    # 3. INV-3 & INV-4
    consolidated.extend(inv3)
    consolidated.extend(inv4)

    # 4. INV-5 enriched with INV-6 when 4-week drift culminated in price < COGS
    merged_inv6_slices: set[tuple[str, str, str | None]] = set()
    for key, f5 in inv5_by_slice.items():
        f6 = inv6_by_slice.get(key)
        if f6 is not None:
            merged_inv6_slices.add(key)
            f5_impact = f5.estimated_impact_rub or ZERO
            f6_impact = f6.estimated_impact_rub or ZERO
            # INV-5 (price < COGS) and INV-6 (price >= COGS) operate on disjoint rows: exact sum
            combined_impact = q2(f5_impact + f6_impact)
            merged_metrics = {
                **f6.metrics,
                **f5.metrics,
                "inv5_below_cogs_loss_rub": f5_impact,
                "inv6_drift_loss_rub": f6_impact,
            }
            consolidated.append(
                InvariantFinding(
                    invariant_code="INV-5",
                    secondary_invariants=("INV-6",),
                    anomaly_kind=AnomalyKind.B2B_PRICE_ERROR,
                    severity=AnomalySeverity.CRITICAL,
                    status=AnomalyStatus.NEW,
                    proposed_action=ProposedAction.QUARANTINE_IMPORT,
                    channel_code=f5.channel_code,
                    sku_code=f5.sku_code,
                    size_code=f5.size_code,
                    warehouse_code=f5.warehouse_code,
                    period_start=min(f5.period_start, f6.period_start),
                    period_end=max(f5.period_end, f6.period_end),
                    title_ru=(
                        f"Кривой B2B/1С-прайс: дрейф скидок 4 нед. и цена {f5.sku_code} ниже COGS"
                    ),
                    estimated_impact_rub=combined_impact,
                    is_abstention=False,
                    metrics=merged_metrics,
                )
            )
        else:
            consolidated.append(f5)

    # 5. Standalone INV-6 (not already merged into INV-5 or INV-1)
    for key, f6 in inv6_by_slice.items():
        if key in merged_inv6_slices or key in inv1_slices:
            continue
        consolidated.append(f6)

    # 6. Honest Abstention (only for slices without confirmed real anomalies)
    active_slices = {(f.channel_code, f.sku_code, f.warehouse_code or "") for f in consolidated}
    abstentions = evaluate_open_cohort_abstention(
        settlements, channels, excluded_slices=active_slices
    )
    # Limit base abstention noise: emit for slices with clean history and open lag
    consolidated.extend(abstentions)

    return consolidated
