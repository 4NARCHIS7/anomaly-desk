"""Two-tier Circuit Breaker for CSV ingest: hard_blocked vs soft_quarantine (RF promo-aware)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any, Literal

from backend.app.domain.enums import ChannelCode, IngestBatchStatus
from backend.app.domain.promo_calendar import detect_promo_context, match_rf_promo
from backend.app.ingest.parser import ParsedCsvResult

ALLOWED_RF_VAT_PCTS: frozenset[Decimal] = frozenset(
    {
        Decimal("0"),
        Decimal("5"),
        Decimal("7"),
        Decimal("10"),
        Decimal("20"),
        Decimal("22"),
    }
)
SOFT_JUMP_THRESHOLD = Decimal("0.30")
FX_COLLAPSE_RATIO = Decimal("0.15")
ZERO = Decimal("0")
INT32_MAX = 2_147_483_647
MONEY_MAX = Decimal("999999999999.99")  # NUMERIC(14,2)
PCT_MAX = Decimal("9999.9999")  # NUMERIC(8,4)
VOL_L_MAX = Decimal("9999999.999")  # NUMERIC(10,3)


@dataclass(frozen=True, slots=True)
class BaselineStats:
    """28-day median baseline + catalog reference prices for Circuit Breaker checks."""

    sku_cogs_rub: Decimal
    catalog_base_price_rub: Decimal
    median_orders: Decimal | None = None
    median_revenue: Decimal | None = None
    median_avg_price: Decimal | None = None


@dataclass(frozen=True, slots=True)
class BreakerViolation:
    """Structured violation stored inside ingest_batches.breaker_reasons."""

    tier: Literal["hard_blocked", "soft_quarantine"]
    rule_code: str
    row_number: int | None
    field: str | None
    detail: str
    promo_context: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class CircuitBreakerDecision:
    """Final 2-tier Circuit Breaker decision for an uploaded CSV batch."""

    status: IngestBatchStatus
    violations: list[BreakerViolation]
    promo_context: str | None


def _rel_delta(actual: Decimal, baseline: Decimal) -> Decimal:
    return abs(actual - baseline) / baseline


def evaluate_circuit_breaker(
    parsed: ParsedCsvResult,
    *,
    channel_code: ChannelCode,
    channel_expected_vat_pct: Decimal,
    baselines_by_grain: dict[tuple[str, str, str], BaselineStats],
    catalog_by_sku: dict[str, BaselineStats],
) -> CircuitBreakerDecision:
    """Evaluate parsed CSV rows through Tier-1 hard_blocked and Tier-2 soft_quarantine rules."""
    hard_violations: list[BreakerViolation] = [
        BreakerViolation(
            tier="hard_blocked",
            rule_code=issue.rule_code,
            row_number=issue.row_number,
            field=issue.field,
            detail=issue.detail,
        )
        for issue in parsed.structural_issues
    ]

    if not parsed.rows and not hard_violations:
        hard_violations.append(
            BreakerViolation(
                tier="hard_blocked",
                rule_code="EMPTY_CSV",
                row_number=None,
                field=None,
                detail="CSV содержит только заголовок и не содержит строк данных.",
            )
        )

    soft_violations: list[BreakerViolation] = []
    soft_dates = []

    for row in parsed.rows:
        if row.override_op == "delete":
            if row.sku_code not in catalog_by_sku:
                hard_violations.append(
                    BreakerViolation(
                        tier="hard_blocked",
                        rule_code="UNKNOWN_SKU",
                        row_number=row.row_number,
                        field="sku_code",
                        detail=f"Неизвестный SKU {row.sku_code!r} в строке {row.row_number}.",
                    )
                )
            continue

        baseline = baselines_by_grain.get(
            (row.sku_code, row.size_code, row.warehouse_code)
        ) or catalog_by_sku.get(row.sku_code)

        if baseline is None:
            hard_violations.append(
                BreakerViolation(
                    tier="hard_blocked",
                    rule_code="UNKNOWN_SKU",
                    row_number=row.row_number,
                    field="sku_code",
                    detail=f"SKU {row.sku_code!r} отсутствует в каталоге.",
                )
            )
            continue

        # --- Tier 1: Hard Structural / Financial Integrity Checks ---
        nonneg_ints = (
            ("orders_count", row.orders_count),
            ("buyouts_est_count", row.buyouts_est_count),
            ("returns_count", row.returns_count),
            ("stock_qty", row.stock_qty),
        )
        for field_name, int_val in nonneg_ints:
            if int_val is not None and int_val < 0:
                hard_violations.append(
                    BreakerViolation(
                        tier="hard_blocked",
                        rule_code="NEGATIVE_VALUE",
                        row_number=row.row_number,
                        field=field_name,
                        detail=(
                            f"Отрицательное значение {int_val} в поле «{field_name}» "
                            f"(строка {row.row_number})."
                        ),
                    )
                )

        nonneg_decs = (
            ("avg_price_rub", row.avg_price_rub),
            ("orders_revenue_rub", row.orders_revenue_rub),
            ("net_sales_rub", row.net_sales_rub),
            ("cogs_rub", row.cogs_rub),
            ("unit_cogs_rub", row.unit_cogs_rub),
            ("logistics_rub", row.logistics_rub),
            ("storage_rub", row.storage_rub),
            ("commission_rub", row.commission_rub),
            ("fines_rub", row.fines_rub),
            ("ad_spend_rub", row.ad_spend_rub),
            ("tax_est_rub", row.tax_est_rub),
            ("drr_pct", row.drr_pct),
            ("discount_pct", row.discount_pct),
        )
        for field_name, dec_val in nonneg_decs:
            if dec_val is not None and dec_val < ZERO:
                hard_violations.append(
                    BreakerViolation(
                        tier="hard_blocked",
                        rule_code="NEGATIVE_VALUE",
                        row_number=row.row_number,
                        field=field_name,
                        detail=(
                            f"Отрицательное значение {dec_val} в поле «{field_name}» "
                            f"(строка {row.row_number})."
                        ),
                    )
                )

        if row.currency is not None and row.currency != "RUB":
            hard_violations.append(
                BreakerViolation(
                    tier="hard_blocked",
                    rule_code="CURRENCY_MISMATCH",
                    row_number=row.row_number,
                    field="currency",
                    detail=(
                        f"Валюта {row.currency!r} не равна RUB в строке {row.row_number}: "
                        "импорт заблокирован во избежание валютной ошибки."
                    ),
                )
            )

        if row.vat_rate_pct is not None:
            if row.vat_rate_pct not in ALLOWED_RF_VAT_PCTS:
                hard_violations.append(
                    BreakerViolation(
                        tier="hard_blocked",
                        rule_code="VAT_RATE_BREAK",
                        row_number=row.row_number,
                        field="vat_rate_pct",
                        detail=(
                            f"Недопустимая ставка НДС РФ {row.vat_rate_pct}% "
                            f"в строке {row.row_number}."
                        ),
                    )
                )
            elif channel_expected_vat_pct > ZERO and row.vat_rate_pct == ZERO:
                hard_violations.append(
                    BreakerViolation(
                        tier="hard_blocked",
                        rule_code="VAT_RATE_BREAK",
                        row_number=row.row_number,
                        field="vat_rate_pct",
                        detail=(
                            f"НДС обнулён (0%) на облагаемом канале {channel_code.value!r} "
                            f"(ожидалось {channel_expected_vat_pct}%)."
                        ),
                    )
                )

        effective_unit_cogs = (
            row.unit_cogs_rub if row.unit_cogs_rub is not None else baseline.sku_cogs_rub
        )
        if row.avg_price_rub > ZERO:
            if row.avg_price_rub < baseline.catalog_base_price_rub * FX_COLLAPSE_RATIO:
                hard_violations.append(
                    BreakerViolation(
                        tier="hard_blocked",
                        rule_code="CURRENCY_OR_SCALE_BREAK",
                        row_number=row.row_number,
                        field="avg_price_rub",
                        detail=(
                            f"Цена {row.avg_price_rub} ₽ составляет <15% от базовой цены каталога "
                            f"{baseline.catalog_base_price_rub} ₽ "
                            "(возможна валюта EUR/USD/CNY вместо RUB)."
                        ),
                    )
                )
            elif row.avg_price_rub < effective_unit_cogs:
                hard_violations.append(
                    BreakerViolation(
                        tier="hard_blocked",
                        rule_code="PRICE_BELOW_COGS",
                        row_number=row.row_number,
                        field="avg_price_rub",
                        detail=(
                            f"Цена {row.avg_price_rub} ₽ ниже себестоимости "
                            f"{effective_unit_cogs} ₽ в строке {row.row_number}."
                        ),
                    )
                )

        if len(row.size_code) > 16:
            hard_violations.append(
                BreakerViolation(
                    tier="hard_blocked",
                    rule_code="FIELD_TOO_LONG",
                    row_number=row.row_number,
                    field="size_code",
                    detail=f"size_code длиннее 16 символов в строке {row.row_number}.",
                )
            )
        if len(row.warehouse_code) > 64:
            hard_violations.append(
                BreakerViolation(
                    tier="hard_blocked",
                    rule_code="FIELD_TOO_LONG",
                    row_number=row.row_number,
                    field="warehouse_code",
                    detail=f"warehouse_code длиннее 64 символов в строке {row.row_number}.",
                )
            )

        for field_name, int_val in nonneg_ints:
            if int_val is not None and int_val > INT32_MAX:
                hard_violations.append(
                    BreakerViolation(
                        tier="hard_blocked",
                        rule_code="RANGE_VIOLATION",
                        row_number=row.row_number,
                        field=field_name,
                        detail=(
                            f"Значение {int_val} в поле «{field_name}» превышает предел int32 "
                            f"({INT32_MAX}) в строке {row.row_number}."
                        ),
                    )
                )

        money_fields = (
            ("avg_price_rub", row.avg_price_rub),
            ("orders_revenue_rub", row.orders_revenue_rub),
            ("net_sales_rub", row.net_sales_rub),
            ("cogs_rub", row.cogs_rub),
            ("unit_cogs_rub", row.unit_cogs_rub),
            ("logistics_rub", row.logistics_rub),
            ("storage_rub", row.storage_rub),
            ("commission_rub", row.commission_rub),
            ("fines_rub", row.fines_rub),
            ("ad_spend_rub", row.ad_spend_rub),
            ("tax_est_rub", row.tax_est_rub),
        )
        for field_name, dec_val in money_fields:
            if dec_val is not None and dec_val > MONEY_MAX:
                hard_violations.append(
                    BreakerViolation(
                        tier="hard_blocked",
                        rule_code="RANGE_VIOLATION",
                        row_number=row.row_number,
                        field=field_name,
                        detail=(
                            f"Сумма {dec_val} в поле «{field_name}» превышает NUMERIC(14,2) "
                            f"в строке {row.row_number}."
                        ),
                    )
                )
        # Also guard computed orders_count * avg_price_rub against NUMERIC(14,2) overflow
        if (
            row.orders_count >= 0
            and row.avg_price_rub >= ZERO
            and row.orders_count <= INT32_MAX
            and row.avg_price_rub <= MONEY_MAX
            and Decimal(row.orders_count) * row.avg_price_rub > MONEY_MAX
        ):
            hard_violations.append(
                BreakerViolation(
                    tier="hard_blocked",
                    rule_code="RANGE_VIOLATION",
                    row_number=row.row_number,
                    field="orders_revenue_rub",
                    detail=(
                        f"Расчётная выручка (orders × avg_price) превышает NUMERIC(14,2) "
                        f"в строке {row.row_number}."
                    ),
                )
            )
        if row.drr_pct is not None and row.drr_pct > PCT_MAX:
            hard_violations.append(
                BreakerViolation(
                    tier="hard_blocked",
                    rule_code="RANGE_VIOLATION",
                    row_number=row.row_number,
                    field="drr_pct",
                    detail="Поле drr_pct превышает диапазон NUMERIC(8,4).",
                )
            )
        if row.discount_pct is not None and row.discount_pct > Decimal("1"):
            hard_violations.append(
                BreakerViolation(
                    tier="hard_blocked",
                    rule_code="RANGE_VIOLATION",
                    row_number=row.row_number,
                    field="discount_pct",
                    detail="Поле discount_pct должно находиться в диапазоне [0, 1].",
                )
            )

        if row.localization_index is not None and not (
            ZERO <= row.localization_index <= Decimal("1")
        ):
            hard_violations.append(
                BreakerViolation(
                    tier="hard_blocked",
                    rule_code="RANGE_VIOLATION",
                    row_number=row.row_number,
                    field="localization_index",
                    detail="Поле localization_index должно находиться в диапазоне [0, 1].",
                )
            )
        if row.measured_volume_l is not None and not (ZERO < row.measured_volume_l <= VOL_L_MAX):
            hard_violations.append(
                BreakerViolation(
                    tier="hard_blocked",
                    rule_code="RANGE_VIOLATION",
                    row_number=row.row_number,
                    field="measured_volume_l",
                    detail="Поле measured_volume_l должно находиться в диапазоне (0, 9999999.999].",
                )
            )

        # --- Tier 2: Soft Quarantine (>30% jump vs 28-day median, RF promo-calendar aware) ---
        promo = match_rf_promo(row.op_date)
        promo_code = promo.code if promo is not None else None
        promo_note = (
            f" (совпадает с окном акции РФ: {promo.title_ru})"
            if promo is not None
            else " (вне плановых акций РФ)"
        )

        if baseline.median_orders is not None and baseline.median_orders > ZERO:
            orders_delta = _rel_delta(Decimal(row.orders_count), baseline.median_orders)
            if orders_delta > SOFT_JUMP_THRESHOLD:
                soft_dates.append(row.op_date)
                pct_str = f"{(orders_delta * Decimal('100')).quantize(Decimal('0.1'))}%"
                soft_violations.append(
                    BreakerViolation(
                        tier="soft_quarantine",
                        rule_code="ORDERS_JUMP_GT_30PCT",
                        row_number=row.row_number,
                        field="orders_count",
                        detail=(
                            f"Заказы ({row.orders_count} шт.) отклоняются на {pct_str} "
                            f"от 28-дневной медианы {baseline.median_orders}{promo_note}."
                        ),
                        promo_context=promo_code,
                    )
                )

        effective_rev = (
            row.orders_revenue_rub
            if row.orders_revenue_rub is not None
            else Decimal(row.orders_count) * row.avg_price_rub
        )
        if baseline.median_revenue is not None and baseline.median_revenue > ZERO:
            rev_delta = _rel_delta(effective_rev, baseline.median_revenue)
            if rev_delta > SOFT_JUMP_THRESHOLD:
                soft_dates.append(row.op_date)
                pct_str = f"{(rev_delta * Decimal('100')).quantize(Decimal('0.1'))}%"
                soft_violations.append(
                    BreakerViolation(
                        tier="soft_quarantine",
                        rule_code="REVENUE_JUMP_GT_30PCT",
                        row_number=row.row_number,
                        field="orders_revenue_rub",
                        detail=(
                            f"Выручка {effective_rev} ₽ отклоняется на {pct_str} "
                            f"от 28-дневной медианы {baseline.median_revenue} ₽{promo_note}."
                        ),
                        promo_context=promo_code,
                    )
                )

        if baseline.median_avg_price is not None and baseline.median_avg_price > ZERO:
            price_delta = _rel_delta(row.avg_price_rub, baseline.median_avg_price)
            if price_delta > SOFT_JUMP_THRESHOLD:
                soft_dates.append(row.op_date)
                pct_str = f"{(price_delta * Decimal('100')).quantize(Decimal('0.1'))}%"
                soft_violations.append(
                    BreakerViolation(
                        tier="soft_quarantine",
                        rule_code="PRICE_JUMP_GT_30PCT",
                        row_number=row.row_number,
                        field="avg_price_rub",
                        detail=(
                            f"Средняя цена {row.avg_price_rub} ₽ отклоняется на {pct_str} "
                            f"от 28-дневной медианы {baseline.median_avg_price} ₽{promo_note}."
                        ),
                        promo_context=promo_code,
                    )
                )

    if hard_violations:
        return CircuitBreakerDecision(
            status=IngestBatchStatus.HARD_BLOCKED,
            violations=hard_violations,
            promo_context=None,
        )

    if soft_violations:
        return CircuitBreakerDecision(
            status=IngestBatchStatus.SOFT_QUARANTINE,
            violations=soft_violations,
            promo_context=detect_promo_context(soft_dates),
        )

    return CircuitBreakerDecision(
        status=IngestBatchStatus.ACCEPTED,
        violations=[],
        promo_context=detect_promo_context(r.op_date for r in parsed.rows),
    )
