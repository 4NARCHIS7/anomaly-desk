"""Idempotent 90-day RF dataset generator (WB, Ozon, B2B-1C) with 5 anomalies + 1 Abstention.

All monetary calculations strictly use Decimal with ROUND_HALF_UP (zero float).
"""

from __future__ import annotations

import random
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.domain.enums import (
    ActorChannel,
    AnomalyKind,
    AnomalySeverity,
    AnomalyStatus,
    ChannelCode,
    OpsEventType,
    ProposedAction,
    TicketKind,
)
from backend.app.domain.promo_calendar import match_rf_promo
from backend.app.models import (
    Anomaly,
    AnomalyAuditLog,
    Channel,
    CustomerReview,
    DailyOps,
    OpsEvent,
    Sku,
    WeeklySettlement,
)

SEED_START_DATE = date(2026, 9, 29)
SEED_END_DATE = date(2026, 12, 27)  # Exactly 90 calendar days, includes 11.11 and Black Friday
PRNG_SEED = 20261229

TWO_PLACES = Decimal("0.01")
FOUR_PLACES = Decimal("0.0001")
THREE_PLACES = Decimal("0.001")
ZERO = Decimal("0.00")

# Day-of-week demand multipliers (Monday=0 .. Sunday=6)
DOW_FACTORS: tuple[Decimal, ...] = (
    Decimal("0.94"),
    Decimal("0.98"),
    Decimal("1.02"),
    Decimal("1.05"),
    Decimal("1.12"),
    Decimal("1.16"),
    Decimal("1.08"),
)


def q2(value: Decimal) -> Decimal:
    """Quantize monetary values to kopeks (NUMERIC(14,2))."""
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def q4(value: Decimal) -> Decimal:
    """Quantize rates/ratios to 4 decimal places."""
    return value.quantize(FOUR_PLACES, rounding=ROUND_HALF_UP)


def q3(value: Decimal) -> Decimal:
    """Quantize volumes in liters to 3 decimal places."""
    return value.quantize(THREE_PLACES, rounding=ROUND_HALF_UP)


@dataclass(frozen=True, slots=True)
class SeriesSpec:
    """Active (channel, sku, size, warehouse) operational time series."""

    channel_code: str
    sku_code: str
    size_code: str
    warehouse_code: str
    base_daily_orders: int
    base_buyout_rate: Decimal
    base_commission_rate: Decimal
    base_logistics_per_unit: Decimal
    base_storage_per_day: Decimal
    base_drr_pct: Decimal
    base_stock: int
    base_localization: Decimal | None


@dataclass(frozen=True, slots=True)
class SeedDataset:
    """Pure in-memory deterministic dataset ready for inspection or DB upsert."""

    channels: list[dict[str, Any]]
    skus: list[dict[str, Any]]
    daily_ops: list[dict[str, Any]]
    weekly_settlements: list[dict[str, Any]]
    ops_events: list[dict[str, Any]]
    customer_reviews: list[dict[str, Any]]
    anomalies: list[dict[str, Any]]


@dataclass(frozen=True, slots=True)
class SeedSummary:
    """Counts persisted by seed_database()."""

    channels: int
    skus: int
    daily_ops: int
    weekly_settlements: int
    ops_events: int
    customer_reviews: int
    anomalies: int
    audit_logs_created: int


def _channel_rows() -> list[dict[str, Any]]:
    return [
        {
            "code": ChannelCode.WB.value,
            "name": "Wildberries",
            "settlement_lag_days": 14,
            "tax_scheme": "usn_income_vat5",
            "tax_rate": Decimal("0.0600"),
            "vat_rate": Decimal("0.0500"),
            "currency": "RUB",
        },
        {
            "code": ChannelCode.OZON.value,
            "name": "Ozon",
            "settlement_lag_days": 14,
            "tax_scheme": "usn_income_vat5",
            "tax_rate": Decimal("0.0600"),
            "vat_rate": Decimal("0.0500"),
            "currency": "RUB",
        },
        {
            "code": ChannelCode.B2B_1C.value,
            "name": "B2B-Опт (1С)",
            "settlement_lag_days": 0,
            "tax_scheme": "osno_vat20",
            "tax_rate": Decimal("0.0000"),
            "vat_rate": Decimal("0.2000"),
            "currency": "RUB",
        },
    ]


def _sku_rows() -> list[dict[str, Any]]:
    return [
        {
            "sku_code": "NT-HD-001",
            "title": "Худи оверсайз флис графит",
            "category": "Худи",
            "cogs_rub": Decimal("1150.00"),
            "base_retail_price_rub": Decimal("3490.00"),
            "base_b2b_price_rub": Decimal("1890.00"),
            "declared_length_cm": Decimal("25.00"),
            "declared_width_cm": Decimal("20.00"),
            "declared_height_cm": Decimal("4.00"),
            "declared_volume_l": Decimal("2.000"),
            "core_sizes": ["M", "L"],
            "is_active": True,
        },
        {
            "sku_code": "NT-SW-002",
            "title": "Свитшот хлопковый базовый крем",
            "category": "Свитшоты",
            "cogs_rub": Decimal("820.00"),
            "base_retail_price_rub": Decimal("2690.00"),
            "base_b2b_price_rub": Decimal("1420.00"),
            "declared_length_cm": Decimal("24.00"),
            "declared_width_cm": Decimal("18.00"),
            "declared_height_cm": Decimal("4.00"),
            "declared_volume_l": Decimal("1.728"),
            "core_sizes": ["M", "L"],
            "is_active": True,
        },
        {
            "sku_code": "NT-JK-003",
            "title": "Куртка-рубашка утеплённая хаки",
            "category": "Верхняя одежда",
            "cogs_rub": Decimal("1950.00"),
            "base_retail_price_rub": Decimal("5490.00"),
            "base_b2b_price_rub": Decimal("3100.00"),
            "declared_length_cm": Decimal("32.00"),
            "declared_width_cm": Decimal("25.00"),
            "declared_height_cm": Decimal("6.00"),
            "declared_volume_l": Decimal("4.800"),
            "core_sizes": ["M", "L"],
            "is_active": True,
        },
        {
            "sku_code": "NT-TR-004",
            "title": "Брюки карго трикотажные чёрные",
            "category": "Брюки",
            "cogs_rub": Decimal("980.00"),
            "base_retail_price_rub": Decimal("3190.00"),
            "base_b2b_price_rub": Decimal("1680.00"),
            "declared_length_cm": Decimal("26.00"),
            "declared_width_cm": Decimal("20.00"),
            "declared_height_cm": Decimal("4.00"),
            "declared_volume_l": Decimal("2.080"),
            "core_sizes": ["M", "L"],
            "is_active": True,
        },
        {
            "sku_code": "NT-KN-005",
            "title": "Джемпер шерстяной меланж опт",
            "category": "Трикотаж",
            "cogs_rub": Decimal("1480.00"),
            "base_retail_price_rub": Decimal("4290.00"),
            "base_b2b_price_rub": Decimal("2250.00"),
            "declared_length_cm": Decimal("28.00"),
            "declared_width_cm": Decimal("22.00"),
            "declared_height_cm": Decimal("4.00"),
            "declared_volume_l": Decimal("2.464"),
            "core_sizes": ["LOT"],
            "is_active": True,
        },
        {
            "sku_code": "NT-TS-006",
            "title": "Лонгслив плотный хлопок антрацит",
            "category": "Базовый слой",
            "cogs_rub": Decimal("540.00"),
            "base_retail_price_rub": Decimal("1890.00"),
            "base_b2b_price_rub": Decimal("980.00"),
            "declared_length_cm": Decimal("22.00"),
            "declared_width_cm": Decimal("16.00"),
            "declared_height_cm": Decimal("3.00"),
            "declared_volume_l": Decimal("1.056"),
            "core_sizes": ["M", "L"],
            "is_active": True,
        },
    ]


