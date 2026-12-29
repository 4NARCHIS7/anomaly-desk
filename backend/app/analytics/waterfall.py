"""Additive P&L Waterfall decomposition strictly in Decimal (safe on zeros & negative margin)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

from backend.app.analytics.decimal_utils import ZERO, q2, q4

WaterfallGroupBy = Literal["channel", "sku", "warehouse", "channel_sku_warehouse"]

_COMPONENT_SPECS: tuple[tuple[str, str, int], ...] = (
    ("net_sales", "Чистая выручка", 1),
    ("cogs", "Себестоимость (COGS)", -1),
    ("logistics", "Логистика", -1),
    ("storage", "Хранение", -1),
    ("commission", "Комиссия площадки", -1),
    ("fines", "Штрафы и удержания", -1),
    ("ad_spend", "Реклама", -1),
    ("tax_est", "Налоги (УСН/НДС)", -1),
)


@dataclass(frozen=True, slots=True)
class PnlRow:
    """Normalized operational P&L row in exact Decimal."""

    channel_code: str
    sku_code: str
    warehouse_code: str
    size_code: str = ""
    orders_count: int = 0
    buyouts_est_count: int = 0
    orders_revenue_rub: Decimal = ZERO
    net_sales_rub: Decimal = ZERO
    cogs_rub: Decimal = ZERO
    logistics_rub: Decimal = ZERO
    storage_rub: Decimal = ZERO
    commission_rub: Decimal = ZERO
    fines_rub: Decimal = ZERO
    ad_spend_rub: Decimal = ZERO
    tax_est_rub: Decimal = ZERO

    @property
    def channel_and_tax_costs_rub(self) -> Decimal:
        """All channel expenses + ads + estimated tax (excluding COGS)."""
        return q2(
            self.logistics_rub
            + self.storage_rub
            + self.commission_rub
            + self.fines_rub
            + self.ad_spend_rub
            + self.tax_est_rub
        )

    @property
    def net_profit_rub(self) -> Decimal:
        """Additive net profit: net_sales - cogs - channel_and_tax_costs."""
        return q2(self.net_sales_rub - self.cogs_rub - self.channel_and_tax_costs_rub)


@dataclass(frozen=True, slots=True)
class PnlTotals:
    """Aggregated P&L summary with 4 classic headline lines + inner breakdown."""

    row_count: int
    orders_count: int
    buyouts_est_count: int
    orders_revenue_rub: Decimal
    net_sales_rub: Decimal
    cogs_rub: Decimal
    logistics_rub: Decimal
    storage_rub: Decimal
    commission_rub: Decimal
    fines_rub: Decimal
    ad_spend_rub: Decimal
    tax_est_rub: Decimal
    channel_and_tax_costs_rub: Decimal
    net_profit_rub: Decimal
    net_margin_pct: Decimal | None


@dataclass(frozen=True, slots=True)
class WaterfallComponent:
    """Single additive P&L waterfall driver (delta_rub = signed profit impact)."""

    name: str
    label_ru: str
    baseline_rub: Decimal
    current_rub: Decimal
    delta_rub: Decimal


@dataclass(frozen=True, slots=True)
class WaterfallSlice:
    """Waterfall slice for a specific (channel / sku / warehouse) bucket."""

    slice_key: str
    channel_code: str | None
    sku_code: str | None
    warehouse_code: str | None
    baseline_profit_rub: Decimal
    current_profit_rub: Decimal
    delta_profit_rub: Decimal
    baseline_margin_pct: Decimal | None
    current_margin_pct: Decimal | None
    components: tuple[WaterfallComponent, ...]


@dataclass(frozen=True, slots=True)
class WaterfallResult:
    """Reconciled additive P&L waterfall comparing baseline vs current periods."""

    group_by: WaterfallGroupBy
    baseline: PnlTotals
    current: PnlTotals
    delta_net_profit_rub: Decimal
    components: tuple[WaterfallComponent, ...]
    slices: tuple[WaterfallSlice, ...]
    reconciliation_residual_rub: Decimal
    slices_residual_rub: Decimal


def pnl_row_from_mapping(
    row: Mapping[str, Any],
    *,
    channel_code: str | None = None,
    sku_code: str | None = None,
) -> PnlRow:
    """Construct a PnlRow from a SQL mapping or seed dict."""
    return PnlRow(
        channel_code=channel_code or str(row.get("channel_code", "")),
        sku_code=sku_code or str(row.get("sku_code", "")),
        warehouse_code=str(row.get("warehouse_code", "")),
        size_code=str(row.get("size_code", "")),
        orders_count=int(row.get("orders_count") or 0),
        buyouts_est_count=int(row.get("buyouts_est_count") or 0),
        orders_revenue_rub=q2(Decimal(str(row.get("orders_revenue_rub") or "0"))),
        net_sales_rub=q2(Decimal(str(row.get("net_sales_rub") or "0"))),
        cogs_rub=q2(Decimal(str(row.get("cogs_rub") or "0"))),
        logistics_rub=q2(Decimal(str(row.get("logistics_rub") or "0"))),
        storage_rub=q2(Decimal(str(row.get("storage_rub") or "0"))),
        commission_rub=q2(Decimal(str(row.get("commission_rub") or "0"))),
        fines_rub=q2(Decimal(str(row.get("fines_rub") or "0"))),
        ad_spend_rub=q2(Decimal(str(row.get("ad_spend_rub") or "0"))),
        tax_est_rub=q2(Decimal(str(row.get("tax_est_rub") or "0"))),
    )


def aggregate_pnl(rows: Sequence[PnlRow]) -> PnlTotals:
    """Sum PnlRows deterministically in Decimal and compute exact net profit & margin."""
    orders = 0
    buyouts = 0
    orders_rev = ZERO
    net_sales = ZERO
    cogs = ZERO
    logistics = ZERO
    storage = ZERO
    commission = ZERO
    fines = ZERO
    ad_spend = ZERO
    tax_est = ZERO

    for r in rows:
        orders += r.orders_count
        buyouts += r.buyouts_est_count
        orders_rev += r.orders_revenue_rub
        net_sales += r.net_sales_rub
        cogs += r.cogs_rub
        logistics += r.logistics_rub
        storage += r.storage_rub
        commission += r.commission_rub
        fines += r.fines_rub
        ad_spend += r.ad_spend_rub
        tax_est += r.tax_est_rub

    orders_rev = q2(orders_rev)
    net_sales = q2(net_sales)
    cogs = q2(cogs)
    logistics = q2(logistics)
    storage = q2(storage)
    commission = q2(commission)
    fines = q2(fines)
    ad_spend = q2(ad_spend)
    tax_est = q2(tax_est)

    channel_and_tax = q2(logistics + storage + commission + fines + ad_spend + tax_est)
    net_profit = q2(net_sales - cogs - channel_and_tax)
    net_margin = q4(net_profit / net_sales) if net_sales > ZERO else None

    return PnlTotals(
        row_count=len(rows),
        orders_count=orders,
        buyouts_est_count=buyouts,
        orders_revenue_rub=orders_rev,
        net_sales_rub=net_sales,
        cogs_rub=cogs,
        logistics_rub=logistics,
        storage_rub=storage,
        commission_rub=commission,
        fines_rub=fines,
        ad_spend_rub=ad_spend,
        tax_est_rub=tax_est,
        channel_and_tax_costs_rub=channel_and_tax,
        net_profit_rub=net_profit,
        net_margin_pct=net_margin,
    )


def _totals_field(totals: PnlTotals, component_name: str) -> Decimal:
    field_map = {
        "net_sales": totals.net_sales_rub,
        "cogs": totals.cogs_rub,
        "logistics": totals.logistics_rub,
        "storage": totals.storage_rub,
        "commission": totals.commission_rub,
        "fines": totals.fines_rub,
        "ad_spend": totals.ad_spend_rub,
        "tax_est": totals.tax_est_rub,
    }
    return field_map[component_name]


def _build_components(baseline: PnlTotals, current: PnlTotals) -> tuple[WaterfallComponent, ...]:
    items: list[WaterfallComponent] = []
    for name, label_ru, sign in _COMPONENT_SPECS:
        base_val = _totals_field(baseline, name)
        cur_val = _totals_field(current, name)
        # Revenue growth increases profit (+1); cost growth reduces profit (-1)
        delta_profit_impact = q2(Decimal(sign) * (cur_val - base_val))
        items.append(
            WaterfallComponent(
                name=name,
                label_ru=label_ru,
                baseline_rub=base_val,
                current_rub=cur_val,
                delta_rub=delta_profit_impact,
            )
        )
    return tuple(items)


def _slice_key_for_row(
    row: PnlRow, group_by: WaterfallGroupBy
) -> tuple[str, str | None, str | None, str | None]:
    if group_by == "channel":
        return (row.channel_code, row.channel_code, None, None)
    if group_by == "sku":
        return (row.sku_code, None, row.sku_code, None)
    if group_by == "warehouse":
        return (row.warehouse_code, None, None, row.warehouse_code)
    key = f"{row.channel_code}|{row.sku_code}|{row.warehouse_code}"
    return (key, row.channel_code, row.sku_code, row.warehouse_code)


def compute_pnl_waterfall(
    baseline_rows: Sequence[PnlRow],
    current_rows: Sequence[PnlRow],
    *,
    group_by: WaterfallGroupBy = "channel_sku_warehouse",
) -> WaterfallResult:
    """Compute exact kopek-reconciled Additive P&L Waterfall across periods and slices."""
    baseline_totals = aggregate_pnl(baseline_rows)
    current_totals = aggregate_pnl(current_rows)
    delta_profit = q2(current_totals.net_profit_rub - baseline_totals.net_profit_rub)
    components = _build_components(baseline_totals, current_totals)

    comp_sum = sum((c.delta_rub for c in components), ZERO)
    comp_residual = q2(delta_profit - comp_sum)

    base_buckets: dict[str, list[PnlRow]] = {}
    cur_buckets: dict[str, list[PnlRow]] = {}
    meta: dict[str, tuple[str | None, str | None, str | None]] = {}

    for row in baseline_rows:
        key, ch, sku, wh = _slice_key_for_row(row, group_by)
        base_buckets.setdefault(key, []).append(row)
        meta[key] = (ch, sku, wh)

    for row in current_rows:
        key, ch, sku, wh = _slice_key_for_row(row, group_by)
        cur_buckets.setdefault(key, []).append(row)
        meta[key] = (ch, sku, wh)

    slices: list[WaterfallSlice] = []
    for key in sorted(meta.keys()):
        ch, sku, wh = meta[key]
        b_tot = aggregate_pnl(base_buckets.get(key, ()))
        c_tot = aggregate_pnl(cur_buckets.get(key, ()))
        s_delta = q2(c_tot.net_profit_rub - b_tot.net_profit_rub)
        slices.append(
            WaterfallSlice(
                slice_key=key,
                channel_code=ch,
                sku_code=sku,
                warehouse_code=wh,
                baseline_profit_rub=b_tot.net_profit_rub,
                current_profit_rub=c_tot.net_profit_rub,
                delta_profit_rub=s_delta,
                baseline_margin_pct=b_tot.net_margin_pct,
                current_margin_pct=c_tot.net_margin_pct,
                components=_build_components(b_tot, c_tot),
            )
        )

    # Sort worst profit drops first, deterministic tie-breaker by slice_key
    slices.sort(key=lambda s: (s.delta_profit_rub, s.slice_key))

    slices_sum = sum((s.delta_profit_rub for s in slices), ZERO)
    slices_residual = q2(delta_profit - slices_sum)

    return WaterfallResult(
        group_by=group_by,
        baseline=baseline_totals,
        current=current_totals,
        delta_net_profit_rub=delta_profit,
        components=components,
        slices=tuple(slices),
        reconciliation_residual_rub=comp_residual,
        slices_residual_rub=slices_residual,
    )
