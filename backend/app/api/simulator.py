"""1-click CoW sandbox anomaly simulator injecting overrides onto healthy control slices."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.analytics.decimal_utils import ZERO, q2, q4
from backend.app.analytics.scanner import ScanSummary, run_analytics_scan
from backend.app.api.schemas import SimulatePreset
from backend.app.domain.enums import OverrideOp
from backend.app.models import Channel, DailyOps, Sandbox, SandboxOverride, Sku


@dataclass(frozen=True, slots=True)
class SimulationOutcome:
    """Result of applying a 1-click sandbox simulation preset."""

    preset: SimulatePreset
    description_ru: str
    override_row_count: int
    scan_summary: ScanSummary


_PRESET_DESCRIPTIONS: dict[SimulatePreset, str] = {
    "phantom_dims_spike": (
        "Симуляция фантомного замера габаритов WB (Казань, NT-HD-001: 2.0 л → 9.2 л, "
        "логистика ×3.2 + штраф 950 ₽/дн.)."
    ),
    "zombie_ads_oos": (
        "Симуляция зомби-рекламы на выбитые ходовые размеры M/L "
        "(WB Электросталь, NT-TR-004: остаток 0, расход 4 200 ₽/дн.)."
    ),
    "b2b_price_below_cogs": (
        "Симуляция ошибочного оптового прайса 1С ниже себестоимости "
        "(B2B-Опт, NT-HD-001: цена 890 ₽ < COGS 1 150 ₽)."
    ),
    "ozon_loc_collapse": (
        "Симуляция обвала локализации и принудительной автоакции Ozon "
        "(Екатеринбург, NT-JK-003: локализация 35%, скидка 35%, отрицательная маржа)."
    ),
}


async def apply_sandbox_simulation(
    session: AsyncSession,
    *,
    sandbox: Sandbox,
    preset: SimulatePreset,
) -> SimulationOutcome:
    """Write CoW sandbox_overrides on a clean control slice and run analytics scan."""
    now = datetime.now(UTC)

    if preset == "phantom_dims_spike":
        ch_code, sku_code, wh = "wb", "NT-HD-001", "kazan"
        start_d, end_d = date(2026, 12, 22), date(2026, 12, 27)
    elif preset == "zombie_ads_oos":
        ch_code, sku_code, wh = "wb", "NT-TR-004", "elektrostal"
        start_d, end_d = date(2026, 12, 23), date(2026, 12, 27)
    elif preset == "b2b_price_below_cogs":
        ch_code, sku_code, wh = "b2b_1c", "NT-HD-001", "b2b_main_1c"
        start_d, end_d = date(2026, 12, 24), date(2026, 12, 27)
    else:  # ozon_loc_collapse
        ch_code, sku_code, wh = "ozon", "NT-JK-003", "ozon_ekb"
        start_d, end_d = date(2026, 12, 22), date(2026, 12, 27)

    channel = await session.scalar(select(Channel).where(Channel.code == ch_code))
    sku = await session.scalar(select(Sku).where(Sku.sku_code == sku_code))
    if channel is None or sku is None:
        raise ValueError(f"Seed catalog missing channel={ch_code!r} or sku={sku_code!r}.")

    base_rows = (
        (
            await session.execute(
                select(DailyOps).where(
                    DailyOps.channel_id == channel.id,
                    DailyOps.sku_id == sku.id,
                    DailyOps.warehouse_code == wh,
                    DailyOps.op_date >= start_d,
                    DailyOps.op_date <= end_d,
                )
            )
        )
        .scalars()
        .all()
    )
    if not base_rows:
        raise ValueError(f"No base daily_ops rows found for simulation preset {preset!r}.")

    override_values: list[dict[str, Any]] = []
    for row in base_rows:
        rec: dict[str, Any] = {
            "sandbox_id": sandbox.id,
            "op_date": row.op_date,
            "channel_id": row.channel_id,
            "sku_id": row.sku_id,
            "size_code": row.size_code,
            "warehouse_code": row.warehouse_code,
            "batch_id": None,
            "override_op": OverrideOp.UPSERT.value,
            "updated_at": now,
        }
        if preset == "phantom_dims_spike":
            rec["measured_volume_l"] = Decimal("9.200")
            rec["logistics_rub"] = q2(row.logistics_rub * Decimal("3.20"))
            rec["storage_rub"] = q2(row.storage_rub * Decimal("6.00"))
            rec["fines_rub"] = Decimal("950.00")
        elif preset == "zombie_ads_oos":
            rec["stock_qty"] = 0
            rec["is_oos"] = True
            rec["orders_count"] = 0
            rec["buyouts_est_count"] = 0
            rec["returns_count"] = 0
            rec["orders_revenue_rub"] = ZERO
            rec["net_sales_rub"] = ZERO
            rec["cogs_rub"] = ZERO
            rec["commission_rub"] = ZERO
            rec["tax_est_rub"] = ZERO
            rec["ad_spend_rub"] = Decimal("4200.00")
            rec["drr_pct"] = Decimal("9.9999")
        elif preset == "b2b_price_below_cogs":
            bad_price = Decimal("890.00")
            rec["avg_price_rub"] = bad_price
            rec["orders_revenue_rub"] = q2(Decimal(row.orders_count) * bad_price)
            rec["net_sales_rub"] = q2(Decimal(row.buyouts_est_count) * bad_price)
            rec["tax_est_rub"] = ZERO
            rec["discount_pct"] = q4(Decimal("1.0000") - bad_price / sku.base_b2b_price_rub)
        else:  # ozon_loc_collapse
            promo_price = q2(sku.base_retail_price_rub * Decimal("0.65"))
            new_orders_rev = q2(Decimal(row.orders_count) * promo_price)
            new_net_sales = q2(Decimal(row.buyouts_est_count) * promo_price)
            rec["avg_price_rub"] = promo_price
            rec["discount_pct"] = Decimal("0.3500")
            rec["localization_index"] = Decimal("0.3500")
            rec["orders_revenue_rub"] = new_orders_rev
            rec["net_sales_rub"] = new_net_sales
            rec["logistics_rub"] = q2(row.logistics_rub * Decimal("2.50"))
            rec["commission_rub"] = q2(new_net_sales * Decimal("0.2200"))
            rec["ad_spend_rub"] = q2(new_orders_rev * Decimal("0.1500"))
            rec["tax_est_rub"] = q2(new_net_sales * Decimal("0.1100"))

        override_values.append(rec)

    stmt = pg_insert(SandboxOverride).values(override_values)
    update_keys = {
        k: getattr(stmt.excluded, k)
        for k in override_values[0]
        if k
        not in (
            "sandbox_id",
            "op_date",
            "channel_id",
            "sku_id",
            "size_code",
            "warehouse_code",
        )
    }
    await session.execute(
        stmt.on_conflict_do_update(
            constraint="uq_sandbox_overrides_grain",
            set_=update_keys,
        )
    )

    total_overrides = await session.scalar(
        select(func.count())
        .select_from(SandboxOverride)
        .where(SandboxOverride.sandbox_id == sandbox.id)
    )
    sandbox.override_row_count = int(total_overrides or 0)
    sandbox.last_seen_at = now
    await session.flush()

    scan_summary = await run_analytics_scan(session, sandbox_id=sandbox.id, persist=True)
    return SimulationOutcome(
        preset=preset,
        description_ru=_PRESET_DESCRIPTIONS[preset],
        override_row_count=sandbox.override_row_count,
        scan_summary=scan_summary,
    )
