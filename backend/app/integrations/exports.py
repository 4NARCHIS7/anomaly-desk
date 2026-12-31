"""Pure-stdlib CSV (UTF-8 BOM), OOXML XLSX (zipfile + XML), and Markdown incident exports."""

from __future__ import annotations

import csv
import io
import re
import unicodedata
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal
from xml.sax.saxutils import escape

from backend.app.api.schemas import AnomalyDetailResponse, AnomalyListItem

ExportFormat = Literal["csv", "xlsx", "md"]

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "|")
_XML_ILLEGAL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_LINE_SPLIT_RE = re.compile(r"(\r\n|\r|\n)")
_SHEET_NAME_INVALID_RE = re.compile(r"[\[\]:*?/\\]")
_FILENAME_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")

CellValue = str | int | Decimal | None


@dataclass(frozen=True, slots=True)
class XlsxSheet:
    """In-memory worksheet model for minimal stdlib OOXML `.xlsx` serialization."""

    name: str
    headers: tuple[str, ...]
    rows: tuple[tuple[CellValue, ...], ...]


def sanitize_filename(name: str, *, fallback: str = "export") -> str:
    """Sanitize Content-Disposition filename to safe ASCII characters."""
    cleaned = _FILENAME_SAFE_RE.sub("_", name).strip("._-")
    return (cleaned or fallback)[:80]


def _starts_with_formula_prefix(text: str) -> bool:
    """Return True if text begins with a formula trigger after skipping Unicode whitespace/Cf."""
    idx = 0
    length = len(text)
    while idx < length and (text[idx].isspace() or unicodedata.category(text[idx]) == "Cf"):
        idx += 1
    if idx >= length:
        return False
    normalized_head = unicodedata.normalize("NFKC", text[idx : idx + 2])
    return bool(normalized_head) and normalized_head[0] in _FORMULA_PREFIXES


def sanitize_spreadsheet_text(value: str) -> str:
    """Strip XML-illegal control chars and neutralize CSV/XLSX formula injection payloads."""
    cleaned = _XML_ILLEGAL_RE.sub("", value)
    if not cleaned:
        return cleaned

    orig_starts_risky = _starts_with_formula_prefix(cleaned)

    # Neutralize risky lines after any embedded newline/carriage-return too
    if "\n" in cleaned or "\r" in cleaned:
        parts = _LINE_SPLIT_RE.split(cleaned)
        rebuilt: list[str] = []
        for idx, part in enumerate(parts):
            if idx % 2 == 1:
                rebuilt.append(part)
            elif part and _starts_with_formula_prefix(part):
                rebuilt.append("'" + part)
            else:
                rebuilt.append(part)
        cleaned = "".join(rebuilt)

    if orig_starts_risky and not cleaned.startswith("'"):
        return "'" + cleaned
    return cleaned


def _clean_xml_text(value: str) -> str:
    return escape(_XML_ILLEGAL_RE.sub("", value))


def _sanitize_sheet_name(name: str, index: int) -> str:
    cleaned = _SHEET_NAME_INVALID_RE.sub("_", name).strip()[:31]
    return cleaned or f"Sheet{index}"


def _col_letter(col_idx_1based: int) -> str:
    """Convert 1-based column index to Excel column letters (1->A, 27->AA)."""
    chars: list[str] = []
    n = col_idx_1based
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(ord("A") + rem))
    return "".join(reversed(chars))


def _parse_optional_decimal(val: str | None) -> Decimal | None:
    if val is None or not val.strip():
        return None
    try:
        return Decimal(val)
    except InvalidOperation:
        return None


