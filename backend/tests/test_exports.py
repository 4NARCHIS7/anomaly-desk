"""Unit tests for pure-stdlib UTF-8 BOM CSV, OOXML XLSX, and Markdown exports."""

from __future__ import annotations

import io
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import UTC, date, datetime

from backend.app.api.schemas import (
    AnomalyDetailResponse,
    AnomalyListItem,
    AuditLogItemSchema,
    AuditSummarySchema,
    FactEntrySchema,
    FactLedgerSchema,
    OpsEventEvidenceSchema,
    QuoteCandidateSchema,
    ShapleyPayloadSchema,
    WaterfallPayloadSchema,
)
from backend.app.integrations.exports import (
    export_anomalies_list,
    export_incident_detail,
    sanitize_spreadsheet_text,
)


def _sample_detail() -> AnomalyDetailResponse:
    now = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)
    return AnomalyDetailResponse(
        id=uuid.uuid4(),
        sandbox_id=None,
        incident_key="wb_dims_nt_jk_001",
        title_ru="=CMD|' /C calc'!A0 Фантомные габариты <WB>",
        anomaly_kind="phantom_dimensions",
        invariant_code="INV-2",
        severity="critical",
        status="approved",
        proposed_action="draft_mp_dimension_dispute",
        channel_code="wb",
        sku_code="NT-JK-001",
        sku_title="Куртка зимняя",
        size_code="M",
        warehouse_code="Коледино",
        period_start=date(2026, 12, 14),
        period_end=date(2026, 12, 27),
        estimated_impact_rub="-245100.50",
        is_abstention=False,
        evidence_hash="a" * 64,
        version=2,
        has_fact_ledger=True,
        created_at=now,
        updated_at=now,
        fact_ledger=FactLedgerSchema(
            evidence_hash="a" * 64,
            baseline_start=date(2026, 11, 30),
            baseline_end=date(2026, 12, 13),
            facts=[
                FactEntrySchema(
                    id="F1",
                    metric="estimated_impact_rub",
                    raw_value="-245100.50",
                    unit="rub",
                    formatted_ru="\u2212245\u00a0100,50\u00a0₽",
                    formula="SUM(logistics_delta)",
                    sql_filter="channel='wb' AND sku='NT-JK-001'",
                    row_count=14,
                )
            ],
            audit_summary=AuditSummarySchema(
                start_date=date(2026, 12, 14),
                end_date=date(2026, 12, 27),
                completeness_pct="1.0000",
                missing_days=0,
                oos_share_pct="0.0000",
                open_cohorts=0,
                total_cohorts=2,
                open_cohort_share_pct="0.0000",
                accounting_badge="settled",
                audit_status="ok",
            ),
        ),
        waterfall=WaterfallPayloadSchema(
            group_by="channel_sku_warehouse",
            baseline_net_sales_rub="1000000.00",
            current_net_sales_rub="980000.00",
            baseline_net_profit_rub="250000.00",
            current_net_profit_rub="4899.50",
            delta_net_profit_rub="-245100.50",
            baseline_margin_pct="0.2500",
            current_margin_pct="0.0050",
            reconciliation_residual_rub="0.00",
            slices_residual_rub="0.00",
            components=[],
            slices=[],
        ),
        shapley=ShapleyPayloadSchema(
            baseline_orders=500,
            current_orders=490,
            baseline_aov_rub="2500.00",
            current_aov_rub="2500.00",
            baseline_buyout_rate="0.8000",
            current_buyout_rate="0.8000",
            baseline_model_revenue_rub="1000000.00",
            current_model_revenue_rub="980000.00",
            delta_model_rub="-20000.00",
            phi_orders_rub="-20000.00",
            phi_aov_rub="0.00",
            phi_buyout_rub="0.00",
            reconciliation_residual_rub="0.00",
            baseline_actual_net_sales_rub="1000000.00",
            current_actual_net_sales_rub="980000.00",
            actual_net_sales_delta_rub="-20000.00",
            mix_price_residual_rub="0.00",
            dominant_driver="orders",
        ),
        ops_events=[
            OpsEventEvidenceSchema(
                id="E1",
                event_date=date(2026, 12, 14),
                event_type="dimension_remeasure",
                actor="wb_warehouse",
                summary_ru="Переобмер объёма на Коледино.",
                old_value_json={"volume_l": "4.5"},
                new_value_json={"volume_l": "18.0"},
            )
        ],
        reviews=[
            QuoteCandidateSchema(
                id="Q1",
                review_id=1,
                external_ref="WB-REV-1",
                review_date=date(2026, 12, 18),
                rating=4,
                ticket_kind="review",
                size_code="M",
                exact_text_ru="Коробка обычная, куртка отличная.",
            )
        ],
        audit_trail=[
            AuditLogItemSchema(
                id=10,
                from_status="new",
                to_status="approved",
                action_enum="draft_mp_dimension_dispute",
                actor="lead_ops",
                actor_channel="web_ui",
                reason="+SUM(1,2) подтверждаю спор",
                idempotency_key="idem-1234",
                metadata_json={},
                created_at=now,
            )
        ],
    )


