"""CSV decoding (UTF-8/BOM/cp1251), Russian Decimal parsing, and structural validation."""

from __future__ import annotations

import csv
import hashlib
import io
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

REQUIRED_HEADERS_RU_ORDER: tuple[tuple[str, str], ...] = (
    ("op_date", "дата"),
    ("sku_code", "артикул"),
    ("size_code", "размер"),
    ("warehouse_code", "склад"),
    ("orders_count", "заказы"),
    ("avg_price_rub", "цена"),
)

REQUIRED_CANONICAL_HEADERS: frozenset[str] = frozenset(
    canonical for canonical, _ in REQUIRED_HEADERS_RU_ORDER
)


def format_csv_size_limit_ru(max_bytes: int) -> str:
    """Format byte size limit in readable Russian (e.g., '2 МБ (2 097 152 байт)')."""
    spaced_bytes = f"{max_bytes:,}".replace(",", " ")
    if max_bytes >= 1_048_576 and max_bytes % 1_048_576 == 0:
        return f"{max_bytes // 1_048_576} МБ ({spaced_bytes} байт)"
    if max_bytes >= 1_048_576:
        mb = f"{max_bytes / 1_048_576:.2f}".replace(".", ",")
        return f"{mb} МБ ({spaced_bytes} байт)"
    if max_bytes >= 1024 and max_bytes % 1024 == 0:
        return f"{max_bytes // 1024} КБ ({spaced_bytes} байт)"
    return f"{spaced_bytes} байт"


# Russian + English column aliases normalized to canonical internal column names
HEADER_ALIASES: dict[str, str] = {
    "op_date": "op_date",
    "date": "op_date",
    "дата": "op_date",
    "sku_code": "sku_code",
    "sku": "sku_code",
    "артикул": "sku_code",
    "size_code": "size_code",
    "size": "size_code",
    "размер": "size_code",
    "warehouse_code": "warehouse_code",
    "warehouse": "warehouse_code",
    "склад": "warehouse_code",
    "orders_count": "orders_count",
    "orders": "orders_count",
    "заказы": "orders_count",
    "buyouts_est_count": "buyouts_est_count",
    "buyouts": "buyouts_est_count",
    "выкупы": "buyouts_est_count",
    "returns_count": "returns_count",
    "returns": "returns_count",
    "возвраты": "returns_count",
    "avg_price_rub": "avg_price_rub",
    "price": "avg_price_rub",
    "price_rub": "avg_price_rub",
    "цена": "avg_price_rub",
    "orders_revenue_rub": "orders_revenue_rub",
    "revenue": "orders_revenue_rub",
    "выручка": "orders_revenue_rub",
    "net_sales_rub": "net_sales_rub",
    "cogs_rub": "cogs_rub",
    "cogs": "cogs_rub",
    "себестоимость": "cogs_rub",
    "unit_cogs_rub": "unit_cogs_rub",
    "logistics_rub": "logistics_rub",
    "логистика": "logistics_rub",
    "storage_rub": "storage_rub",
    "хранение": "storage_rub",
    "commission_rub": "commission_rub",
    "комиссия": "commission_rub",
    "fines_rub": "fines_rub",
    "штрафы": "fines_rub",
    "ad_spend_rub": "ad_spend_rub",
    "реклама": "ad_spend_rub",
    "tax_est_rub": "tax_est_rub",
    "stock_qty": "stock_qty",
    "stock": "stock_qty",
    "остаток": "stock_qty",
    "is_oos": "is_oos",
    "localization_index": "localization_index",
    "measured_volume_l": "measured_volume_l",
    "volume_l": "measured_volume_l",
    "drr_pct": "drr_pct",
    "discount_pct": "discount_pct",
    "currency": "currency",
    "валюта": "currency",
    "vat_rate_pct": "vat_rate_pct",
    "ндс": "vat_rate_pct",
    "override_op": "override_op",
}


class CsvQuotaError(ValueError):
    """Raised when uploaded CSV exceeds byte size or row count limits."""


@dataclass(frozen=True, slots=True)
class StructuralIssue:
    """Hard structural violation found during raw CSV decoding/parsing."""

    rule_code: str
    row_number: int | None
    field: str | None
    detail: str