def _build_worksheet_xml(sheet: XlsxSheet) -> str:
    col_widths: list[int] = [max(10, len(h) + 3) for h in sheet.headers]
    for row in sheet.rows:
        for idx, cell in enumerate(row):
            if idx < len(col_widths) and cell is not None:
                col_widths[idx] = min(56, max(col_widths[idx], len(str(cell)) + 2))

    cols_xml = "".join(
        f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>'
        for i, w in enumerate(col_widths, start=1)
    )

    row_xml_parts: list[str] = []
    # Header row (row 1, bold style s="1")
    hdr_cells = []
    for c_idx, title in enumerate(sheet.headers, start=1):
        ref = f"{_col_letter(c_idx)}1"
        safe_title = _clean_xml_text(sanitize_spreadsheet_text(title))
        hdr_cells.append(
            f'<c r="{ref}" s="1" t="inlineStr">'
            f'<is><t xml:space="preserve">{safe_title}</t></is></c>'
        )
    row_xml_parts.append(f'<row r="1">{"".join(hdr_cells)}</row>')

    # Data rows (row 2+)
    for r_idx, row in enumerate(sheet.rows, start=2):
        cells: list[str] = []
        for c_idx, val in enumerate(row, start=1):
            ref = f"{_col_letter(c_idx)}{r_idx}"
            if val is None:
                continue
            if isinstance(val, bool):
                safe_b = "Да" if val else "Нет"
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{safe_b}</t></is></c>')
            elif isinstance(val, int):
                cells.append(f'<c r="{ref}" t="n"><v>{val}</v></c>')
            elif isinstance(val, Decimal):
                # Exact Decimal string without float conversion
                cells.append(f'<c r="{ref}" s="2" t="n"><v>{format(val, "f")}</v></c>')
            else:
                safe_txt = _clean_xml_text(sanitize_spreadsheet_text(str(val)))
                cells.append(
                    f'<c r="{ref}" t="inlineStr">'
                    f'<is><t xml:space="preserve">{safe_txt}</t></is></c>'
                )
        row_xml_parts.append(f'<row r="{r_idx}">{"".join(cells)}</row>')

    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<cols>{cols_xml}</cols>"
        f"<sheetData>{''.join(row_xml_parts)}</sheetData>"
        "</worksheet>"
    )


def build_ooxml_xlsx(sheets: Sequence[XlsxSheet]) -> bytes:
    """Build a valid multi-sheet `.xlsx` archive using pure Python 3.12 stdlib."""
    if not sheets:
        raise ValueError("At least one worksheet is required.")

    sheet_entries = [
        (_sanitize_sheet_name(sh.name, idx), sh) for idx, sh in enumerate(sheets, start=1)
    ]

    overrides = "".join(
        f'<Override PartName="/xl/worksheets/sheet{idx}.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        for idx in range(1, len(sheet_entries) + 1)
    )
    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        f"{overrides}"
        "</Types>"
    )

    root_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        "</Relationships>"
    )

    wb_sheets_xml = "".join(
        f'<sheet name="{escape(name)}" sheetId="{idx}" r:id="rId{idx}"/>'
        for idx, (name, _) in enumerate(sheet_entries, start=1)
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f"<sheets>{wb_sheets_xml}</sheets>"
        "</workbook>"
    )

    wb_rels_items = "".join(
        f'<Relationship Id="rId{idx}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        f'Target="worksheets/sheet{idx}.xml"/>'
        for idx in range(1, len(sheet_entries) + 1)
    )
    styles_rid = f"rId{len(sheet_entries) + 1}"
    wb_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f"{wb_rels_items}"
        f'<Relationship Id="{styles_rid}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
        "</Relationships>"
    )

    # Style 0: default; Style 1: bold header + subtle fill; Style 2: 2-decimal number format
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2">'
        '<font><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><name val="Calibri"/></font>'
        "</fonts>"
        '<fills count="3">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFEEF2F7"/></patternFill></fill>'
        "</fills>"
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>'
        "</cellStyleXfs>"
        '<cellXfs count="3">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>'
        '<xf numFmtId="2" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
        "</cellXfs>"
        "</styleSheet>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml.encode("utf-8"))
        zf.writestr("_rels/.rels", root_rels_xml.encode("utf-8"))
        zf.writestr("xl/workbook.xml", workbook_xml.encode("utf-8"))
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels_xml.encode("utf-8"))
        zf.writestr("xl/styles.xml", styles_xml.encode("utf-8"))
        for idx, (_, sheet) in enumerate(sheet_entries, start=1):
            zf.writestr(
                f"xl/worksheets/sheet{idx}.xml",
                _build_worksheet_xml(sheet).encode("utf-8"),
            )
    return buf.getvalue()


def _format_csv_cell(val: CellValue) -> str:
    if val is None:
        return ""
    if isinstance(val, Decimal):
        return format(val, "f")
    if isinstance(val, int):
        return str(val)
    return sanitize_spreadsheet_text(str(val))