def _series_specs() -> list[SeriesSpec]:
    specs: list[SeriesSpec] = []

    # NT-HD-001: WB Koledino (4 sizes, phantom dims 2.0 -> 8.5L), WB Kazan (control), B2B
    for size, orders in (("S", 14), ("M", 26), ("L", 24), ("XL", 12)):
        specs.append(
            SeriesSpec(
                channel_code="wb",
                sku_code="NT-HD-001",
                size_code=size,
                warehouse_code="koledino",
                base_daily_orders=orders,
                base_buyout_rate=Decimal("0.7900"),
                base_commission_rate=Decimal("0.2150"),
                base_logistics_per_unit=Decimal("118.00"),
                base_storage_per_day=Decimal("32.00"),
                base_drr_pct=Decimal("0.0850"),
                base_stock=220,
                base_localization=Decimal("0.8400"),
            )
        )
    for size, orders in (("M", 16), ("L", 15)):
        specs.append(
            SeriesSpec(
                channel_code="wb",
                sku_code="NT-HD-001",
                size_code=size,
                warehouse_code="kazan",
                base_daily_orders=orders,
                base_buyout_rate=Decimal("0.8000"),
                base_commission_rate=Decimal("0.2150"),
                base_logistics_per_unit=Decimal("112.00"),
                base_storage_per_day=Decimal("26.00"),
                base_drr_pct=Decimal("0.0800"),
                base_stock=180,
                base_localization=Decimal("0.8600"),
            )
        )
    specs.append(
        SeriesSpec(
            channel_code="b2b_1c",
            sku_code="NT-HD-001",
            size_code="LOT",
            warehouse_code="b2b_main_1c",
            base_daily_orders=18,
            base_buyout_rate=Decimal("0.9800"),
            base_commission_rate=Decimal("0.0000"),
            base_logistics_per_unit=Decimal("35.00"),
            base_storage_per_day=Decimal("18.00"),
            base_drr_pct=Decimal("0.0000"),
            base_stock=600,
            base_localization=None,
        )
    )

    # NT-SW-002: WB Koledino (4 sizes, defective size L) + WB Elektrostal (control)
    for size, orders in (("S", 12), ("M", 22), ("L", 22), ("XL", 10)):
        specs.append(
            SeriesSpec(
                channel_code="wb",
                sku_code="NT-SW-002",
                size_code=size,
                warehouse_code="koledino",
                base_daily_orders=orders,
                base_buyout_rate=Decimal("0.7800"),
                base_commission_rate=Decimal("0.2100"),
                base_logistics_per_unit=Decimal("108.00"),
                base_storage_per_day=Decimal("24.00"),
                base_drr_pct=Decimal("0.0750"),
                base_stock=200,
                base_localization=Decimal("0.8500"),
            )
        )
    for size, orders in (("M", 14), ("L", 14)):
        specs.append(
            SeriesSpec(
                channel_code="wb",
                sku_code="NT-SW-002",
                size_code=size,
                warehouse_code="elektrostal",
                base_daily_orders=orders,
                base_buyout_rate=Decimal("0.7900"),
                base_commission_rate=Decimal("0.2100"),
                base_logistics_per_unit=Decimal("104.00"),
                base_storage_per_day=Decimal("20.00"),
                base_drr_pct=Decimal("0.0720"),
                base_stock=160,
                base_localization=Decimal("0.8700"),
            )
        )

    # NT-JK-003: Ozon Khorugvino (auto-promo + localization drop -> negative margin) + Ozon Ekb
    for size, orders in (("M", 15), ("L", 16), ("XL", 11)):
        specs.append(
            SeriesSpec(
                channel_code="ozon",
                sku_code="NT-JK-003",
                size_code=size,
                warehouse_code="ozon_khorugvino",
                base_daily_orders=orders,
                base_buyout_rate=Decimal("0.8100"),
                base_commission_rate=Decimal("0.2200"),
                base_logistics_per_unit=Decimal("175.00"),
                base_storage_per_day=Decimal("42.00"),
                base_drr_pct=Decimal("0.0950"),
                base_stock=150,
                base_localization=Decimal("0.8600"),
            )
        )
    for size, orders in (("M", 10), ("L", 10)):
        specs.append(
            SeriesSpec(
                channel_code="ozon",
                sku_code="NT-JK-003",
                size_code=size,
                warehouse_code="ozon_ekb",
                base_daily_orders=orders,
                base_buyout_rate=Decimal("0.8200"),
                base_commission_rate=Decimal("0.2200"),
                base_logistics_per_unit=Decimal("170.00"),
                base_storage_per_day=Decimal("36.00"),
                base_drr_pct=Decimal("0.0880"),
                base_stock=130,
                base_localization=Decimal("0.8800"),
            )
        )

    # NT-TR-004: WB Kazan (zombie ads on OOS M/L) + WB Elektrostal (control)
    for size, orders in (("S", 11), ("M", 20), ("L", 19), ("XL", 9)):
        specs.append(
            SeriesSpec(
                channel_code="wb",
                sku_code="NT-TR-004",
                size_code=size,
                warehouse_code="kazan",
                base_daily_orders=orders,
                base_buyout_rate=Decimal("0.7700"),
                base_commission_rate=Decimal("0.2150"),
                base_logistics_per_unit=Decimal("114.00"),
                base_storage_per_day=Decimal("25.00"),
                base_drr_pct=Decimal("0.0900"),
                base_stock=175,
                base_localization=Decimal("0.8300"),
            )
        )
    for size, orders in (("M", 12), ("L", 12)):
        specs.append(
            SeriesSpec(
                channel_code="wb",
                sku_code="NT-TR-004",
                size_code=size,
                warehouse_code="elektrostal",
                base_daily_orders=orders,
                base_buyout_rate=Decimal("0.7800"),
                base_commission_rate=Decimal("0.2150"),
                base_logistics_per_unit=Decimal("110.00"),
                base_storage_per_day=Decimal("22.00"),
                base_drr_pct=Decimal("0.0850"),
                base_stock=150,
                base_localization=Decimal("0.8600"),
            )
        )

    # NT-KN-005: B2B 1C (4w off-list discount erosion + price < COGS) + Ozon Ekb (control)
    specs.append(
        SeriesSpec(
            channel_code="b2b_1c",
            sku_code="NT-KN-005",
            size_code="LOT",
            warehouse_code="b2b_main_1c",
            base_daily_orders=24,
            base_buyout_rate=Decimal("0.9900"),
            base_commission_rate=Decimal("0.0000"),
            base_logistics_per_unit=Decimal("42.00"),
            base_storage_per_day=Decimal("22.00"),
            base_drr_pct=Decimal("0.0000"),
            base_stock=720,
            base_localization=None,
        )
    )
    for size, orders in (("M", 10), ("L", 10)):
        specs.append(
            SeriesSpec(
                channel_code="ozon",
                sku_code="NT-KN-005",
                size_code=size,
                warehouse_code="ozon_ekb",
                base_daily_orders=orders,
                base_buyout_rate=Decimal("0.8200"),
                base_commission_rate=Decimal("0.2100"),
                base_logistics_per_unit=Decimal("135.00"),
                base_storage_per_day=Decimal("28.00"),
                base_drr_pct=Decimal("0.0800"),
                base_stock=140,
                base_localization=Decimal("0.8600"),
            )
        )

    # NT-TS-006: Ozon Khorugvino (honest Abstention — open cohort buyout lag)
    for size, orders in (("S", 14), ("M", 22), ("L", 20)):
        specs.append(
            SeriesSpec(
                channel_code="ozon",
                sku_code="NT-TS-006",
                size_code=size,
                warehouse_code="ozon_khorugvino",
                base_daily_orders=orders,
                base_buyout_rate=Decimal("0.8200"),
                base_commission_rate=Decimal("0.2000"),
                base_logistics_per_unit=Decimal("92.00"),
                base_storage_per_day=Decimal("16.00"),
                base_drr_pct=Decimal("0.0700"),
                base_stock=260,
                base_localization=Decimal("0.8900"),
            )
        )

    return specs


