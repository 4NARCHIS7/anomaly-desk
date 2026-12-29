"""3-factor Shapley revenue decomposition (Orders x AOV x BuyoutRate, 3!=6 permutations)."""

from __future__ import annotations

import itertools
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from backend.app.analytics.decimal_utils import FOUR_PLACES, ZERO, q2, q4
from backend.app.analytics.waterfall import PnlRow

ShapleyDriver = Literal["orders", "aov", "buyout_rate", "none"]

_SIX = Decimal("6")
_ZERO_RATE = Decimal("0.0000")


@dataclass(frozen=True, slots=True)
class RevenuePeriodInput:
    """Aggregated revenue inputs for one period."""

    orders_count: int
    buyouts_est_count: int
    orders_revenue_rub: Decimal
    net_sales_rub: Decimal

    @classmethod
    def from_pnl_rows(cls, rows: Sequence[PnlRow]) -> RevenuePeriodInput:
        orders = sum(r.orders_count for r in rows)
        buyouts = sum(r.buyouts_est_count for r in rows)
        orders_rev = q2(sum((r.orders_revenue_rub for r in rows), ZERO))
        net_sales = q2(sum((r.net_sales_rub for r in rows), ZERO))
        return cls(
            orders_count=orders,
            buyouts_est_count=buyouts,
            orders_revenue_rub=orders_rev,
            net_sales_rub=net_sales,
        )


@dataclass(frozen=True, slots=True)
class ShapleyResult:
    """Exact 3-factor Shapley revenue decomposition reconciled to 0.00 RUB."""

    baseline_orders: int
    current_orders: int
    baseline_aov_rub: Decimal
    current_aov_rub: Decimal
    baseline_buyout_rate: Decimal
    current_buyout_rate: Decimal
    baseline_model_revenue_rub: Decimal
    current_model_revenue_rub: Decimal
    delta_model_rub: Decimal
    phi_orders_rub: Decimal
    phi_aov_rub: Decimal
    phi_buyout_rub: Decimal
    reconciliation_residual_rub: Decimal
    baseline_actual_net_sales_rub: Decimal
    current_actual_net_sales_rub: Decimal
    actual_net_sales_delta_rub: Decimal
    mix_price_residual_rub: Decimal
    dominant_driver: ShapleyDriver


def _extract_factors(period: RevenuePeriodInput) -> tuple[Decimal, Decimal, Decimal]:
    """Return full-precision (orders, aov, buyout_rate), safe when orders == 0."""
    orders = Decimal(period.orders_count)
    if period.orders_count <= 0:
        return (Decimal("0"), Decimal("0"), Decimal("0"))
    aov = period.orders_revenue_rub / orders
    buyout_rate = Decimal(period.buyouts_est_count) / orders
    return (orders, aov, buyout_rate)


def _revenue_fn(state: tuple[Decimal, Decimal, Decimal]) -> Decimal:
    return state[0] * state[1] * state[2]


def compute_shapley_revenue(
    baseline: RevenuePeriodInput,
    current: RevenuePeriodInput,
) -> ShapleyResult:
    """Decompose Δ(O * A * B) across all 3! = 6 permutations strictly in Decimal."""
    f0 = _extract_factors(baseline)
    f1 = _extract_factors(current)

    totals_exact = [Decimal("0"), Decimal("0"), Decimal("0")]
    for perm in itertools.permutations((0, 1, 2)):
        state = [f0[0], f0[1], f0[2]]
        prev_val = _revenue_fn((state[0], state[1], state[2]))
        for idx in perm:
            state[idx] = f1[idx]
            next_val = _revenue_fn((state[0], state[1], state[2]))
            totals_exact[idx] += next_val - prev_val
            prev_val = next_val

    exact_phis = [t / _SIX for t in totals_exact]

    base_model_rub = q2(_revenue_fn(f0))
    cur_model_rub = q2(_revenue_fn(f1))
    delta_model_rub = q2(cur_model_rub - base_model_rub)

    quantized = [q2(p) for p in exact_phis]
    rounding_diff = q2(delta_model_rub - (quantized[0] + quantized[1] + quantized[2]))

    # Absorb <= 0.02 kopek quantization residue into the largest-magnitude factor
    if rounding_diff != ZERO:
        dominant_idx = max(range(3), key=lambda i: abs(exact_phis[i]))
        quantized[dominant_idx] = q2(quantized[dominant_idx] + rounding_diff)

    phi_orders, phi_aov, phi_buyout = quantized[0], quantized[1], quantized[2]
    residual = q2(delta_model_rub - (phi_orders + phi_aov + phi_buyout))

    actual_delta = q2(current.net_sales_rub - baseline.net_sales_rub)
    mix_residual = q2(actual_delta - delta_model_rub)

    driver_pairs: tuple[tuple[ShapleyDriver, Decimal], ...] = (
        ("orders", phi_orders),
        ("aov", phi_aov),
        ("buyout_rate", phi_buyout),
    )
    if all(v == ZERO for _, v in driver_pairs):
        dominant_driver: ShapleyDriver = "none"
    else:
        dominant_driver = max(driver_pairs, key=lambda item: abs(item[1]))[0]

    return ShapleyResult(
        baseline_orders=baseline.orders_count,
        current_orders=current.orders_count,
        baseline_aov_rub=q2(f0[1]),
        current_aov_rub=q2(f1[1]),
        baseline_buyout_rate=(
            q4(f0[2]) if baseline.orders_count > 0 else _ZERO_RATE.quantize(FOUR_PLACES)
        ),
        current_buyout_rate=(
            q4(f1[2]) if current.orders_count > 0 else _ZERO_RATE.quantize(FOUR_PLACES)
        ),
        baseline_model_revenue_rub=base_model_rub,
        current_model_revenue_rub=cur_model_rub,
        delta_model_rub=delta_model_rub,
        phi_orders_rub=phi_orders,
        phi_aov_rub=phi_aov,
        phi_buyout_rub=phi_buyout,
        reconciliation_residual_rub=residual,
        baseline_actual_net_sales_rub=q2(baseline.net_sales_rub),
        current_actual_net_sales_rub=q2(current.net_sales_rub),
        actual_net_sales_delta_rub=actual_delta,
        mix_price_residual_rub=mix_residual,
        dominant_driver=dominant_driver,
    )