def _render_csv_bom(headers: Sequence[str], rows: Sequence[Sequence[CellValue]]) -> bytes:
    """Serialize UTF-8 BOM semicolon-delimited CSV ready for Russian Excel."""
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";", quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    writer.writerow([sanitize_spreadsheet_text(h) for h in headers])
    for row in rows:
        writer.writerow([_format_csv_cell(c) for c in row])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


# --- Incident list exports ---

_LIST_HEADERS: tuple[str, ...] = (
    "ID",
    "Ключ инцидента",
    "Название",
    "Канал",
    "SKU",
    "Размер",
    "Склад",
    "Инвариант",
    "Критичность",
    "Статус",
    "Версия",
    "Abstention",
    "Предложенное действие",
    "Оценка влияния (RUB)",
    "Период с",
    "Период по",
)


def _list_rows(items: Sequence[AnomalyListItem]) -> tuple[tuple[CellValue, ...], ...]:
    rows: list[tuple[CellValue, ...]] = []
    for item in items:
        rows.append(
            (
                str(item.id),
                item.incident_key,
                item.title_ru,
                item.channel_code,
                item.sku_code or "",
                item.size_code or "",
                item.warehouse_code or "",
                item.invariant_code or "",
                item.severity,
                item.status,
                item.version,
                "Да" if item.is_abstention else "Нет",
                item.proposed_action or "",
                _parse_optional_decimal(item.estimated_impact_rub),
                item.period_start.isoformat(),
                item.period_end.isoformat(),
            )
        )
    return tuple(rows)


def export_anomalies_list(
    items: Sequence[AnomalyListItem],
    *,
    fmt: ExportFormat,
) -> tuple[bytes, str, str]:
    """Export filtered CoW incident list as CSV (UTF-8 BOM), XLSX (OOXML), or Markdown."""
    rows = _list_rows(items)
    if fmt == "csv":
        return (
            _render_csv_bom(_LIST_HEADERS, rows),
            "text/csv; charset=utf-8",
            "anomalydesk_incidents.csv",
        )
    if fmt == "xlsx":
        data = build_ooxml_xlsx([XlsxSheet(name="Инциденты", headers=_LIST_HEADERS, rows=rows)])
        return (
            data,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "anomalydesk_incidents.xlsx",
        )

    # Markdown
    lines = [
        "# AnomalyDesk — Реестр инцидентов",
        "",
        f"Всего инцидентов: **{len(items)}**",
        "",
        "| Канал | SKU | Название | Инвариант | Статус (v) | Влияние (RUB) | Действие |",
        "|---|---|---|---|---|---:|---|",
    ]
    for item in items:
        impact = item.estimated_impact_rub if item.estimated_impact_rub is not None else "—"
        title_esc = item.title_ru.replace("|", "\\|")
        lines.append(
            f"| `{item.channel_code}` | `{item.sku_code or '—'}` | {title_esc} | "
            f"`{item.invariant_code or '—'}` | `{item.status}` (v{item.version}) | "
            f"`{impact}` | `{item.proposed_action or '—'}` |"
        )
    return (
        ("\n".join(lines) + "\n").encode("utf-8"),
        "text/markdown; charset=utf-8",
        ("anomalydesk_incidents.md"),
    )


# --- Single incident exports ---


