"""Downloadable RF CSV sample presets for sandbox testing (UTF-8 BOM & cp1251)."""

from __future__ import annotations

from dataclasses import dataclass

from backend.app.api.schemas import SampleCsvPreset


@dataclass(frozen=True, slots=True)
class SampleCsvFile:
    """Generated downloadable CSV payload with encoding and filename."""

    preset: SampleCsvPreset
    filename: str
    media_type: str
    channel_code: str
    content: bytes


def build_sample_csv(preset: SampleCsvPreset) -> SampleCsvFile:
    """Return a ready-to-upload RF e-commerce sample CSV matching seeded SKUs."""
    if preset == "normal_wb":
        text = (
            "op_date,sku_code,size_code,warehouse_code,orders_count,buyouts_est_count,"
            "returns_count,avg_price_rub,logistics_rub,storage_rub,commission_rub,"
            "fines_rub,ad_spend_rub,tax_est_rub,stock_qty,is_oos,measured_volume_l,"
            "currency,vat_rate_pct\n"
            "2026-12-26,NT-HD-001,M,kazan,17,14,3,3350.40,2054.00,26.00,10084.70,"
            "0.00,4556.54,5159.62,150,false,2.000,RUB,5\n"
            "2026-12-27,NT-HD-001,M,kazan,16,13,3,3350.40,1942.00,26.00,9364.37,"
            "0.00,4288.51,4791.07,134,false,2.000,RUB,5\n"
        )
        return SampleCsvFile(
            preset=preset,
            filename="sample_normal_wb_utf8.csv",
            media_type="text/csv; charset=utf-8",
            channel_code="wb",
            content=text.encode("utf-8-sig"),
        )

    if preset == "promo_11_11_soft":
        # +75% orders jump on 11.11 -> triggers soft_quarantine annotated with promo_context=nov_11
        text = (
            "op_date,sku_code,size_code,warehouse_code,orders_count,buyouts_est_count,"
            "returns_count,avg_price_rub,logistics_rub,storage_rub,commission_rub,"
            "fines_rub,ad_spend_rub,tax_est_rub,stock_qty,is_oos,measured_volume_l,"
            "currency,vat_rate_pct\n"
            "2026-11-11,NT-HD-001,M,kazan,34,27,7,3106.10,4158.00,26.00,18030.91,"
            "0.00,8448.59,9225.12,180,false,2.000,RUB,5\n"
        )
        return SampleCsvFile(
            preset=preset,
            filename="sample_promo_11_11_soft_quarantine.csv",
            media_type="text/csv; charset=utf-8",
            channel_code="wb",
            content=text.encode("utf-8"),
        )

    if preset == "broken_below_cogs_hard":
        # Price 890 < COGS 1150 -> hard_blocked by Circuit Breaker
        text = (
            "op_date;sku_code;size_code;warehouse_code;orders_count;buyouts_est_count;"
            "returns_count;avg_price_rub;logistics_rub;storage_rub;commission_rub;"
            "fines_rub;ad_spend_rub;tax_est_rub;stock_qty;is_oos;currency;vat_rate_pct\n"
            "2026-12-27;NT-HD-001;LOT;b2b_main_1c;20;20;0;890,00;700,00;18,00;0,00;"
            "0,00;0,00;0,00;540;false;RUB;20\n"
        )
        return SampleCsvFile(
            preset=preset,
            filename="sample_broken_below_cogs_hard_blocked.csv",
            media_type="text/csv; charset=utf-8",
            channel_code="b2b_1c",
            content=text.encode("utf-8"),
        )

    # cp1251_semicolon: Russian Excel / 1C style Windows-1251 export with ";" and spaces
    text = (
        "op_date;sku_code;size_code;warehouse_code;orders_count;buyouts_est_count;"
        "returns_count;avg_price_rub;logistics_rub;storage_rub;commission_rub;"
        "fines_rub;ad_spend_rub;tax_est_rub;stock_qty;is_oos;measured_volume_l;"
        "currency;vat_rate_pct\n"
        "2026-12-27;NT-SW-002;M;elektrostal;15;12;3;2 582,40;1 710,00;20,00;6 507,65;"
        "0,00;2 788,99;3 408,77;145;false;1,728;RUB;5\n"
    )
    return SampleCsvFile(
        preset=preset,
        filename="sample_wb_cp1251_semicolon.csv",
        media_type="text/csv; charset=windows-1251",
        channel_code="wb",
        content=text.encode("cp1251"),
    )
