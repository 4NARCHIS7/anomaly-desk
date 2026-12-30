"""Unit tests for CSV parser (UTF-8/BOM/cp1251), 2-tier Circuit Breaker, and sandbox crypto."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from backend.app.domain.enums import ChannelCode, IngestBatchStatus
from backend.app.ingest.circuit_breaker import BaselineStats, evaluate_circuit_breaker
from backend.app.ingest.parser import CsvQuotaError, parse_csv_bytes, parse_decimal_ru
from backend.app.sandbox.manager import hash_client_ip, hash_sandbox_token


def test_parse_decimal_ru_handles_spaces_commas_and_currency_suffix() -> None:
    assert parse_decimal_ru("1 234,50") == Decimal("1234.50")
    assert parse_decimal_ru("3\u00a0490,00 ₽") == Decimal("3490.00")
    assert parse_decimal_ru("1,234.50") == Decimal("1234.50")
    assert parse_decimal_ru("2.000") == Decimal("2.000")


def test_parse_csv_supports_utf8_bom_and_semicolon_ru_decimals() -> None:
    raw = (
        "\ufeffop_date;sku_code;size_code;warehouse_code;orders_count;avg_price_rub;stock_qty\n"
        "2026-12-20;NT-HD-001;M;koledino;25;3 350,00;140\n"
    ).encode("utf-8")
    result = parse_csv_bytes(raw)
    assert result.detected_encoding == "utf-8-sig"
    assert result.delimiter == ";"
    assert result.structural_issues == []
    assert len(result.rows) == 1
    assert result.rows[0].op_date == date(2026, 12, 20)
    assert result.rows[0].avg_price_rub == Decimal("3350.00")
    assert result.rows[0].orders_count == 25


def test_parse_csv_supports_cp1251_russian_headers() -> None:
    text_ru = (
        "дата;артикул;размер;склад;заказы;цена;валюта;ндс\n"
        "26.12.2026;NT-KN-005;LOT;b2b_main_1c;22;2 150,00;RUB;20\n"
    )
    raw = text_ru.encode("cp1251")
    result = parse_csv_bytes(raw)
    assert result.detected_encoding == "cp1251"
    assert result.structural_issues == []
    assert len(result.rows) == 1
    assert result.rows[0].op_date == date(2026, 12, 26)
    assert result.rows[0].sku_code == "NT-KN-005"
    assert result.rows[0].avg_price_rub == Decimal("2150.00")
    assert result.rows[0].vat_rate_pct == Decimal("20")


def test_parse_csv_enforces_byte_and_row_quotas() -> None:
    with pytest.raises(CsvQuotaError, match="Файл слишком большой"):
        parse_csv_bytes(b"a" * 2048, max_bytes=1024)

    with pytest.raises(CsvQuotaError, match="2 МБ"):
        parse_csv_bytes(b"a" * (2_097_152 + 1))

    csv_rows = "op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub\n" + (
        "2026-12-20,NT-HD-001,M,koledino,10,3350.00\n" * 12
    )
    with pytest.raises(CsvQuotaError, match="Слишком много строк"):
        parse_csv_bytes(csv_rows.encode("utf-8"), max_rows=10)


def test_parse_csv_missing_required_headers_reports_found_and_expected_russian_columns() -> None:
    raw_wb_export = (
        "\ufeffНомер отчёта;Srid;Артикул поставщика;К перечислению продавцу\n"
        "12345;srid-1;NT-HD-001;2450,00\n"
    ).encode()
    result = parse_csv_bytes(raw_wb_export)
    assert result.detected_encoding == "utf-8-sig"
    assert len(result.structural_issues) == 1
    issue = result.structural_issues[0]
    assert issue.rule_code == "MISSING_REQUIRED_HEADERS"
    assert issue.row_number == 1
    assert "Номер отчёта" in issue.detail
    assert "Артикул поставщика" in issue.detail
    for expected_ru in ("дата", "артикул", "размер", "склад", "заказы", "цена"):
        assert expected_ru in issue.detail


def test_circuit_breaker_hard_blocks_corruptions() -> None:
    catalog = {
        "NT-KN-005": BaselineStats(
            sku_cogs_rub=Decimal("1480.00"),
            catalog_base_price_rub=Decimal("2250.00"),
            median_orders=Decimal("24"),
            median_revenue=Decimal("52920.00"),
            median_avg_price=Decimal("2205.00"),
        )
    }

    # 1. Price below COGS
    below_cogs = parse_csv_bytes(
        b"op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub\n"
        b"2026-12-25,NT-KN-005,LOT,b2b_main_1c,20,1190.00\n"
    )
    dec1 = evaluate_circuit_breaker(
        below_cogs,
        channel_code=ChannelCode.B2B_1C,
        channel_expected_vat_pct=Decimal("20"),
        baselines_by_grain={},
        catalog_by_sku=catalog,
    )
    assert dec1.status == IngestBatchStatus.HARD_BLOCKED
    assert any(v.rule_code == "PRICE_BELOW_COGS" for v in dec1.violations)

    # 2. Shifted columns
    shifted = parse_csv_bytes(
        b"op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub\n"
        b"2026-12-25,NT-KN-005,LOT,b2b_main_1c,20,2100.00,EXTRA_COL\n"
    )
    dec2 = evaluate_circuit_breaker(
        shifted,
        channel_code=ChannelCode.B2B_1C,
        channel_expected_vat_pct=Decimal("20"),
        baselines_by_grain={},
        catalog_by_sku=catalog,
    )
    assert dec2.status == IngestBatchStatus.HARD_BLOCKED
    assert any(v.rule_code == "SHIFTED_COLUMNS" for v in dec2.violations)

    # 3. Foreign currency + VAT drop to 0 on OSNO 20%
    fx_vat = parse_csv_bytes(
        b"op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub,currency,vat_rate_pct\n"
        b"2026-12-25,NT-KN-005,LOT,b2b_main_1c,20,2150.00,EUR,0\n"
    )
    dec3 = evaluate_circuit_breaker(
        fx_vat,
        channel_code=ChannelCode.B2B_1C,
        channel_expected_vat_pct=Decimal("20"),
        baselines_by_grain={},
        catalog_by_sku=catalog,
    )
    assert dec3.status == IngestBatchStatus.HARD_BLOCKED
    codes = {v.rule_code for v in dec3.violations}
    assert {"CURRENCY_MISMATCH", "VAT_RATE_BREAK"}.issubset(codes)


def test_circuit_breaker_soft_quarantines_promo_spike_with_rf_promo_context() -> None:
    baseline = BaselineStats(
        sku_cogs_rub=Decimal("1150.00"),
        catalog_base_price_rub=Decimal("3490.00"),
        median_orders=Decimal("25"),
        median_revenue=Decimal("83750.00"),
        median_avg_price=Decimal("3350.00"),
    )
    # Black Friday 2026-11-27 legitimate +68% volume surge -> soft_quarantine, NOT hard_blocked
    parsed = parse_csv_bytes(
        b"op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub\n"
        b"2026-11-27,NT-HD-001,M,koledino,42,3106.00\n"
    )
    decision = evaluate_circuit_breaker(
        parsed,
        channel_code=ChannelCode.WB,
        channel_expected_vat_pct=Decimal("5"),
        baselines_by_grain={("NT-HD-001", "M", "koledino"): baseline},
        catalog_by_sku={"NT-HD-001": baseline},
    )
    assert decision.status == IngestBatchStatus.SOFT_QUARANTINE
    assert decision.promo_context == "black_friday"
    assert any(v.promo_context == "black_friday" for v in decision.violations)


def test_sandbox_token_and_ip_hashing_are_deterministic_and_opaque() -> None:
    tok_hash = hash_sandbox_token("sbx_secret_token_value")
    assert len(tok_hash) == 64
    assert "secret_token" not in tok_hash
    assert tok_hash == hash_sandbox_token("sbx_secret_token_value")

    ip_hash = hash_client_ip("203.0.113.42", "salt-key")
    assert len(ip_hash) == 64
    assert "203.0.113.42" not in ip_hash
    assert ip_hash != hash_client_ip("203.0.113.42", "other-salt")