def export_incident_detail(
    detail: AnomalyDetailResponse,
    *,
    fmt: ExportFormat,
) -> tuple[bytes, str, str]:
    """Export one incident with verified FactLedger numbers, quotes, events, and audit trail."""
    base_name = sanitize_filename(f"incident_{detail.incident_key}", fallback="incident")

    summary_headers = ("Поле", "Значение")
    summary_rows: tuple[tuple[CellValue, ...], ...] = (
        ("ID", str(detail.id)),
        ("Ключ инцидента", detail.incident_key),
        ("Название", detail.title_ru),
        ("Канал", detail.channel_code),
        ("SKU", detail.sku_code or ""),
        ("Наименование SKU", detail.sku_title or ""),
        ("Размер", detail.size_code or ""),
        ("Склад", detail.warehouse_code or ""),
        ("Инвариант", detail.invariant_code or ""),
        ("Критичность", detail.severity),
        ("Статус", detail.status),
        ("Версия (optimistic lock)", detail.version),
        ("Abstention", "Да" if detail.is_abstention else "Нет"),
        ("Предложенное действие (enum)", detail.proposed_action or ""),
        ("Оценка влияния (RUB)", _parse_optional_decimal(detail.estimated_impact_rub)),
        ("Период анализа", f"{detail.period_start.isoformat()} — {detail.period_end.isoformat()}"),
        (
            "Базовый период",
            f"{detail.fact_ledger.baseline_start.isoformat()} — "
            f"{detail.fact_ledger.baseline_end.isoformat()}",
        ),
        ("Контур учёта", detail.fact_ledger.audit_summary.accounting_badge),
        ("Evidence Hash (SHA-256)", detail.fact_ledger.evidence_hash),
        (
            "Waterfall Δ Net Profit (RUB)",
            _parse_optional_decimal(detail.waterfall.delta_net_profit_rub),
        ),
        (
            "Waterfall невязка (RUB)",
            _parse_optional_decimal(detail.waterfall.reconciliation_residual_rub),
        ),
        ("Shapley ведущий драйвер", detail.shapley.dominant_driver),
        (
            "Shapley невязка (RUB)",
            _parse_optional_decimal(detail.shapley.reconciliation_residual_rub),
        ),
    )

    fact_headers = (
        "Fact ID",
        "Метрика",
        "Отображение (RU)",
        "Точное значение (Decimal)",
        "Единица",
        "Формула",
        "SQL-фильтр",
        "Строк",
    )
    fact_rows: tuple[tuple[CellValue, ...], ...] = tuple(
        (
            f.id,
            f.metric,
            f.formatted_ru,
            _parse_optional_decimal(f.raw_value) or f.raw_value,
            f.unit,
            f.formula,
            f.sql_filter,
            f.row_count,
        )
        for f in detail.fact_ledger.facts
    )

    audit_headers = (
        "ID",
        "Из статуса",
        "В статус",
        "Действие (enum)",
        "Актор",
        "Канал",
        "Причина",
        "Idempotency-Key",
        "Время (UTC)",
    )
    audit_rows: tuple[tuple[CellValue, ...], ...] = tuple(
        (
            a.id,
            a.from_status or "",
            a.to_status,
            a.action_enum or "",
            a.actor,
            a.actor_channel,
            a.reason or "",
            a.idempotency_key or "",
            a.created_at.isoformat(),
        )
        for a in detail.audit_trail
    )

    if fmt == "xlsx":
        data = build_ooxml_xlsx(
            [
                XlsxSheet(name="Сводка", headers=summary_headers, rows=summary_rows),
                XlsxSheet(name="FactLedger", headers=fact_headers, rows=fact_rows),
                XlsxSheet(name="Аудит", headers=audit_headers, rows=audit_rows),
            ]
        )
        return (
            data,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            f"{base_name}.xlsx",
        )

    if fmt == "csv":
        combined_headers = (
            "Секция",
            "Ключ / ID",
            "Поле / Метрика",
            "Значение / RU",
            "Точное (Decimal)",
            "Формула / Комментарий",
            "SQL / Метаданные",
        )
        combined_rows: list[tuple[CellValue, ...]] = []
        for k, v in summary_rows:
            combined_rows.append(("summary", "", k, v, "", "", ""))
        for f in detail.fact_ledger.facts:
            combined_rows.append(
                (
                    "fact_ledger",
                    f.id,
                    f.metric,
                    f.formatted_ru,
                    _parse_optional_decimal(f.raw_value) or f.raw_value,
                    f.formula,
                    f.sql_filter,
                )
            )
        for q in detail.reviews:
            combined_rows.append(
                (
                    "quote",
                    q.id,
                    q.external_ref,
                    q.exact_text_ru,
                    q.rating,
                    q.ticket_kind,
                    q.review_date.isoformat(),
                )
            )
        for a in detail.audit_trail:
            combined_rows.append(
                (
                    "audit",
                    a.id,
                    f"{a.from_status or '-'} -> {a.to_status}",
                    a.action_enum or "",
                    a.actor,
                    a.reason or "",
                    a.created_at.isoformat(),
                )
            )
        return (
            _render_csv_bom(combined_headers, combined_rows),
            "text/csv; charset=utf-8",
            f"{base_name}.csv",
        )

    # Markdown report with verified FactLedger numbers and exact quotes
    md: list[str] = [
        f"# Инцидент: {detail.title_ru}",
        "",
        f"- **ID:** `{detail.id}` | **Ключ:** `{detail.incident_key}`",
        f"- **Канал:** `{detail.channel_code}` | **SKU:** `{detail.sku_code or '—'}` "
        f"| **Размер:** `{detail.size_code or '—'}` | **Склад:** `{detail.warehouse_code or '—'}`",
        f"- **Статус:** `{detail.status}` (version `{detail.version}`) | "
        f"**Критичность:** `{detail.severity}` | **Инвариант:** `{detail.invariant_code or '—'}`",
        f"- **Предложенное действие:** `{detail.proposed_action or '—'}` | "
        f"**Abstention:** `{'true' if detail.is_abstention else 'false'}`",
        f"- **Период:** `{detail.period_start.isoformat()}` — `{detail.period_end.isoformat()}` "
        f"(база `{detail.fact_ledger.baseline_start.isoformat()}` — "
        f"`{detail.fact_ledger.baseline_end.isoformat()}`)",
        f"- **Контур учёта:** `{detail.fact_ledger.audit_summary.accounting_badge}` | "
        f"**Evidence SHA-256:** `{detail.fact_ledger.evidence_hash}`",
        "",
        "## Проверенные факты (FactLedger)",
        "",
        "| ID | Метрика | Значение (RU) | Raw Decimal | Формула | SQL-фильтр | Строк |",
        "|---|---|---:|---:|---|---|---:|",
    ]
    for f in detail.fact_ledger.facts:
        md.append(
            f"| `{f.id}` | `{f.metric}` | {f.formatted_ru} | `{f.raw_value}` | "
            f"{f.formula.replace('|', '\\|')} | `{f.sql_filter.replace('|', '\\|')}` | "
            f"{f.row_count} |"
        )

    md.extend(
        [
            "",
            "## P&L Waterfall и Shapley",
            "",
            f"- **Net Profit (база → факт):** `{detail.waterfall.baseline_net_profit_rub}` → "
            f"`{detail.waterfall.current_net_profit_rub}` RUB "
            f"(Δ `{detail.waterfall.delta_net_profit_rub}` RUB, невязка "
            f"`{detail.waterfall.reconciliation_residual_rub}` RUB).",
            f"- **Shapley (Orders × AOV × Buyout):** ведущий драйвер "
            f"`{detail.shapley.dominant_driver}` "
            f"(φ_orders=`{detail.shapley.phi_orders_rub}`, "
            f"φ_aov=`{detail.shapley.phi_aov_rub}`, "
            f"φ_buyout=`{detail.shapley.phi_buyout_rub}`, "
            f"невязка `{detail.shapley.reconciliation_residual_rub}` RUB).",
        ]
    )

    if detail.ops_events:
        md.extend(["", "## Операционные события (ops_events)", ""])
        for ev in detail.ops_events:
            md.append(
                f"- `{ev.id}` ({ev.event_date.isoformat()}, `{ev.event_type}`, `{ev.actor}`): "
                f"{ev.summary_ru}"
            )

    if detail.reviews:
        md.extend(["", "## Точные цитаты (customer_reviews)", ""])
        for q in detail.reviews:
            md.append(
                f"- `{q.id}` (`{q.external_ref}`, {q.review_date.isoformat()}, ★{q.rating}): "
                f"«{q.exact_text_ru}»"
            )

    if detail.audit_trail:
        md.extend(
            [
                "",
                "## Журнал решений HITL (audit_trail)",
                "",
                "| Время (UTC) | Переход | Действие | Актор | Канал | Причина |",
                "|---|---|---|---|---|---|",
            ]
        )
        for a in detail.audit_trail:
            md.append(
                f"| `{a.created_at.isoformat()}` | `{a.from_status or '—'} → {a.to_status}` | "
                f"`{a.action_enum or '—'}` | `{a.actor}` | `{a.actor_channel}` | "
                f"{(a.reason or '—').replace('|', '\\|')} |"
            )

    return ("\n".join(md) + "\n").encode("utf-8"), "text/markdown; charset=utf-8", f"{base_name}.md"