@dataclass(frozen=True, slots=True)
class ParsedOpsRow:
    """Strictly typed row parsed from CSV (zero float)."""

    row_number: int
    op_date: date
    sku_code: str
    size_code: str
    warehouse_code: str
    orders_count: int
    avg_price_rub: Decimal
    buyouts_est_count: int | None = None
    returns_count: int | None = None
    orders_revenue_rub: Decimal | None = None
    net_sales_rub: Decimal | None = None
    cogs_rub: Decimal | None = None
    unit_cogs_rub: Decimal | None = None
    logistics_rub: Decimal | None = None
    storage_rub: Decimal | None = None
    commission_rub: Decimal | None = None
    fines_rub: Decimal | None = None
    ad_spend_rub: Decimal | None = None
    tax_est_rub: Decimal | None = None
    stock_qty: int | None = None
    is_oos: bool | None = None
    localization_index: Decimal | None = None
    measured_volume_l: Decimal | None = None
    drr_pct: Decimal | None = None
    discount_pct: Decimal | None = None
    currency: str | None = None
    vat_rate_pct: Decimal | None = None
    override_op: str = "upsert"


@dataclass(frozen=True, slots=True)
class ParsedCsvResult:
    """Output of CSV decoding and parsing."""

    detected_encoding: str
    file_sha256: str
    delimiter: str
    total_rows: int
    rows: list[ParsedOpsRow]
    structural_issues: list[StructuralIssue]


def decode_csv_bytes(raw_bytes: bytes) -> tuple[str, str]:
    """Decode CSV bytes in deterministic order: utf-8-sig -> utf-8 -> cp1251."""
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        return raw_bytes.decode("utf-8-sig"), "utf-8-sig"
    try:
        return raw_bytes.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw_bytes.decode("cp1251"), "cp1251"


def parse_decimal_ru(raw: str) -> Decimal:
    """Parse standard or Russian-formatted numeric string strictly into Decimal."""
    cleaned = raw.strip().replace("\u00a0", "").replace(" ", "")
    for suffix in ("₽", "руб.", "руб", "RUB"):
        if cleaned.endswith(suffix):
            cleaned = cleaned[: -len(suffix)].strip()
    if not cleaned:
        raise InvalidOperation("Empty numeric string")
    if "," in cleaned and "." not in cleaned:
        cleaned = cleaned.replace(",", ".")
    elif "," in cleaned and "." in cleaned:
        # Assume commas are thousands separators when dot follows comma (e.g. 1,234.50)
        if cleaned.rfind(".") > cleaned.rfind(","):
            cleaned = cleaned.replace(",", "")
        else:
            cleaned = cleaned.replace(".", "").replace(",", ".")
    value = Decimal(cleaned)
    if not value.is_finite():
        raise InvalidOperation("Non-finite numeric value")
    return value


def _parse_date(raw: str) -> date:
    text = raw.strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Unsupported date format: {raw!r}")


def _parse_int(raw: str) -> int:
    dec = parse_decimal_ru(raw)
    if dec != dec.to_integral_value():
        raise ValueError(f"Expected integer, got {raw!r}")
    return int(dec)


def _parse_bool(raw: str) -> bool:
    norm = raw.strip().lower()
    if norm in ("1", "true", "yes", "да", "y"):
        return True
    if norm in ("0", "false", "no", "нет", "n"):
        return False
    raise ValueError(f"Invalid boolean value: {raw!r}")


def _detect_delimiter(header_line: str) -> str:
    semicolon_count = header_line.count(";")
    comma_count = header_line.count(",")
    return ";" if semicolon_count > comma_count else ","


