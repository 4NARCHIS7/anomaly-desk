"""Robust Day-of-Week MAD detector with MAD=0 IQR/floor guard, OOS & RF promo handling."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Literal

from backend.app.analytics.decimal_utils import ZERO, decimal_iqr, decimal_mad, q4
from backend.app.domain.promo_calendar import match_rf_promo

MadStatus = Literal["ok", "anomaly", "promo_expected", "oos_skipped", "insufficient_history"]
BaselineMode = Literal["dow", "none"]
ScaleSource = Literal["mad", "iqr_fallback", "floor", "none"]
Direction = Literal["up", "down", "neutral"]

MAD_NORMAL_FACTOR = Decimal("1.4826")
IQR_NORMAL_DIVISOR = Decimal("1.3490")

DEFAULT_METRIC_ABS_FLOORS: dict[str, Decimal] = {
    "net_profit": Decimal("150.00"),
    "net_sales_rub": Decimal("500.00"),
    "logistics_per_unit": Decimal("12.00"),
    "buyout_rate": Decimal("0.0350"),
    "orders_count": Decimal("2.50"),
    "avg_price_rub": Decimal("50.00"),
    "ad_spend_rub": Decimal("150.00"),
    "drr_pct": Decimal("0.0250"),
}

# Metrics that legitimately shift up/down within expected bounds during planned RF promo windows
_PROMO_VOLUME_METRICS = frozenset({"orders_count", "net_sales_rub", "ad_spend_rub"})
_PROMO_PRICE_OR_PROFIT_METRICS = frozenset({"net_profit", "avg_price_rub", "drr_pct"})


@dataclass(frozen=True, slots=True)
class DailyPoint:
    """Single daily observation for a time series."""

    op_date: date
    value: Decimal
    is_oos: bool = False


@dataclass(frozen=True, slots=True)
class MadDowConfig:
    """Tunable deterministic thresholds for MAD/DOW detection."""

    min_dow_points: int = 4
    z_threshold: Decimal = Decimal("3.5000")
    rel_floor: Decimal = Decimal("0.0800")
    promo_uplift_tolerance: Decimal = Decimal("1.35")
    metric_abs_floors: dict[str, Decimal] = field(
        default_factory=lambda: dict(DEFAULT_METRIC_ABS_FLOORS)
    )


@dataclass(frozen=True, slots=True)
class MadDowEvaluation:
    """Result of robust MAD/DOW evaluation for a single date."""

    op_date: date
    metric: str
    observed_value: Decimal
    status: MadStatus
    is_anomaly: bool
    is_promo_expected: bool
    promo_code: str | None
    baseline_n: int
    baseline_mode: BaselineMode
    baseline_median: Decimal | None
    raw_mad: Decimal | None
    raw_iqr: Decimal | None
    effective_scale: Decimal | None
    scale_source: ScaleSource
    robust_z: Decimal | None
    direction: Direction


def _is_legitimate_promo_shift(
    *,
    metric: str,
    observed: Decimal,
    baseline_median: Decimal,
    expected_mult: Decimal,
    tolerance: Decimal,
) -> bool:
    """Return True when an anomaly on an RF promo date fits planned promo behavior."""
    if baseline_median <= ZERO:
        return False

    if metric in _PROMO_VOLUME_METRICS:
        # Legitimate promo spikes increase orders/sales/ads within expected_mult * tolerance
        upper_bound = baseline_median * expected_mult * tolerance
        return baseline_median <= observed <= upper_bound

    if metric == "net_profit":
        # Planned promos (11.11 / Black Friday) keep profit positive and within scaled uplift
        upper_bound = baseline_median * expected_mult * tolerance
        lower_bound = baseline_median * Decimal("0.45")
        return observed > ZERO and lower_bound <= observed <= upper_bound

    if metric == "avg_price_rub":
        # Planned 11.11 / Black Friday promos trim price ~5-18% vs normal baseline
        return baseline_median * Decimal("0.80") <= observed <= baseline_median * Decimal("1.05")

    if metric == "drr_pct":
        return observed <= baseline_median * Decimal("1.50")

    return False


def evaluate_point_mad_dow(
    history: Sequence[DailyPoint],
    target: DailyPoint,
    *,
    metric: str,
    config: MadDowConfig | None = None,
) -> MadDowEvaluation:
    """Evaluate a target daily point against strictly prior non-OOS, non-promo history."""
    cfg = config or MadDowConfig()
    promo = match_rf_promo(target.op_date)
    promo_code = promo.code if promo is not None else None

    if target.is_oos:
        return MadDowEvaluation(
            op_date=target.op_date,
            metric=metric,
            observed_value=target.value,
            status="oos_skipped",
            is_anomaly=False,
            is_promo_expected=False,
            promo_code=promo_code,
            baseline_n=0,
            baseline_mode="none",
            baseline_median=None,
            raw_mad=None,
            raw_iqr=None,
            effective_scale=None,
            scale_source="none",
            robust_z=None,
            direction="neutral",
        )

    # Filter strictly prior history excluding OOS rows and planned RF promo peaks
    eligible = [
        pt
        for pt in history
        if pt.op_date < target.op_date and not pt.is_oos and match_rf_promo(pt.op_date) is None
    ]
    target_dow = target.op_date.weekday()
    dow_values = [pt.value for pt in eligible if pt.op_date.weekday() == target_dow]

    if len(dow_values) < cfg.min_dow_points:
        return MadDowEvaluation(
            op_date=target.op_date,
            metric=metric,
            observed_value=target.value,
            status="insufficient_history",
            is_anomaly=False,
            is_promo_expected=False,
            promo_code=promo_code,
            baseline_n=len(dow_values),
            baseline_mode="none",
            baseline_median=None,
            raw_mad=None,
            raw_iqr=None,
            effective_scale=None,
            scale_source="none",
            robust_z=None,
            direction="neutral",
        )

    baseline_values = dow_values
    baseline_mode: BaselineMode = "dow"

    med, raw_mad = decimal_mad(baseline_values)
    raw_iqr = decimal_iqr(baseline_values)

    mad_scale = MAD_NORMAL_FACTOR * raw_mad
    iqr_scale = raw_iqr / IQR_NORMAL_DIVISOR

    abs_floor = cfg.metric_abs_floors.get(metric, Decimal("1.00"))
    floor_scale = max(abs(med) * cfg.rel_floor, abs_floor)

    if raw_mad > ZERO:
        candidate_scale = mad_scale
        candidate_source: ScaleSource = "mad"
    elif raw_iqr > ZERO:
        candidate_scale = iqr_scale
        candidate_source = "iqr_fallback"
    else:
        candidate_scale = ZERO
        candidate_source = "floor"

    if candidate_scale < floor_scale:
        effective_scale = floor_scale
        scale_source: ScaleSource = "floor"
    else:
        effective_scale = candidate_scale
        scale_source = candidate_source

    diff = target.value - med
    robust_z = q4(diff / effective_scale)
    direction: Direction = "up" if diff > ZERO else ("down" if diff < ZERO else "neutral")

    exceeds_threshold = abs(robust_z) >= cfg.z_threshold
    if not exceeds_threshold:
        return MadDowEvaluation(
            op_date=target.op_date,
            metric=metric,
            observed_value=target.value,
            status="ok",
            is_anomaly=False,
            is_promo_expected=False,
            promo_code=promo_code,
            baseline_n=len(baseline_values),
            baseline_mode=baseline_mode,
            baseline_median=q4(med),
            raw_mad=q4(raw_mad),
            raw_iqr=q4(raw_iqr),
            effective_scale=q4(effective_scale),
            scale_source=scale_source,
            robust_z=robust_z,
            direction=direction,
        )

    # Suppress planned RF promo spikes (11.11 / Black Friday / 23.02 / 08.03)
    if promo is not None and _is_legitimate_promo_shift(
        metric=metric,
        observed=target.value,
        baseline_median=med,
        expected_mult=promo.expected_volume_multiplier,
        tolerance=cfg.promo_uplift_tolerance,
    ):
        return MadDowEvaluation(
            op_date=target.op_date,
            metric=metric,
            observed_value=target.value,
            status="promo_expected",
            is_anomaly=False,
            is_promo_expected=True,
            promo_code=promo.code,
            baseline_n=len(baseline_values),
            baseline_mode=baseline_mode,
            baseline_median=q4(med),
            raw_mad=q4(raw_mad),
            raw_iqr=q4(raw_iqr),
            effective_scale=q4(effective_scale),
            scale_source=scale_source,
            robust_z=robust_z,
            direction=direction,
        )

    return MadDowEvaluation(
        op_date=target.op_date,
        metric=metric,
        observed_value=target.value,
        status="anomaly",
        is_anomaly=True,
        is_promo_expected=False,
        promo_code=promo_code,
        baseline_n=len(baseline_values),
        baseline_mode=baseline_mode,
        baseline_median=q4(med),
        raw_mad=q4(raw_mad),
        raw_iqr=q4(raw_iqr),
        effective_scale=q4(effective_scale),
        scale_source=scale_source,
        robust_z=robust_z,
        direction=direction,
    )


def scan_series_mad_dow(
    points: Sequence[DailyPoint],
    *,
    metric: str,
    eval_start: date | None = None,
    config: MadDowConfig | None = None,
) -> list[MadDowEvaluation]:
    """Walk forward chronologically over a daily series with zero future leakage."""
    ordered = sorted(points, key=lambda pt: pt.op_date)
    results: list[MadDowEvaluation] = []
    for idx, pt in enumerate(ordered):
        if eval_start is not None and pt.op_date < eval_start:
            continue
        results.append(evaluate_point_mad_dow(ordered[:idx], pt, metric=metric, config=config))
    return results
