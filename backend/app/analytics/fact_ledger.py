"""Deterministic FactLedger (F1..Fn, Q1..Qm, E1..Ek) & EvidencePacket SHA-256 builder."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from backend.app.analytics.audit import PeriodAuditResult
from backend.app.analytics.decimal_utils import ZERO, format_ru, q2, q3, q4
from backend.app.analytics.shapley import ShapleyResult
from backend.app.analytics.waterfall import WaterfallResult


@dataclass(frozen=True, slots=True)
class FactEntry:
    """Single deterministic numerical fact ready for {{F_id}} substitution and UI lineage."""

    id: str
    metric: str
    raw_value: str
    unit: str
    formatted_ru: str
    formula: str
    sql_filter: str
    row_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "metric": self.metric,
            "raw_value": self.raw_value,
            "unit": self.unit,
            "formatted_ru": self.formatted_ru,
            "formula": self.formula,
            "sql_filter": self.sql_filter,
            "row_count": self.row_count,
        }


@dataclass(frozen=True, slots=True)
class QuoteCandidate:
    """Exact buyer review / claim text indexed as Q_id for Stage 3 substring verification."""

    id: str
    review_id: int
    external_ref: str
    review_date: date
    rating: int
    ticket_kind: str
    size_code: str | None
    exact_text_ru: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "review_id": self.review_id,
            "external_ref": self.external_ref,
            "review_date": self.review_date.isoformat(),
            "rating": self.rating,
            "ticket_kind": self.ticket_kind,
            "size_code": self.size_code,
            "exact_text_ru": self.exact_text_ru,
        }


@dataclass(frozen=True, slots=True)
class OpsEventEvidence:
    """Operational changelog record indexed as E_id for Deterministic-First routing."""

    id: str
    event_date: date
    event_type: str
    actor: str
    summary_ru: str
    old_value_json: dict[str, Any] | None
    new_value_json: dict[str, Any] | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "event_date": self.event_date.isoformat(),
            "event_type": self.event_type,
            "actor": self.actor,
            "summary_ru": self.summary_ru,
            "old_value_json": self.old_value_json,
            "new_value_json": self.new_value_json,
        }


@dataclass(frozen=True, slots=True)
class EvidencePacket:
    """Complete deterministic incident evidence bundle with stable SHA-256 hash."""

    incident_key: str
    sandbox_id: str | None
    period_start: date
    period_end: date
    baseline_start: date
    baseline_end: date
    channel_code: str
    sku_code: str | None
    size_code: str | None
    warehouse_code: str | None
    invariant_code: str | None
    is_abstention: bool
    facts: tuple[FactEntry, ...]
    quotes: tuple[QuoteCandidate, ...]
    ops_events: tuple[OpsEventEvidence, ...]
    waterfall: dict[str, Any]
    shapley: dict[str, Any]
    audit_summary: dict[str, Any]
    evidence_hash: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "incident_key": self.incident_key,
            "sandbox_id": self.sandbox_id,
            "period_start": self.period_start.isoformat(),
            "period_end": self.period_end.isoformat(),
            "baseline_start": self.baseline_start.isoformat(),
            "baseline_end": self.baseline_end.isoformat(),
            "channel_code": self.channel_code,
            "sku_code": self.sku_code,
            "size_code": self.size_code,
            "warehouse_code": self.warehouse_code,
            "invariant_code": self.invariant_code,
            "is_abstention": self.is_abstention,
            "facts": [f.to_dict() for f in self.facts],
            "quotes": [q.to_dict() for q in self.quotes],
            "ops_events": [e.to_dict() for e in self.ops_events],
            "waterfall": self.waterfall,
            "shapley": self.shapley,
            "audit_summary": self.audit_summary,
            "evidence_hash": self.evidence_hash,
        }


def serialize_waterfall(wf: WaterfallResult) -> dict[str, Any]:
    """Serialize WaterfallResult into JSON-safe exact decimal strings."""
    return {
        "group_by": wf.group_by,
        "baseline_net_sales_rub": str(wf.baseline.net_sales_rub),
        "current_net_sales_rub": str(wf.current.net_sales_rub),
        "baseline_net_profit_rub": str(wf.baseline.net_profit_rub),
        "current_net_profit_rub": str(wf.current.net_profit_rub),
        "delta_net_profit_rub": str(wf.delta_net_profit_rub),
        "baseline_margin_pct": (
            str(wf.baseline.net_margin_pct) if wf.baseline.net_margin_pct is not None else None
        ),
        "current_margin_pct": (
            str(wf.current.net_margin_pct) if wf.current.net_margin_pct is not None else None
        ),
        "reconciliation_residual_rub": str(wf.reconciliation_residual_rub),
        "slices_residual_rub": str(wf.slices_residual_rub),
        "components": [
            {
                "name": c.name,
                "label_ru": c.label_ru,
                "baseline_rub": str(c.baseline_rub),
                "current_rub": str(c.current_rub),
                "delta_rub": str(c.delta_rub),
            }
            for c in wf.components
        ],
        "slices": [
            {
                "slice_key": s.slice_key,
                "channel_code": s.channel_code,
                "sku_code": s.sku_code,
                "warehouse_code": s.warehouse_code,
                "baseline_profit_rub": str(s.baseline_profit_rub),
                "current_profit_rub": str(s.current_profit_rub),
                "delta_profit_rub": str(s.delta_profit_rub),
                "baseline_margin_pct": (
                    str(s.baseline_margin_pct) if s.baseline_margin_pct is not None else None
                ),
                "current_margin_pct": (
                    str(s.current_margin_pct) if s.current_margin_pct is not None else None
                ),
            }
            for s in wf.slices
        ],
    }


def serialize_shapley(sh: ShapleyResult) -> dict[str, Any]:
    """Serialize ShapleyResult into JSON-safe exact decimal strings."""
    return {
        "baseline_orders": sh.baseline_orders,
        "current_orders": sh.current_orders,
        "baseline_aov_rub": str(sh.baseline_aov_rub),
        "current_aov_rub": str(sh.current_aov_rub),
        "baseline_buyout_rate": str(sh.baseline_buyout_rate),
        "current_buyout_rate": str(sh.current_buyout_rate),
        "baseline_model_revenue_rub": str(sh.baseline_model_revenue_rub),
        "current_model_revenue_rub": str(sh.current_model_revenue_rub),
        "delta_model_rub": str(sh.delta_model_rub),
        "phi_orders_rub": str(sh.phi_orders_rub),
        "phi_aov_rub": str(sh.phi_aov_rub),
        "phi_buyout_rub": str(sh.phi_buyout_rub),
        "reconciliation_residual_rub": str(sh.reconciliation_residual_rub),
        "baseline_actual_net_sales_rub": str(sh.baseline_actual_net_sales_rub),
        "current_actual_net_sales_rub": str(sh.current_actual_net_sales_rub),
        "actual_net_sales_delta_rub": str(sh.actual_net_sales_delta_rub),
        "mix_price_residual_rub": str(sh.mix_price_residual_rub),
        "dominant_driver": sh.dominant_driver,
    }


def serialize_audit_summary(audit: PeriodAuditResult) -> dict[str, Any]:
    """Serialize compact PeriodAuditResult summary for EvidencePacket."""
    return {
        "start_date": audit.start_date.isoformat(),
        "end_date": audit.end_date.isoformat(),
        "completeness_pct": str(audit.completeness_pct),
        "missing_days": len(audit.missing_dates),
        "oos_share_pct": str(audit.oos_share_pct),
        "open_cohorts": audit.open_cohorts,
        "total_cohorts": audit.total_cohorts,
        "open_cohort_share_pct": str(audit.open_cohort_share_pct),
        "accounting_badge": audit.accounting_badge,
        "audit_status": audit.audit_status,
    }


def compute_evidence_hash(canonical_payload: Mapping[str, Any]) -> str:
    """Compute a deterministic SHA-256 hex digest over canonical JSON evidence."""
    encoded = json.dumps(
        canonical_payload,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _build_sql_filter(
    *,
    channel_code: str,
    sku_code: str | None,
    size_code: str | None,
    warehouse_code: str | None,
    start: date,
    end: date,
) -> str:
    parts = [f"channel='{channel_code}'"]
    if sku_code:
        parts.append(f"sku='{sku_code}'")
    if size_code:
        parts.append(f"size='{size_code}'")
    if warehouse_code:
        parts.append(f"warehouse='{warehouse_code}'")
    parts.append(f"op_date BETWEEN '{start.isoformat()}' AND '{end.isoformat()}'")
    return " AND ".join(parts)


def build_evidence_packet(
    *,
    incident_key: str,
    sandbox_id: str | None,
    period_start: date,
    period_end: date,
    baseline_start: date,
    baseline_end: date,
    channel_code: str,
    sku_code: str | None,
    size_code: str | None,
    warehouse_code: str | None,
    invariant_code: str | None,
    is_abstention: bool,
    estimated_impact_rub: Decimal | None,
    waterfall: WaterfallResult,
    shapley: ShapleyResult,
    audit: PeriodAuditResult,
    extra_metrics: Mapping[str, Any] | None = None,
    reviews: Sequence[Mapping[str, Any]] = (),
    ops_events: Sequence[Mapping[str, Any]] = (),
) -> EvidencePacket:
    """Build deterministic FactLedger (F1..Fn), quotes (Q1..Qm), ops_events (E1..Ek), and hash."""
    cur_filter = _build_sql_filter(
        channel_code=channel_code,
        sku_code=sku_code,
        size_code=size_code,
        warehouse_code=warehouse_code,
        start=period_start,
        end=period_end,
    )
    base_filter = _build_sql_filter(
        channel_code=channel_code,
        sku_code=sku_code,
        size_code=size_code,
        warehouse_code=warehouse_code,
        start=baseline_start,
        end=baseline_end,
    )
    cur_rows = waterfall.current.row_count
    total_rows = waterfall.baseline.row_count + cur_rows

    facts: list[FactEntry] = []

    def _add_fact(
        metric: str,
        val: Decimal,
        unit: str,
        formula: str,
        sql_filter: str,
        row_count: int,
        *,
        signed: bool = False,
        places: int = 2,
    ) -> None:
        fid = f"F{len(facts) + 1}"
        if places == 4:
            raw_str = str(q4(val))
        elif places == 3:
            raw_str = str(q3(val))
        elif places == 0:
            raw_str = str(int(val))
        else:
            raw_str = str(q2(val))
        facts.append(
            FactEntry(
                id=fid,
                metric=metric,
                raw_value=raw_str,
                unit=unit,
                formatted_ru=format_ru(val, unit, signed=signed),
                formula=formula,
                sql_filter=sql_filter,
                row_count=row_count,
            )
        )

    # Core P&L & Waterfall facts
    if estimated_impact_rub is not None:
        _add_fact(
            "estimated_impact_rub",
            estimated_impact_rub,
            "rub",
            "Оценка финансового эффекта инцидента в периоде",
            cur_filter,
            cur_rows,
            signed=True,
        )
    _add_fact(
        "current_net_sales_rub",
        waterfall.current.net_sales_rub,
        "rub",
        "SUM(net_sales_rub)",
        cur_filter,
        cur_rows,
    )
    _add_fact(
        "current_net_profit_rub",
        waterfall.current.net_profit_rub,
        "rub",
        "SUM(net_sales - cogs - logistics - storage - commission - fines - ad_spend - tax_est)",
        cur_filter,
        cur_rows,
        signed=True,
    )
    _add_fact(
        "baseline_net_profit_rub",
        waterfall.baseline.net_profit_rub,
        "rub",
        "SUM(net_profit_rub) в базовом периоде",
        base_filter,
        waterfall.baseline.row_count,
        signed=True,
    )
    _add_fact(
        "delta_net_profit_rub",
        waterfall.delta_net_profit_rub,
        "rub",
        "current_net_profit_rub - baseline_net_profit_rub",
        f"{cur_filter} vs {base_filter}",
        total_rows,
        signed=True,
    )
    if waterfall.current.net_margin_pct is not None:
        _add_fact(
            "current_net_margin_pct",
            waterfall.current.net_margin_pct,
            "pct",
            "current_net_profit_rub / current_net_sales_rub",
            cur_filter,
            cur_rows,
            places=4,
        )
    if waterfall.baseline.net_margin_pct is not None:
        _add_fact(
            "baseline_net_margin_pct",
            waterfall.baseline.net_margin_pct,
            "pct",
            "baseline_net_profit_rub / baseline_net_sales_rub",
            base_filter,
            waterfall.baseline.row_count,
            places=4,
        )

    # Top adverse waterfall component
    worst_comp = min(waterfall.components, key=lambda c: c.delta_rub)
    if worst_comp.delta_rub < ZERO:
        _add_fact(
            f"waterfall_driver_{worst_comp.name}_rub",
            worst_comp.delta_rub,
            "rub",
            f"Вклад фактора '{worst_comp.name}' в изменение чистой прибыли",
            f"{cur_filter} vs {base_filter}",
            total_rows,
            signed=True,
        )

    # 3-factor Shapley revenue facts
    _add_fact(
        "shapley_phi_orders_rub",
        shapley.phi_orders_rub,
        "rub",
        "Shapley(Orders) в R = Orders × AOV × BuyoutRate (3! = 6 перестановок)",
        f"{cur_filter} vs {base_filter}",
        total_rows,
        signed=True,
    )
    _add_fact(
        "shapley_phi_aov_rub",
        shapley.phi_aov_rub,
        "rub",
        "Shapley(AOV) в R = Orders × AOV × BuyoutRate (3! = 6 перестановок)",
        f"{cur_filter} vs {base_filter}",
        total_rows,
        signed=True,
    )
    _add_fact(
        "shapley_phi_buyout_rub",
        shapley.phi_buyout_rub,
        "rub",
        "Shapley(BuyoutRate) в R = Orders × AOV × BuyoutRate (3! = 6 перестановок)",
        f"{cur_filter} vs {base_filter}",
        total_rows,
        signed=True,
    )

    # Domain-specific invariant facts (deterministic ordering by key)
    metrics_spec: tuple[tuple[str, str, str, bool, int], ...] = (
        ("declared_volume_l", "liters", "skus.declared_volume_l", False, 3),
        ("measured_volume_l", "liters", "MAX(effective_daily_ops.measured_volume_l)", False, 3),
        (
            "volume_delta_pct",
            "pct",
            "(measured_volume_l - declared_volume_l) / declared_volume_l",
            True,
            4,
        ),
        (
            "baseline_logistics_per_unit_rub",
            "rub",
            "MEDIAN(logistics_rub / orders_count) в базе",
            False,
            2,
        ),
        (
            "current_logistics_per_unit_rub",
            "rub",
            "SUM(logistics_rub) / SUM(orders_count) в окне инцидента",
            False,
            2,
        ),
        (
            "logistics_ratio",
            "ratio",
            "current_logistics_per_unit_rub / baseline_logistics_per_unit_rub",
            False,
            4,
        ),
        ("localization_index", "pct", "AVG(localization_index)", False, 4),
        (
            "zombie_ad_spend_rub",
            "rub",
            "SUM(ad_spend_rub) WHERE core_size AND (is_oos OR stock_qty = 0)",
            False,
            2,
        ),
        (
            "baseline_buyout_rate",
            "pct",
            "MEDIAN(settled_buyout_rate) WHERE is_cohort_closed = true (база)",
            False,
            4,
        ),
        (
            "current_buyout_rate",
            "pct",
            "SUM(settled_buyout_units) / SUM(ordered_units) WHERE is_cohort_closed = true",
            False,
            4,
        ),
        ("buyout_drop_pp", "pp", "current_buyout_rate - baseline_buyout_rate", True, 4),
        ("min_avg_price_rub", "rub", "MIN(avg_price_rub) при orders_count > 0", False, 2),
        ("sku_cogs_rub", "rub", "skus.cogs_rub", False, 2),
        (
            "margin_drift_4w_pp",
            "pp",
            "net_margin_week_4 - net_margin_week_0",
            True,
            4,
        ),
        (
            "closed_baseline_buyout_rate",
            "pct",
            "MEDIAN(settled_buyout_rate) закрытых когорт",
            False,
            4,
        ),
        (
            "open_apparent_buyout_rate",
            "pct",
            "SUM(settled_buyout_units) / SUM(ordered_units) открытых когорт",
            False,
            4,
        ),
        (
            "settlement_lag_days",
            "days",
            "channels.settlement_lag_days",
            False,
            0,
        ),
    )
    extra = extra_metrics or {}
    extra_row_count = int(extra.get("row_count") or cur_rows)
    for key, unit, formula, signed, places in metrics_spec:
        val = extra.get(key)
        if val is None:
            continue
        _add_fact(
            key,
            Decimal(str(val)),
            unit,
            formula,
            cur_filter,
            extra_row_count,
            signed=signed,
            places=places,
        )

    # Open cohort share fact for transparent accounting contour lineage
    _add_fact(
        "open_cohort_share_pct",
        audit.open_cohort_share_pct,
        "pct",
        "open_cohorts / total_cohorts в weekly_settlement",
        f"channel='{channel_code}' AND order_cohort_week <= '{period_end.isoformat()}'",
        audit.total_cohorts,
        places=4,
    )

    # Deterministic Q_id quote candidates sorted by (review_date, external_ref)
    sorted_reviews = sorted(
        reviews,
        key=lambda r: (str(r["review_date"]), str(r["external_ref"])),
    )
    quotes = tuple(
        QuoteCandidate(
            id=f"Q{idx + 1}",
            review_id=int(r["id"]),
            external_ref=str(r["external_ref"]),
            review_date=(
                r["review_date"]
                if isinstance(r["review_date"], date)
                else date.fromisoformat(str(r["review_date"]))
            ),
            rating=int(r["rating"]),
            ticket_kind=str(r["ticket_kind"]),
            size_code=str(r["size_code"]) if r.get("size_code") is not None else None,
            exact_text_ru=str(r["text_ru"]),
        )
        for idx, r in enumerate(sorted_reviews)
    )

    # Deterministic E_id ops_events sorted by (event_date, event_type, summary_ru)
    sorted_events = sorted(
        ops_events,
        key=lambda e: (str(e["event_date"]), str(e["event_type"]), str(e["summary_ru"])),
    )
    event_items = tuple(
        OpsEventEvidence(
            id=f"E{idx + 1}",
            event_date=(
                e["event_date"]
                if isinstance(e["event_date"], date)
                else date.fromisoformat(str(e["event_date"]))
            ),
            event_type=str(e["event_type"]),
            actor=str(e["actor"]),
            summary_ru=str(e["summary_ru"]),
            old_value_json=e.get("old_value_json"),
            new_value_json=e.get("new_value_json"),
        )
        for idx, e in enumerate(sorted_events)
    )

    wf_dict = serialize_waterfall(waterfall)
    sh_dict = serialize_shapley(shapley)
    audit_dict = serialize_audit_summary(audit)

    hash_input = {
        "incident_key": incident_key,
        "sandbox_id": sandbox_id,
        "period_start": period_start.isoformat(),
        "period_end": period_end.isoformat(),
        "baseline_start": baseline_start.isoformat(),
        "baseline_end": baseline_end.isoformat(),
        "channel_code": channel_code,
        "sku_code": sku_code,
        "size_code": size_code,
        "warehouse_code": warehouse_code,
        "invariant_code": invariant_code,
        "is_abstention": is_abstention,
        "facts": [f.to_dict() for f in facts],
        "quotes": [q.to_dict() for q in quotes],
        "ops_events": [e.to_dict() for e in event_items],
        "waterfall": wf_dict,
        "shapley": sh_dict,
        "audit_summary": audit_dict,
    }
    evidence_hash = compute_evidence_hash(hash_input)

    return EvidencePacket(
        incident_key=incident_key,
        sandbox_id=sandbox_id,
        period_start=period_start,
        period_end=period_end,
        baseline_start=baseline_start,
        baseline_end=baseline_end,
        channel_code=channel_code,
        sku_code=sku_code,
        size_code=size_code,
        warehouse_code=warehouse_code,
        invariant_code=invariant_code,
        is_abstention=is_abstention,
        facts=tuple(facts),
        quotes=quotes,
        ops_events=event_items,
        waterfall=wf_dict,
        shapley=sh_dict,
        audit_summary=audit_dict,
        evidence_hash=evidence_hash,
    )