def test_formula_injection_guard() -> None:
    assert sanitize_spreadsheet_text("=1+1") == "'=1+1"
    assert sanitize_spreadsheet_text("+SUM(A1:A2)") == "'+SUM(A1:A2)"
    assert sanitize_spreadsheet_text("@IMPORTXML()") == "'@IMPORTXML()"
    assert sanitize_spreadsheet_text("|calc") == "'|calc"
    assert sanitize_spreadsheet_text(" =SUM(A1)") == "' =SUM(A1)"
    assert sanitize_spreadsheet_text("\xa0=1+1") == "'\xa0=1+1"
    assert sanitize_spreadsheet_text("\u200b=1+1") == "'\u200b=1+1"
    assert sanitize_spreadsheet_text("\ufeff=1+1") == "'\ufeff=1+1"
    assert sanitize_spreadsheet_text("＝SUM(A1)") == "'＝SUM(A1)"
    assert sanitize_spreadsheet_text("\n=1+1") == "'\n'=1+1"
    assert sanitize_spreadsheet_text("ok\n=SUM(A1)") == "ok\n'=SUM(A1)"
    assert sanitize_spreadsheet_text("ok\r\n  +1+1") == "ok\r\n'  +1+1"
    assert sanitize_spreadsheet_text("Обычный текст") == "Обычный текст"


def test_export_incident_csv_bom_and_formula_guard() -> None:
    detail = _sample_detail()
    data, media_type, filename = export_incident_detail(detail, fmt="csv")
    assert filename.endswith(".csv")
    assert "text/csv" in media_type
    assert data.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM for Russian Excel
    text = data.decode("utf-8-sig")
    assert ";" in text
    assert "'=CMD|' /C calc'!A0" in text
    assert "'+SUM(1,2)" in text
    assert "-245100.50" in text


def test_export_incident_xlsx_valid_ooxml_zip_and_three_sheets() -> None:
    detail = _sample_detail()
    data, media_type, filename = export_incident_detail(detail, fmt="xlsx")
    assert filename.endswith(".xlsx")
    assert "spreadsheetml.sheet" in media_type

    with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
        names = set(zf.namelist())
        assert {
            "[Content_Types].xml",
            "_rels/.rels",
            "xl/workbook.xml",
            "xl/_rels/workbook.xml.rels",
            "xl/styles.xml",
            "xl/worksheets/sheet1.xml",
            "xl/worksheets/sheet2.xml",
            "xl/worksheets/sheet3.xml",
        }.issubset(names)

        # Every XML file inside the archive must parse cleanly without XML errors
        for member in names:
            ET.fromstring(zf.read(member))

        wb_xml = zf.read("xl/workbook.xml").decode("utf-8")
        assert "Сводка" in wb_xml
        assert "FactLedger" in wb_xml
        assert "Аудит" in wb_xml

        sheet1 = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        # Formula neutralized & XML special chars escaped
        assert "'=CMD|' /C calc'!A0 Фантомные габариты &lt;WB&gt;" in sheet1
        assert "<v>-245100.50</v>" in sheet1

        sheet2 = zf.read("xl/worksheets/sheet2.xml").decode("utf-8")
        assert "estimated_impact_rub" in sheet2
        assert "<v>-245100.50</v>" in sheet2


def test_export_incident_and_list_markdown_and_xlsx() -> None:
    detail = _sample_detail()
    md_bytes, md_type, md_name = export_incident_detail(detail, fmt="md")
    assert md_name.endswith(".md")
    assert "text/markdown" in md_type
    md_text = md_bytes.decode("utf-8")
    assert "FactLedger" in md_text
    assert "\u2212245\u00a0100,50\u00a0₽" in md_text
    assert "Коробка обычная, куртка отличная." in md_text
    assert "lead_ops" in md_text

    item = AnomalyListItem.model_validate(detail.model_dump())
    list_xlsx, _, list_name = export_anomalies_list([item], fmt="xlsx")
    assert list_name == "anomalydesk_incidents.xlsx"
    with zipfile.ZipFile(io.BytesIO(list_xlsx), "r") as zf:
        for member in zf.namelist():
            ET.fromstring(zf.read(member))
        assert "Инциденты" in zf.read("xl/workbook.xml").decode("utf-8")