def parse_csv_bytes(
    raw_bytes: bytes,
    *,
    max_bytes: int = 2_097_152,
    max_rows: int = 10_000,
) -> ParsedCsvResult:
    """Parse raw CSV bytes into strictly typed rows + structural violations."""
    if len(raw_bytes) > max_bytes:
        raise CsvQuotaError(
            f"Файл слишком большой: превышен лимит размера CSV — "
            f"{format_csv_size_limit_ru(max_bytes)}. "
            "Сократите период выгрузки или оставьте только нужные колонки."
        )

    file_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    decoded_text, detected_encoding = decode_csv_bytes(raw_bytes)
    stripped = decoded_text.strip()
    if not stripped:
        return ParsedCsvResult(
            detected_encoding=detected_encoding,
            file_sha256=file_sha256,
            delimiter=",",
            total_rows=0,
            rows=[],
            structural_issues=[
                StructuralIssue(
                    rule_code="EMPTY_CSV",
                    row_number=None,
                    field=None,
                    detail="CSV-файл не содержит данных.",
                )
            ],
        )

    first_line = stripped.splitlines()[0]
    delimiter = _detect_delimiter(first_line)
    reader = csv.reader(io.StringIO(decoded_text), delimiter=delimiter)

    raw_header = next(reader, None)
    if not raw_header:
        return ParsedCsvResult(
            detected_encoding=detected_encoding,
            file_sha256=file_sha256,
            delimiter=delimiter,
            total_rows=0,
            rows=[],
            structural_issues=[
                StructuralIssue(
                    rule_code="EMPTY_CSV",
                    row_number=None,
                    field=None,
                    detail="Отсутствует строка заголовков CSV.",
                )
            ],
        )

    normalized_headers = [
        HEADER_ALIASES.get(col.strip().lstrip("\ufeff").lower(), col.strip().lower())
        for col in raw_header
    ]
    header_set = set(normalized_headers)
    missing = sorted(REQUIRED_CANONICAL_HEADERS - header_set)
    issues: list[StructuralIssue] = []
    if missing:
        found_headers = [col.strip().lstrip("\ufeff") for col in raw_header if col.strip()]
        if found_headers:
            found_preview = ", ".join(found_headers[:12])
            if len(found_headers) > 12:
                found_preview += f" и ещё {len(found_headers) - 12}"
        else:
            found_preview = "заголовки не распознаны"
        missing_ru = [ru for canonical, ru in REQUIRED_HEADERS_RU_ORDER if canonical in missing]
        expected_ru = ", ".join(ru for _, ru in REQUIRED_HEADERS_RU_ORDER)
        issues.append(
            StructuralIssue(
                rule_code="MISSING_REQUIRED_HEADERS",
                row_number=1,
                field=",".join(missing),
                detail=(
                    f"Не хватает обязательных колонок: {', '.join(missing_ru)}. "
                    f"В файле найдены заголовки: {found_preview}. "
                    f"Ожидаются русские колонки: {expected_ru} "
                    "(или англ. op_date, sku_code, size_code, warehouse_code, "
                    "orders_count, avg_price_rub)."
                ),
            )
        )
        return ParsedCsvResult(
            detected_encoding=detected_encoding,
            file_sha256=file_sha256,
            delimiter=delimiter,
            total_rows=0,
            rows=[],
            structural_issues=issues,
        )

    rows: list[ParsedOpsRow] = []
    total_rows = 0
    expected_len = len(normalized_headers)

    for line_no, raw_row in enumerate(reader, start=2):
        if not any(cell.strip() for cell in raw_row):
            continue
        total_rows += 1
        if total_rows > max_rows:
            raise CsvQuotaError(f"Слишком много строк в CSV: превышен лимит {max_rows} строк.")

        if len(raw_row) != expected_len:
            issues.append(
                StructuralIssue(
                    rule_code="SHIFTED_COLUMNS",
                    row_number=line_no,
                    field=None,
                    detail=(
                        f"Row {line_no} has {len(raw_row)} columns, expected {expected_len} "
                        "(possible shifted CSV columns)."
                    ),
                )
            )
            continue

        row_map = dict(zip(normalized_headers, (cell.strip() for cell in raw_row), strict=True))

        def _opt_dec(
            key: str, *, _line: int = line_no, _rm: dict[str, str] = row_map
        ) -> Decimal | None:
            raw_val = _rm.get(key, "")
            if not raw_val:
                return None
            try:
                return parse_decimal_ru(raw_val)
            except InvalidOperation:
                issues.append(
                    StructuralIssue(
                        rule_code="INVALID_DECIMAL",
                        row_number=_line,
                        field=key,
                        detail=f"Invalid numeric value {raw_val!r} in column '{key}'.",
                    )
                )
                return None

        def _opt_int(
            key: str, *, _line: int = line_no, _rm: dict[str, str] = row_map
        ) -> int | None:
            raw_val = _rm.get(key, "")
            if not raw_val:
                return None
            try:
                return _parse_int(raw_val)
            except (ValueError, InvalidOperation):
                issues.append(
                    StructuralIssue(
                        rule_code="INVALID_INTEGER",
                        row_number=_line,
                        field=key,
                        detail=f"Invalid integer value {raw_val!r} in column '{key}'.",
                    )
                )
                return None

        issues_before = len(issues)
        try:
            op_date = _parse_date(row_map["op_date"])
        except ValueError:
            issues.append(
                StructuralIssue(
                    rule_code="INVALID_DATE",
                    row_number=line_no,
                    field="op_date",
                    detail=f"Invalid date {row_map['op_date']!r} on row {line_no}.",
                )
            )
            continue

        sku_code = row_map["sku_code"].strip()
        size_code = row_map["size_code"].strip()
        warehouse_code = row_map["warehouse_code"].strip().lower()
        if not sku_code or not size_code or not warehouse_code:
            issues.append(
                StructuralIssue(
                    rule_code="MISSING_KEY_FIELD",
                    row_number=line_no,
                    field="sku_code/size_code/warehouse_code",
                    detail=f"Row {line_no} has empty key field (sku/size/warehouse).",
                )
            )
            continue

        orders_count = _opt_int("orders_count")
        avg_price_rub = _opt_dec("avg_price_rub")
        if orders_count is None:
            if len(issues) == issues_before:
                issues.append(
                    StructuralIssue(
                        rule_code="MISSING_REQUIRED_VALUE",
                        row_number=line_no,
                        field="orders_count",
                        detail=f"Row {line_no} is missing orders_count.",
                    )
                )
            continue
        if avg_price_rub is None:
            if len(issues) == issues_before:
                issues.append(
                    StructuralIssue(
                        rule_code="MISSING_REQUIRED_VALUE",
                        row_number=line_no,
                        field="avg_price_rub",
                        detail=f"Row {line_no} is missing avg_price_rub.",
                    )
                )
            continue

        is_oos: bool | None = None
        if row_map.get("is_oos", ""):
            try:
                is_oos = _parse_bool(row_map["is_oos"])
            except ValueError:
                issues.append(
                    StructuralIssue(
                        rule_code="INVALID_BOOLEAN",
                        row_number=line_no,
                        field="is_oos",
                        detail=f"Invalid boolean {row_map['is_oos']!r} in is_oos.",
                    )
                )

        override_op = row_map.get("override_op", "").strip().lower() or "upsert"
        if override_op not in ("upsert", "delete"):
            issues.append(
                StructuralIssue(
                    rule_code="INVALID_OVERRIDE_OP",
                    row_number=line_no,
                    field="override_op",
                    detail=f"Unsupported override_op {override_op!r} (expected upsert/delete).",
                )
            )

        parsed = ParsedOpsRow(
            row_number=line_no,
            op_date=op_date,
            sku_code=sku_code,
            size_code=size_code,
            warehouse_code=warehouse_code,
            orders_count=orders_count,
            avg_price_rub=avg_price_rub,
            buyouts_est_count=_opt_int("buyouts_est_count"),
            returns_count=_opt_int("returns_count"),
            orders_revenue_rub=_opt_dec("orders_revenue_rub"),
            net_sales_rub=_opt_dec("net_sales_rub"),
            cogs_rub=_opt_dec("cogs_rub"),
            unit_cogs_rub=_opt_dec("unit_cogs_rub"),
            logistics_rub=_opt_dec("logistics_rub"),
            storage_rub=_opt_dec("storage_rub"),
            commission_rub=_opt_dec("commission_rub"),
            fines_rub=_opt_dec("fines_rub"),
            ad_spend_rub=_opt_dec("ad_spend_rub"),
            tax_est_rub=_opt_dec("tax_est_rub"),
            stock_qty=_opt_int("stock_qty"),
            is_oos=is_oos,
            localization_index=_opt_dec("localization_index"),
            measured_volume_l=_opt_dec("measured_volume_l"),
            drr_pct=_opt_dec("drr_pct"),
            discount_pct=_opt_dec("discount_pct"),
            currency=row_map.get("currency", "").strip().upper() or None,
            vat_rate_pct=_opt_dec("vat_rate_pct"),
            override_op=override_op,
        )
        if len(issues) == issues_before:
            rows.append(parsed)

    return ParsedCsvResult(
        detected_encoding=detected_encoding,
        file_sha256=file_sha256,
        delimiter=delimiter,
        total_rows=total_rows,
        rows=rows,
        structural_issues=issues,
    )