def _deterministic_noise(rng: random.Random) -> Decimal:
    """Return a gentle bounded Decimal noise factor in [0.94, 1.06]."""
    basis_points = rng.randint(-600, 600)
    return Decimal("1.0000") + Decimal(basis_points) / Decimal("10000")


def _build_daily_ops(
    channels_by_code: dict[str, dict[str, Any]],
    skus_by_code: dict[str, dict[str, Any]],
    specs: list[SeriesSpec],
    rng: random.Random,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    num_days = (SEED_END_DATE - SEED_START_DATE).days + 1

    for day_offset in range(num_days):
        op_date = SEED_START_DATE + timedelta(days=day_offset)
        dow_factor = DOW_FACTORS[op_date.weekday()]
        promo = match_rf_promo(op_date)

        for spec in specs:
            channel = channels_by_code[spec.channel_code]
            sku = skus_by_code[spec.sku_code]
            is_b2b = spec.channel_code == ChannelCode.B2B_1C.value

            base_price = (
                Decimal(sku["base_b2b_price_rub"])
                if is_b2b
                else Decimal(sku["base_retail_price_rub"])
            )
            unit_cogs = Decimal(sku["cogs_rub"])
            discount_pct = Decimal("0.0200") if is_b2b else Decimal("0.0400")
            buyout_rate = spec.base_buyout_rate
            logistics_unit = spec.base_logistics_per_unit
            storage_day = spec.base_storage_per_day
            drr_pct = spec.base_drr_pct
            localization = spec.base_localization
            measured_vol: Decimal | None = None if is_b2b else Decimal(sku["declared_volume_l"])
            fines_rub = ZERO
            stock_qty = max(25, spec.base_stock - (day_offset % 14) * 6)
            is_oos = False

            # Legitimate RF promo calendar peaks (11.11, Black Friday) on retail channels
            volume_mult = dow_factor * _deterministic_noise(rng)
            if not is_b2b and promo is not None:
                volume_mult *= promo.expected_volume_multiplier
                discount_pct = Decimal("0.1100")

            # --- Planted Anomaly 1: Phantom dimensions Koledino (2.0L -> 8.5L) ---
            if (
                spec.channel_code == "wb"
                and spec.sku_code == "NT-HD-001"
                and spec.warehouse_code == "koledino"
                and op_date >= date(2026, 12, 18)
            ):
                measured_vol = Decimal("8.500")
                logistics_unit = Decimal("398.00")  # >3.3x normal 118 RUB
                storage_day = Decimal("196.00")
                fines_rub = Decimal("850.00") if spec.size_code in ("M", "L") else Decimal("420.00")

            # --- Planted Anomaly 2: Defective batch size L on NT-SW-002 (WB Koledino) ---
            if (
                spec.channel_code == "wb"
                and spec.sku_code == "NT-SW-002"
                and spec.warehouse_code == "koledino"
                and spec.size_code == "L"
                and op_date >= date(2026, 11, 30)
            ):
                buyout_rate = Decimal("0.5400")  # -24 pp drop vs 0.78 baseline

            # --- Planted Anomaly 3: Ozon auto-promo + localization drop -> negative margin ---
            if (
                spec.channel_code == "ozon"
                and spec.sku_code == "NT-JK-003"
                and spec.warehouse_code == "ozon_khorugvino"
                and op_date >= date(2026, 12, 16)
            ):
                discount_pct = Decimal("0.3400")  # Steep forced promo price cut
                localization = Decimal("0.4100")  # Collapse from 0.86 -> 0.41
                logistics_unit = Decimal("415.00")  # Heavy non-local logistics surcharge
                drr_pct = Decimal("0.1450")
                volume_mult *= Decimal("1.38")

            # --- Planted Anomaly 4: Zombie ads on OOS core sizes M/L (NT-TR-004 WB Kazan) ---
            is_zombie_ad_row = (
                spec.channel_code == "wb"
                and spec.sku_code == "NT-TR-004"
                and spec.warehouse_code == "kazan"
                and spec.size_code in ("M", "L")
                and op_date >= date(2026, 12, 19)
            )
            if is_zombie_ad_row:
                stock_qty = 0
                is_oos = True

            # --- Planted Anomaly 5: B2B 1C 4-week margin drift + erroneous price < COGS ---
            override_avg_price: Decimal | None = None
            if spec.channel_code == "b2b_1c" and spec.sku_code == "NT-KN-005":
                if date(2026, 11, 30) <= op_date <= date(2026, 12, 6):
                    discount_pct = Decimal("0.0450")
                elif date(2026, 12, 7) <= op_date <= date(2026, 12, 13):
                    discount_pct = Decimal("0.0750")
                elif date(2026, 12, 14) <= op_date <= date(2026, 12, 20):
                    discount_pct = Decimal("0.1050")
                elif date(2026, 12, 21) <= op_date <= date(2026, 12, 24):
                    discount_pct = Decimal("0.1350")
                elif op_date >= date(2026, 12, 25):
                    # Erroneous 1C price row below COGS (1190 < 1480)
                    override_avg_price = Decimal("1190.00")
                    discount_pct = q4(Decimal("1.0000") - override_avg_price / base_price)

            avg_price = (
                override_avg_price
                if override_avg_price is not None
                else q2(base_price * (Decimal("1.0000") - discount_pct))
            )

            if is_zombie_ad_row:
                orders_count = 0
                buyouts_est = 0
                returns_count = 1
            else:
                # B2B ships mostly weekdays
                if is_b2b and op_date.weekday() >= 5:
                    orders_count = max(2, int(Decimal(spec.base_daily_orders) * Decimal("0.20")))
                else:
                    orders_count = max(
                        1,
                        int((Decimal(spec.base_daily_orders) * volume_mult).to_integral_value()),
                    )
                buyouts_est = max(
                    0,
                    min(
                        orders_count,
                        int((Decimal(orders_count) * buyout_rate).to_integral_value()),
                    ),
                )
                returns_count = orders_count - buyouts_est

            orders_revenue = q2(Decimal(orders_count) * avg_price)
            net_sales = q2(Decimal(buyouts_est) * avg_price)
            cogs_total = q2(Decimal(buyouts_est) * unit_cogs)
            # Logistics billed on ordered units + return reverse leg
            logistics_total = q2(
                Decimal(orders_count) * logistics_unit
                + Decimal(returns_count) * (Decimal("50.00") if not is_b2b else Decimal("20.00"))
            )
            commission_total = q2(net_sales * spec.base_commission_rate)

            if is_zombie_ad_row:
                ad_spend = Decimal("3850.00")
                drr_effective = Decimal("9.9999")
            else:
                ad_spend = q2(orders_revenue * drr_pct)
                drr_effective = q4(ad_spend / net_sales) if net_sales > ZERO else ZERO

            tax_rate = Decimal(channel["tax_rate"])
            vat_rate = Decimal(channel["vat_rate"])
            # Approximate USN + VAT or OSNO VAT impact deterministically in Decimal
            if is_b2b:
                gross_margin = max(ZERO, net_sales - cogs_total)
                tax_est = q2(gross_margin * vat_rate / (Decimal("1.0000") + vat_rate))
            else:
                tax_est = q2(net_sales * (tax_rate + vat_rate))

            rows.append(
                {
                    "op_date": op_date,
                    "channel_code": spec.channel_code,
                    "sku_code": spec.sku_code,
                    "size_code": spec.size_code,
                    "warehouse_code": spec.warehouse_code,
                    "orders_count": orders_count,
                    "buyouts_est_count": buyouts_est,
                    "returns_count": returns_count,
                    "orders_revenue_rub": orders_revenue,
                    "net_sales_rub": net_sales,
                    "cogs_rub": cogs_total,
                    "logistics_rub": logistics_total,
                    "storage_rub": q2(storage_day),
                    "commission_rub": commission_total,
                    "fines_rub": q2(fines_rub),
                    "ad_spend_rub": ad_spend,
                    "tax_est_rub": tax_est,
                    "stock_qty": stock_qty,
                    "is_oos": is_oos,
                    "localization_index": q4(localization) if localization is not None else None,
                    "measured_volume_l": q3(measured_vol) if measured_vol is not None else None,
                    "drr_pct": drr_effective,
                    "avg_price_rub": avg_price,
                    "discount_pct": q4(discount_pct),
                }
            )
    return rows


def _monday_of(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _build_weekly_settlements(
    channels_by_code: dict[str, dict[str, Any]],
    daily_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Aggregate Contour 1 rows into Contour 2 weekly cohorts respecting 14-21d buyout lag."""
    buckets: dict[tuple[date, str, str, str, str], list[dict[str, Any]]] = {}
    for row in daily_rows:
        cohort_week = _monday_of(row["op_date"])
        key = (
            cohort_week,
            row["channel_code"],
            row["sku_code"],
            row["size_code"],
            row["warehouse_code"],
        )
        buckets.setdefault(key, []).append(row)

    settlements: list[dict[str, Any]] = []
    for (cohort_week, channel_code, sku_code, size_code, warehouse_code), group in sorted(
        buckets.items()
    ):
        lag_days = int(channels_by_code[channel_code]["settlement_lag_days"])
        cohort_end = cohort_week + timedelta(days=6)
        age_days = (SEED_END_DATE - cohort_end).days
        is_closed = True if lag_days == 0 else age_days >= lag_days
        settlement_date = min(SEED_END_DATE, cohort_end + timedelta(days=lag_days))

        ordered_units = sum(int(r["orders_count"]) for r in group)
        full_buyouts = sum(int(r["buyouts_est_count"]) for r in group)
        full_returns = sum(int(r["returns_count"]) for r in group)
        full_sales = sum((Decimal(r["net_sales_rub"]) for r in group), ZERO)
        full_comm = sum((Decimal(r["commission_rub"]) for r in group), ZERO)
        full_log = sum((Decimal(r["logistics_rub"]) for r in group), ZERO)
        full_stor = sum((Decimal(r["storage_rub"]) for r in group), ZERO)
        full_fines = sum((Decimal(r["fines_rub"]) for r in group), ZERO)

        if is_closed:
            settled_buyouts = full_buyouts
            settled_returns = full_returns
            settled_sales = q2(full_sales)
            settled_comm = q2(full_comm)
        else:
            # Open marketplace cohort: only partial early pickups settled so far!
            # For NT-TS-006 (Abstention case), make the incomplete lag clearly visible.
            maturity = Decimal("0.50") if age_days >= 5 else Decimal("0.32")
            settled_buyouts = int((Decimal(full_buyouts) * maturity).to_integral_value())
            settled_returns = int((Decimal(full_returns) * Decimal("0.40")).to_integral_value())
            settled_sales = q2(full_sales * maturity)
            settled_comm = q2(full_comm * maturity)

        buyout_rate = (
            q4(Decimal(settled_buyouts) / Decimal(ordered_units)) if ordered_units > 0 else None
        )
        # Note: payout can legitimately be negative on fine-heavy or open-lag weeks
        settled_payout = q2(settled_sales - settled_comm - full_log - full_stor - full_fines)

        settlements.append(
            {
                "order_cohort_week": cohort_week,
                "settlement_date": settlement_date,
                "channel_code": channel_code,
                "sku_code": sku_code,
                "size_code": size_code,
                "warehouse_code": warehouse_code,
                "is_cohort_closed": is_closed,
                "ordered_units": ordered_units,
                "settled_buyout_units": settled_buyouts,
                "settled_return_units": settled_returns,
                "settled_buyout_rate": buyout_rate,
                "settled_sales_rub": settled_sales,
                "settled_commission_rub": settled_comm,
                "settled_logistics_rub": q2(full_log),
                "settled_storage_rub": q2(full_stor),
                "settled_fines_rub": q2(full_fines),
                "settled_payout_rub": settled_payout,
            }
        )
    return settlements


def _build_ops_events() -> list[dict[str, Any]]:
    def _ts(d: date, hour: int = 10) -> datetime:
        return datetime(d.year, d.month, d.day, hour, 0, tzinfo=UTC)

    return [
        # Planned RF promo calendar events (legitimate spikes)
        {
            "event_date": date(2026, 11, 9),
            "occurred_at": _ts(date(2026, 11, 9), 6),
            "channel_code": "wb",
            "sku_code": None,
            "size_code": None,
            "warehouse_code": None,
            "event_type": OpsEventType.PROMO_CALENDAR.value,
            "actor": "promo_manager",
            "old_value_json": {"discount_pct": "0.0400"},
            "new_value_json": {"discount_pct": "0.1100", "promo": "nov_11"},
            "summary_ru": "Плановый вход в акцию 11.11 на Wildberries со скидкой 11%.",
            "dedup_key": "seed:promo:wb:nov_11:2026",
        },
        {
            "event_date": date(2026, 11, 25),
            "occurred_at": _ts(date(2026, 11, 25), 6),
            "channel_code": "ozon",
            "sku_code": None,
            "size_code": None,
            "warehouse_code": None,
            "event_type": OpsEventType.PROMO_CALENDAR.value,
            "actor": "promo_manager",
            "old_value_json": {"discount_pct": "0.0400"},
            "new_value_json": {"discount_pct": "0.1100", "promo": "black_friday"},
            "summary_ru": "Плановое участие в Чёрной пятнице на Ozon (25–30 ноября).",
            "dedup_key": "seed:promo:ozon:black_friday:2026",
        },
        # Anomaly 1: Phantom dimensions Koledino (2.0L -> 8.5L)
        {
            "event_date": date(2026, 12, 18),
            "occurred_at": _ts(date(2026, 12, 18), 4),
            "channel_code": "wb",
            "sku_code": "NT-HD-001",
            "size_code": None,
            "warehouse_code": "koledino",
            "event_type": OpsEventType.DIMENSION_REMEASURE.value,
            "actor": "wb_warehouse_gate",
            "old_value_json": {
                "volume_l": "2.000",
                "dims_cm": "25x20x4",
                "logistics_unit_rub": "118.00",
            },
            "new_value_json": {
                "volume_l": "8.500",
                "dims_cm": "42x34x6",
                "logistics_unit_rub": "398.00",
            },
            "summary_ru": (
                "Автоперемер на воротах Коледино изменил габариты NT-HD-001 "
                "с 2.0 л до 8.5 л (+325%); тариф логистики вырос со 118 до 398 ₽/шт."
            ),
            "dedup_key": "seed:koledino_phantom_dims:2026-12-18",
        },
        # Anomaly 2: Defective batch receipt for size L
        {
            "event_date": date(2026, 11, 29),
            "occurred_at": _ts(date(2026, 11, 29), 9),
            "channel_code": "wb",
            "sku_code": "NT-SW-002",
            "size_code": "L",
            "warehouse_code": "koledino",
            "event_type": OpsEventType.STOCK_RECEIPT.value,
            "actor": "supply_chain_1c",
            "old_value_json": {"batch_id": "LOT-2026-10B"},
            "new_value_json": {"batch_id": "LOT-2026-11L-SUBCONTRACT", "units": 450},
            "summary_ru": (
                "Приёмка новой партии свитшотов NT-SW-002 размера L "
                "(партия LOT-2026-11L-SUBCONTRACT, 450 шт., субподрядный цех №2)."
            ),
            "dedup_key": "seed:defective_batch_receipt:NT-SW-002:L",
        },
        # Anomaly 3: Ozon auto-promo + localization drop
        {
            "event_date": date(2026, 12, 16),
            "occurred_at": _ts(date(2026, 12, 16), 3),
            "channel_code": "ozon",
            "sku_code": "NT-JK-003",
            "size_code": None,
            "warehouse_code": "ozon_khorugvino",
            "event_type": OpsEventType.PROMO_AUTO_JOIN.value,
            "actor": "ozon_auto_promo",
            "old_value_json": {"price_rub": "5270.40", "discount_pct": "0.0400"},
            "new_value_json": {"price_rub": "3623.40", "discount_pct": "0.3400"},
            "summary_ru": (
                "Товар NT-JK-003 автоматически добавлен в новогоднюю автоакцию Ozon "
                "со скидкой 34% без подтверждения категорийного менеджера."
            ),
            "dedup_key": "seed:ozon_auto_promo:NT-JK-003:2026-12-16",
        },
        {
            "event_date": date(2026, 12, 16),
            "occurred_at": _ts(date(2026, 12, 16), 7),
            "channel_code": "ozon",
            "sku_code": "NT-JK-003",
            "size_code": None,
            "warehouse_code": "ozon_khorugvino",
            "event_type": OpsEventType.TARIFF_CHANGE.value,
            "actor": "ozon_logistics_index",
            "old_value_json": {"localization_index": "0.8600", "logistics_unit_rub": "175.00"},
            "new_value_json": {"localization_index": "0.4100", "logistics_unit_rub": "415.00"},
            "summary_ru": (
                "Индекс локализации Ozon по NT-JK-003 упал с 86% до 41% после "
                "обнуления региональных кластеров; наценка логистики +137%."
            ),
            "dedup_key": "seed:ozon_loc_drop:NT-JK-003:2026-12-16",
        },
        # Anomaly 4: Zombie ads on OOS core sizes M/L
        {
            "event_date": date(2026, 12, 19),
            "occurred_at": _ts(date(2026, 12, 19), 8),
            "channel_code": "wb",
            "sku_code": "NT-TR-004",
            "size_code": "M",
            "warehouse_code": "kazan",
            "event_type": OpsEventType.AD_BID_CHANGE.value,
            "actor": "perf_agency_bot",
            "old_value_json": {"daily_budget_rub": "7700.00", "auto_pause_on_oos": True},
            "new_value_json": {"daily_budget_rub": "7700.00", "auto_pause_on_oos": False},
            "summary_ru": (
                "Автокампания WB по NT-TR-004 (Казань) продолжила открутку 7 700 ₽/день "
                "после обнуления остатков ходовых размеров M и L (флаг auto_pause_on_oos выкл.)."
            ),
            "dedup_key": "seed:zombie_ads_oos:NT-TR-004:2026-12-19",
        },
        # Anomaly 5: B2B 1C 4-week off-list discount erosion + below-COGS price
        {
            "event_date": date(2026, 12, 7),
            "occurred_at": _ts(date(2026, 12, 7), 11),
            "channel_code": "b2b_1c",
            "sku_code": "NT-KN-005",
            "size_code": "LOT",
            "warehouse_code": "b2b_main_1c",
            "event_type": OpsEventType.B2B_DISCOUNT_OVERRIDE.value,
            "actor": "b2b_mgr_ivanov",
            "old_value_json": {"discount_pct": "0.0200"},
            "new_value_json": {"discount_pct": "0.0750"},
            "summary_ru": (
                "Менеджер B2B согласовал внепрайсовую скидку 7.5% на NT-KN-005 без пересчёта маржи."
            ),
            "dedup_key": "seed:b2b_discount_drift:w2",
        },
        {
            "event_date": date(2026, 12, 21),
            "occurred_at": _ts(date(2026, 12, 21), 12),
            "channel_code": "b2b_1c",
            "sku_code": "NT-KN-005",
            "size_code": "LOT",
            "warehouse_code": "b2b_main_1c",
            "event_type": OpsEventType.B2B_DISCOUNT_OVERRIDE.value,
            "actor": "b2b_mgr_ivanov",
            "old_value_json": {"discount_pct": "0.1050"},
            "new_value_json": {"discount_pct": "0.1350"},
            "summary_ru": (
                "Повторное расширение оптовой скидки до 13.5% по NT-KN-005; "
                "маржа за 4 недели просела ниже порога."
            ),
            "dedup_key": "seed:b2b_discount_drift:w4",
        },
        {
            "event_date": date(2026, 12, 25),
            "occurred_at": _ts(date(2026, 12, 25), 9),
            "channel_code": "b2b_1c",
            "sku_code": "NT-KN-005",
            "size_code": "LOT",
            "warehouse_code": "b2b_main_1c",
            "event_type": OpsEventType.PRICE_CHANGE.value,
            "actor": "1c_price_exchange",
            "old_value_json": {"avg_price_rub": "1946.25", "cogs_rub": "1480.00"},
            "new_value_json": {"avg_price_rub": "1190.00", "cogs_rub": "1480.00"},
            "summary_ru": (
                "Выгрузка прайса из 1С установила оптовую цену NT-KN-005 1 190 ₽ "
                "ниже себестоимости 1 480 ₽ (смещение колонки скидки)."
            ),
            "dedup_key": "seed:b2b_price_below_cogs:2026-12-25",
        },
    ]


def _build_customer_reviews() -> list[dict[str, Any]]:
    return [
        # Defective batch size L on NT-SW-002 (WB Koledino) — rich Russian evidence for Q_id quotes
        {
            "review_date": date(2026, 12, 4),
            "channel_code": "wb",
            "sku_code": "NT-SW-002",
            "size_code": "L",
            "warehouse_code": "koledino",
            "rating": 2,
            "ticket_kind": TicketKind.REVIEW.value,
            "text_ru": (
                "Заказал размер L, но по факту маломерит как S, в плечах жмёт "
                "и шов в пройме кривой. Пришлось оформить возврат на ПВЗ."
            ),
            "external_ref": "WB-REV-20261204-01",
        },
        {
            "review_date": date(2026, 12, 6),
            "channel_code": "wb",
            "sku_code": "NT-SW-002",
            "size_code": "L",
            "warehouse_code": "koledino",
            "rating": 1,
            "ticket_kind": TicketKind.RETURN_REASON.value,
            "text_ru": (
                "Брак пошива на размере L: левый рукав короче правого на 4 см, "
                "торчат нитки по горловине. Отказ при примерке."
            ),
            "external_ref": "WB-RET-20261206-02",
        },
        {
            "review_date": date(2026, 12, 8),
            "channel_code": "wb",
            "sku_code": "NT-SW-002",
            "size_code": "L",
            "warehouse_code": "koledino",
            "rating": 2,
            "ticket_kind": TicketKind.REVIEW.value,
            "text_ru": (
                "Раньше брала эту модель L и сидела свободно, а в новой поставке "
                "размер L еле налез, ткань перетянута на боковом шве."
            ),
            "external_ref": "WB-REV-20261208-03",
        },
        {
            "review_date": date(2026, 12, 10),
            "channel_code": "wb",
            "sku_code": "NT-SW-002",
            "size_code": "L",
            "warehouse_code": "koledino",
            "rating": 1,
            "ticket_kind": TicketKind.PVZ_CLAIM.value,
            "text_ru": (
                "Возврат на ПВЗ: бирка L, фактические замеры груди меньше таблицы на 6 см, "
                "распустился шов под мышкой."
            ),
            "external_ref": "WB-PVZ-20261210-04",
        },
        {
            "review_date": date(2026, 12, 13),
            "channel_code": "wb",
            "sku_code": "NT-SW-002",
            "size_code": "L",
            "warehouse_code": "koledino",
            "rating": 2,
            "ticket_kind": TicketKind.RETURN_REASON.value,
            "text_ru": (
                "Маломерит именно размер L, перекошенный шов по плечу. Перезаказала M — "
                "подошёл лучше, чем эта L."
            ),
            "external_ref": "WB-RET-20261213-05",
        },
        {
            "review_date": date(2026, 12, 16),
            "channel_code": "wb",
            "sku_code": "NT-SW-002",
            "size_code": "L",
            "warehouse_code": "koledino",
            "rating": 1,
            "ticket_kind": TicketKind.REVIEW.value,
            "text_ru": (
                "Явно бракованная партия размера L: кривые швы в пройме и зауженный крой, "
                "отказалась на пункте выдачи."
            ),
            "external_ref": "WB-REV-20261216-06",
        },
        # Positive control reviews on size M of same SKU
        {
            "review_date": date(2026, 12, 11),
            "channel_code": "wb",
            "sku_code": "NT-SW-002",
            "size_code": "M",
            "warehouse_code": "koledino",
            "rating": 5,
            "ticket_kind": TicketKind.REVIEW.value,
            "text_ru": "Отличный плотный хлопок, размер M сел идеально, швы ровные.",
            "external_ref": "WB-REV-20261211-M1",
        },
        # Healthy reviews for Koledino Hoodie (proves no product defect — pure WB dimension bug)
        {
            "review_date": date(2026, 12, 20),
            "channel_code": "wb",
            "sku_code": "NT-HD-001",
            "size_code": "M",
            "warehouse_code": "koledino",
            "rating": 5,
            "ticket_kind": TicketKind.REVIEW.value,
            "text_ru": "Тёплое худи, приехало в компактном зип-пакете 25х20 см, качество супер.",
            "external_ref": "WB-REV-20261220-HD1",
        },
        # Ozon Jacket reviews (complaining about slow regional delivery after localization drop)
        {
            "review_date": date(2026, 12, 21),
            "channel_code": "ozon",
            "sku_code": "NT-JK-003",
            "size_code": "L",
            "warehouse_code": "ozon_khorugvino",
            "rating": 4,
            "ticket_kind": TicketKind.REVIEW.value,
            "text_ru": (
                "Куртка классная и цена по акции приятная, но везли в Новосибирск 7 дней "
                "из-под Москвы вместо обычных двух."
            ),
            "external_ref": "OZ-REV-20261221-JK1",
        },
        # Zombie ads OOS reviews (customers asking when M and L will be back in stock)
        {
            "review_date": date(2026, 12, 22),
            "channel_code": "wb",
            "sku_code": "NT-TR-004",
            "size_code": "M",
            "warehouse_code": "kazan",
            "rating": 4,
            "ticket_kind": TicketKind.REVIEW.value,
            "text_ru": (
                "Перешёл по рекламе в карточку, но ходовых размеров M и L нет в наличии уже "
                "несколько дней, остались только S и XL."
            ),
            "external_ref": "WB-REV-20261222-TR1",
        },
        # B2B partner note
        {
            "review_date": date(2026, 12, 25),
            "channel_code": "b2b_1c",
            "sku_code": "NT-KN-005",
            "size_code": "LOT",
            "warehouse_code": "b2b_main_1c",
            "rating": 5,
            "ticket_kind": TicketKind.B2B_NOTE.value,
            "text_ru": (
                "Оптовый клиент запросил фиксацию счёта на 200 шт. NT-KN-005 по цене 1 190 ₽ "
                "из сегодняшней выгрузки прайса."
            ),
            "external_ref": "B2B-NOTE-20261225-01",
        },
        # Honest Abstention case (NT-TS-006): completely clean reviews, no defect!
        {
            "review_date": date(2026, 12, 20),
            "channel_code": "ozon",
            "sku_code": "NT-TS-006",
            "size_code": "M",
            "warehouse_code": "ozon_khorugvino",
            "rating": 5,
            "ticket_kind": TicketKind.REVIEW.value,
            "text_ru": "Хороший базовый лонгслив, идёт в размер, забрал в ПВЗ без замечаний.",
            "external_ref": "OZ-REV-20261220-TS1",
        },
        {
            "review_date": date(2026, 12, 24),
            "channel_code": "ozon",
            "sku_code": "NT-TS-006",
            "size_code": "L",
            "warehouse_code": "ozon_khorugvino",
            "rating": 5,
            "ticket_kind": TicketKind.REVIEW.value,
            "text_ru": "Приятный хлопок, доставили вовремя, претензий к качеству нет.",
            "external_ref": "OZ-REV-20261224-TS2",
        },
    ]


def _build_seed_anomalies(daily_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Create the 6 canonical base incidents (5 anomalies + 1 Abstention) with exact impact."""
    # Compute exact deterministic impact estimates from the generated daily_ops rows
    koledino_extra_log = sum(
        (
            Decimal(r["logistics_rub"])
            + Decimal(r["storage_rub"])
            + Decimal(r["fines_rub"])
            - (Decimal(r["orders_count"]) * Decimal("118.00") + Decimal("32.00"))
            for r in daily_rows
            if r["channel_code"] == "wb"
            and r["sku_code"] == "NT-HD-001"
            and r["warehouse_code"] == "koledino"
            and r["op_date"] >= date(2026, 12, 18)
        ),
        ZERO,
    )

    defective_l_lost_sales = sum(
        (
            q2(Decimal(r["orders_count"]) * Decimal("0.2400") * Decimal(r["avg_price_rub"]))
            for r in daily_rows
            if r["channel_code"] == "wb"
            and r["sku_code"] == "NT-SW-002"
            and r["warehouse_code"] == "koledino"
            and r["size_code"] == "L"
            and r["op_date"] >= date(2026, 11, 30)
        ),
        ZERO,
    )

    ozon_promo_net_profit = sum(
        (
            Decimal(r["net_sales_rub"])
            - Decimal(r["cogs_rub"])
            - Decimal(r["logistics_rub"])
            - Decimal(r["storage_rub"])
            - Decimal(r["commission_rub"])
            - Decimal(r["fines_rub"])
            - Decimal(r["ad_spend_rub"])
            - Decimal(r["tax_est_rub"])
            for r in daily_rows
            if r["channel_code"] == "ozon"
            and r["sku_code"] == "NT-JK-003"
            and r["warehouse_code"] == "ozon_khorugvino"
            and r["op_date"] >= date(2026, 12, 16)
        ),
        ZERO,
    )

    zombie_ad_burn = sum(
        (
            Decimal(r["ad_spend_rub"])
            for r in daily_rows
            if r["channel_code"] == "wb"
            and r["sku_code"] == "NT-TR-004"
            and r["warehouse_code"] == "kazan"
            and r["size_code"] in ("M", "L")
            and r["op_date"] >= date(2026, 12, 19)
        ),
        ZERO,
    )

    b2b_below_cogs_loss = sum(
        (
            Decimal(r["net_sales_rub"]) - Decimal(r["cogs_rub"]) - Decimal(r["logistics_rub"])
            for r in daily_rows
            if r["channel_code"] == "b2b_1c"
            and r["sku_code"] == "NT-KN-005"
            and r["op_date"] >= date(2026, 12, 25)
        ),
        ZERO,
    )

    return [
        {
            "incident_key": "base:koledino_phantom_dims:2026-12-18",
            "title_ru": "Фантомные габариты Коледино: NT-HD-001 (2.0 л → 8.5 л)",
            "anomaly_kind": AnomalyKind.PHANTOM_DIMENSIONS.value,
            "invariant_code": "INV-2",
            "severity": AnomalySeverity.CRITICAL.value,
            "status": AnomalyStatus.NEW.value,
            "proposed_action": ProposedAction.DRAFT_MP_DIMENSION_DISPUTE.value,
            "channel_code": "wb",
            "sku_code": "NT-HD-001",
            "size_code": None,
            "warehouse_code": "koledino",
            "period_start": date(2026, 12, 18),
            "period_end": date(2026, 12, 27),
            "estimated_impact_rub": q2(-abs(koledino_extra_log)),
            "is_abstention": False,
        },
        {
            "incident_key": "base:defective_size_l:2026-11-30",
            "title_ru": "Битая партия размера L: провал выкупа NT-SW-002 на Коледино",
            "anomaly_kind": AnomalyKind.DEFECTIVE_SIZE_BATCH.value,
            "invariant_code": "INV-4",
            "severity": AnomalySeverity.HIGH.value,
            "status": AnomalyStatus.NEW.value,
            "proposed_action": ProposedAction.DRAFT_PRICE_STOPLIST_AND_TASK.value,
            "channel_code": "wb",
            "sku_code": "NT-SW-002",
            "size_code": "L",
            "warehouse_code": "koledino",
            "period_start": date(2026, 11, 30),
            "period_end": date(2026, 12, 27),
            "estimated_impact_rub": q2(-abs(defective_l_lost_sales)),
            "is_abstention": False,
        },
        {
            "incident_key": "base:ozon_auto_promo_loc_drop:2026-12-16",
            "title_ru": "Автоакция + обвал локализации Ozon: отрицательная маржа NT-JK-003",
            "anomaly_kind": AnomalyKind.AUTO_PROMO_LOC_DROP.value,
            "invariant_code": "INV-1",
            "severity": AnomalySeverity.CRITICAL.value,
            "status": AnomalyStatus.NEW.value,
            "proposed_action": ProposedAction.DRAFT_PRICE_STOPLIST_AND_TASK.value,
            "channel_code": "ozon",
            "sku_code": "NT-JK-003",
            "size_code": None,
            "warehouse_code": "ozon_khorugvino",
            "period_start": date(2026, 12, 16),
            "period_end": date(2026, 12, 27),
            "estimated_impact_rub": q2(ozon_promo_net_profit),
            "is_abstention": False,
        },
        {
            "incident_key": "base:zombie_ads_oos:2026-12-19",
            "title_ru": "Зомби-реклама на выбитую размерную сетку M/L (NT-TR-004, Казань)",
            "anomaly_kind": AnomalyKind.ZOMBIE_ADS_OOS.value,
            "invariant_code": "INV-3",
            "severity": AnomalySeverity.HIGH.value,
            "status": AnomalyStatus.NEW.value,
            "proposed_action": ProposedAction.PAUSE_ADS_OR_CAP_BID.value,
            "channel_code": "wb",
            "sku_code": "NT-TR-004",
            "size_code": None,
            "warehouse_code": "kazan",
            "period_start": date(2026, 12, 19),
            "period_end": date(2026, 12, 27),
            "estimated_impact_rub": q2(-abs(zombie_ad_burn)),
            "is_abstention": False,
        },
        {
            "incident_key": "base:b2b_1c_price_error:2026-12-25",
            "title_ru": "Кривой B2B/1С-прайс: дрейф скидок 4 нед. и цена NT-KN-005 ниже COGS",
            "anomaly_kind": AnomalyKind.B2B_PRICE_ERROR.value,
            "invariant_code": "INV-5",
            "severity": AnomalySeverity.CRITICAL.value,
            "status": AnomalyStatus.NEW.value,
            "proposed_action": ProposedAction.QUARANTINE_IMPORT.value,
            "channel_code": "b2b_1c",
            "sku_code": "NT-KN-005",
            "size_code": "LOT",
            "warehouse_code": "b2b_main_1c",
            "period_start": date(2026, 11, 30),
            "period_end": date(2026, 12, 27),
            "estimated_impact_rub": q2(b2b_below_cogs_loss),
            "is_abstention": False,
        },
        {
            "incident_key": "base:cohort_lag_abstention:2026-12-14",
            "title_ru": "Незакрытый лаг выкупа Ozon (NT-TS-006): причина не подтверждена данными",
            "anomaly_kind": AnomalyKind.COHORT_LAG_ABSTENTION.value,
            "invariant_code": None,
            "severity": AnomalySeverity.INFO.value,
            "status": AnomalyStatus.ABSTAINED.value,
            "proposed_action": ProposedAction.INSUFFICIENT_EVIDENCE.value,
            "channel_code": "ozon",
            "sku_code": "NT-TS-006",
            "size_code": None,
            "warehouse_code": "ozon_khorugvino",
            "period_start": date(2026, 12, 14),
            "period_end": date(2026, 12, 27),
            "estimated_impact_rub": None,
            "is_abstention": True,
        },
    ]


def build_seed_dataset() -> SeedDataset:
    """Build the complete deterministic 90-day RF dataset in memory (zero DB access)."""
    rng = random.Random(PRNG_SEED)
    channels = _channel_rows()
    skus = _sku_rows()
    channels_by_code = {c["code"]: c for c in channels}
    skus_by_code = {s["sku_code"]: s for s in skus}

    specs = _series_specs()
    daily_ops = _build_daily_ops(channels_by_code, skus_by_code, specs, rng)
    weekly_settlements = _build_weekly_settlements(channels_by_code, daily_ops)
    ops_events = _build_ops_events()
    customer_reviews = _build_customer_reviews()
    anomalies = _build_seed_anomalies(daily_ops)

    return SeedDataset(
        channels=channels,
        skus=skus,
        daily_ops=daily_ops,
        weekly_settlements=weekly_settlements,
        ops_events=ops_events,
        customer_reviews=customer_reviews,
        anomalies=anomalies,
    )


async def seed_database(session: AsyncSession) -> SeedSummary:
    """Idempotently upsert the 90-day RF seed dataset into PostgreSQL 16."""
    dataset = build_seed_dataset()

    # 1. Channels
    ch_stmt = pg_insert(Channel).values(dataset.channels)
    await session.execute(
        ch_stmt.on_conflict_do_update(
            index_elements=[Channel.code],
            set_={
                "name": ch_stmt.excluded.name,
                "settlement_lag_days": ch_stmt.excluded.settlement_lag_days,
                "tax_scheme": ch_stmt.excluded.tax_scheme,
                "tax_rate": ch_stmt.excluded.tax_rate,
                "vat_rate": ch_stmt.excluded.vat_rate,
                "currency": ch_stmt.excluded.currency,
            },
        )
    )
    channel_rows = (await session.execute(select(Channel))).scalars().all()
    channel_id_by_code = {c.code: c.id for c in channel_rows}

    # 2. SKUs
    sku_stmt = pg_insert(Sku).values(dataset.skus)
    await session.execute(
        sku_stmt.on_conflict_do_update(
            index_elements=[Sku.sku_code],
            set_={
                "title": sku_stmt.excluded.title,
                "category": sku_stmt.excluded.category,
                "cogs_rub": sku_stmt.excluded.cogs_rub,
                "base_retail_price_rub": sku_stmt.excluded.base_retail_price_rub,
                "base_b2b_price_rub": sku_stmt.excluded.base_b2b_price_rub,
                "declared_length_cm": sku_stmt.excluded.declared_length_cm,
                "declared_width_cm": sku_stmt.excluded.declared_width_cm,
                "declared_height_cm": sku_stmt.excluded.declared_height_cm,
                "declared_volume_l": sku_stmt.excluded.declared_volume_l,
                "core_sizes": sku_stmt.excluded.core_sizes,
                "is_active": sku_stmt.excluded.is_active,
            },
        )
    )
    sku_rows = (await session.execute(select(Sku))).scalars().all()
    sku_id_by_code = {s.sku_code: s.id for s in sku_rows}

    # 3. DailyOps (chunked batch upsert)
    daily_payload = [
        {
            "op_date": r["op_date"],
            "channel_id": channel_id_by_code[r["channel_code"]],
            "sku_id": sku_id_by_code[r["sku_code"]],
            "size_code": r["size_code"],
            "warehouse_code": r["warehouse_code"],
            "orders_count": r["orders_count"],
            "buyouts_est_count": r["buyouts_est_count"],
            "returns_count": r["returns_count"],
            "orders_revenue_rub": r["orders_revenue_rub"],
            "net_sales_rub": r["net_sales_rub"],
            "cogs_rub": r["cogs_rub"],
            "logistics_rub": r["logistics_rub"],
            "storage_rub": r["storage_rub"],
            "commission_rub": r["commission_rub"],
            "fines_rub": r["fines_rub"],
            "ad_spend_rub": r["ad_spend_rub"],
            "tax_est_rub": r["tax_est_rub"],
            "stock_qty": r["stock_qty"],
            "is_oos": r["is_oos"],
            "localization_index": r["localization_index"],
            "measured_volume_l": r["measured_volume_l"],
            "drr_pct": r["drr_pct"],
            "avg_price_rub": r["avg_price_rub"],
            "discount_pct": r["discount_pct"],
            "source_batch_id": None,
        }
        for r in dataset.daily_ops
    ]
    chunk_size = 500
    for idx in range(0, len(daily_payload), chunk_size):
        chunk = daily_payload[idx : idx + chunk_size]
        d_stmt = pg_insert(DailyOps).values(chunk)
        await session.execute(
            d_stmt.on_conflict_do_update(
                constraint="uq_daily_ops_grain",
                set_={
                    "orders_count": d_stmt.excluded.orders_count,
                    "buyouts_est_count": d_stmt.excluded.buyouts_est_count,
                    "returns_count": d_stmt.excluded.returns_count,
                    "orders_revenue_rub": d_stmt.excluded.orders_revenue_rub,
                    "net_sales_rub": d_stmt.excluded.net_sales_rub,
                    "cogs_rub": d_stmt.excluded.cogs_rub,
                    "logistics_rub": d_stmt.excluded.logistics_rub,
                    "storage_rub": d_stmt.excluded.storage_rub,
                    "commission_rub": d_stmt.excluded.commission_rub,
                    "fines_rub": d_stmt.excluded.fines_rub,
                    "ad_spend_rub": d_stmt.excluded.ad_spend_rub,
                    "tax_est_rub": d_stmt.excluded.tax_est_rub,
                    "stock_qty": d_stmt.excluded.stock_qty,
                    "is_oos": d_stmt.excluded.is_oos,
                    "localization_index": d_stmt.excluded.localization_index,
                    "measured_volume_l": d_stmt.excluded.measured_volume_l,
                    "drr_pct": d_stmt.excluded.drr_pct,
                    "avg_price_rub": d_stmt.excluded.avg_price_rub,
                    "discount_pct": d_stmt.excluded.discount_pct,
                },
            )
        )

    # 4. WeeklySettlement
    ws_payload = [
        {
            "order_cohort_week": r["order_cohort_week"],
            "settlement_date": r["settlement_date"],
            "channel_id": channel_id_by_code[r["channel_code"]],
            "sku_id": sku_id_by_code[r["sku_code"]],
            "size_code": r["size_code"],
            "warehouse_code": r["warehouse_code"],
            "is_cohort_closed": r["is_cohort_closed"],
            "ordered_units": r["ordered_units"],
            "settled_buyout_units": r["settled_buyout_units"],
            "settled_return_units": r["settled_return_units"],
            "settled_buyout_rate": r["settled_buyout_rate"],
            "settled_sales_rub": r["settled_sales_rub"],
            "settled_commission_rub": r["settled_commission_rub"],
            "settled_logistics_rub": r["settled_logistics_rub"],
            "settled_storage_rub": r["settled_storage_rub"],
            "settled_fines_rub": r["settled_fines_rub"],
            "settled_payout_rub": r["settled_payout_rub"],
            "source_batch_id": None,
        }
        for r in dataset.weekly_settlements
    ]
    ws_stmt = pg_insert(WeeklySettlement).values(ws_payload)
    await session.execute(
        ws_stmt.on_conflict_do_update(
            constraint="uq_weekly_settlement_grain",
            set_={
                "is_cohort_closed": ws_stmt.excluded.is_cohort_closed,
                "ordered_units": ws_stmt.excluded.ordered_units,
                "settled_buyout_units": ws_stmt.excluded.settled_buyout_units,
                "settled_return_units": ws_stmt.excluded.settled_return_units,
                "settled_buyout_rate": ws_stmt.excluded.settled_buyout_rate,
                "settled_sales_rub": ws_stmt.excluded.settled_sales_rub,
                "settled_commission_rub": ws_stmt.excluded.settled_commission_rub,
                "settled_logistics_rub": ws_stmt.excluded.settled_logistics_rub,
                "settled_storage_rub": ws_stmt.excluded.settled_storage_rub,
                "settled_fines_rub": ws_stmt.excluded.settled_fines_rub,
                "settled_payout_rub": ws_stmt.excluded.settled_payout_rub,
            },
        )
    )

    # 5. OpsEvents
    ev_payload = [
        {
            "event_date": r["event_date"],
            "occurred_at": r["occurred_at"],
            "channel_id": channel_id_by_code[r["channel_code"]] if r["channel_code"] else None,
            "sku_id": sku_id_by_code[r["sku_code"]] if r["sku_code"] else None,
            "size_code": r["size_code"],
            "warehouse_code": r["warehouse_code"],
            "event_type": r["event_type"],
            "actor": r["actor"],
            "old_value_json": r["old_value_json"],
            "new_value_json": r["new_value_json"],
            "summary_ru": r["summary_ru"],
            "dedup_key": r["dedup_key"],
        }
        for r in dataset.ops_events
    ]
    ev_stmt = pg_insert(OpsEvent).values(ev_payload)
    await session.execute(
        ev_stmt.on_conflict_do_update(
            index_elements=[OpsEvent.dedup_key],
            set_={
                "summary_ru": ev_stmt.excluded.summary_ru,
                "old_value_json": ev_stmt.excluded.old_value_json,
                "new_value_json": ev_stmt.excluded.new_value_json,
            },
        )
    )

    # 6. CustomerReviews
    rev_payload = [
        {
            "review_date": r["review_date"],
            "channel_id": channel_id_by_code[r["channel_code"]],
            "sku_id": sku_id_by_code[r["sku_code"]],
            "size_code": r["size_code"],
            "warehouse_code": r["warehouse_code"],
            "rating": r["rating"],
            "ticket_kind": r["ticket_kind"],
            "text_ru": r["text_ru"],
            "external_ref": r["external_ref"],
        }
        for r in dataset.customer_reviews
    ]
    rev_stmt = pg_insert(CustomerReview).values(rev_payload)
    await session.execute(
        rev_stmt.on_conflict_do_update(
            index_elements=[CustomerReview.external_ref],
            set_={"text_ru": rev_stmt.excluded.text_ru, "rating": rev_stmt.excluded.rating},
        )
    )

    # 7. Seed Anomalies (base sandbox_id IS NULL) + initial audit entry if missing
    audit_created = 0
    for item in dataset.anomalies:
        anom_stmt = pg_insert(Anomaly).values(
            id=uuid.uuid4(),
            sandbox_id=None,
            incident_key=item["incident_key"],
            title_ru=item["title_ru"],
            anomaly_kind=item["anomaly_kind"],
            invariant_code=item["invariant_code"],
            severity=item["severity"],
            status=item["status"],
            proposed_action=item["proposed_action"],
            channel_id=channel_id_by_code[item["channel_code"]],
            sku_id=sku_id_by_code[item["sku_code"]] if item["sku_code"] else None,
            size_code=item["size_code"],
            warehouse_code=item["warehouse_code"],
            period_start=item["period_start"],
            period_end=item["period_end"],
            estimated_impact_rub=item["estimated_impact_rub"],
            is_abstention=item["is_abstention"],
            version=1,
        )
        res = await session.execute(
            anom_stmt.on_conflict_do_update(
                constraint="uq_anomalies_sandbox_incident_key",
                set_={
                    "title_ru": anom_stmt.excluded.title_ru,
                    "estimated_impact_rub": anom_stmt.excluded.estimated_impact_rub,
                },
            ).returning(Anomaly.id)
        )
        anomaly_id = res.scalar_one()

        existing_audit = await session.execute(
            select(AnomalyAuditLog.id).where(AnomalyAuditLog.anomaly_id == anomaly_id).limit(1)
        )
        if existing_audit.scalar_one_or_none() is None:
            session.add(
                AnomalyAuditLog(
                    anomaly_id=anomaly_id,
                    from_status=None,
                    to_status=item["status"],
                    action_enum=item["proposed_action"],
                    actor="seed_generator",
                    actor_channel=ActorChannel.SYSTEM.value,
                    reason="Первичная регистрация инцидента (90-дневный сид РФ).",
                    metadata_json={"incident_key": item["incident_key"]},
                )
            )
            audit_created += 1

    await session.commit()

    return SeedSummary(
        channels=len(dataset.channels),
        skus=len(dataset.skus),
        daily_ops=len(dataset.daily_ops),
        weekly_settlements=len(dataset.weekly_settlements),
        ops_events=len(dataset.ops_events),
        customer_reviews=len(dataset.customer_reviews),
        anomalies=len(dataset.anomalies),
        audit_logs_created=audit_created,
    )
