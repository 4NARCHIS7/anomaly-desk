"""Stage 3 REST API v1 endpoints: Grounded AI explain, live $0 Test Verifier, and Eval report."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request, status
from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.ai.budget import IpHourlyRateLimiter, hash_client_ip
from backend.app.ai.service import build_deterministic_payload, explain_anomaly
from backend.app.ai.types import (
    CandidateExplanation,
    CitedQuoteCandidate,
    RootCauseCandidate,
)
from backend.app.ai.verifier import verify_and_render
from backend.app.analytics.scanner import build_evidence_for_anomaly
from backend.app.api.deps import (
    extract_client_ip,
    get_db_session,
    get_eval_report_path,
    get_ip_rate_limiter,
    get_optional_sandbox,
    get_settings,
)
from backend.app.api.presenters import present_evidence_dict
from backend.app.api.schemas import (
    EvalReportResponse,
    ExplainAnomalyRequest,
    ExplainAnomalyResponse,
    RenderedSegmentSchema,
    TestVerifierPreset,
    TestVerifierRequest,
    TestVerifierResponse,
    VerifierSummarySchema,
)
from backend.app.config import Settings
from backend.app.models import Anomaly, Sandbox

router = APIRouter(prefix="/api/v1", tags=["ai-and-eval"])
_SEGMENTS_ADAPTER: TypeAdapter[list[RenderedSegmentSchema]] = TypeAdapter(
    list[RenderedSegmentSchema]
)


def _builtin_verifier_sample_evidence() -> dict[str, Any]:
    """Read-only built-in sample EvidencePacket powering standalone $0 Test Verifier."""
    return {
        "incident_key": "demo_wb_defective_batch_nt_sw_002",
        "sandbox_id": None,
        "period_start": "2026-12-14",
        "period_end": "2026-12-27",
        "baseline_start": "2026-11-30",
        "baseline_end": "2026-12-13",
        "channel_code": "wb",
        "sku_code": "NT-SW-002",
        "size_code": "L",
        "warehouse_code": "Коледино",
        "invariant_code": "INV-4",
        "is_abstention": False,
        "facts": [
            {
                "id": "F1",
                "metric": "estimated_impact_rub",
                "raw_value": "-184210.00",
                "unit": "rub",
                "formatted_ru": "\u2212184\u00a0210,00\u00a0₽",
                "formula": "Оценка финансового эффекта инцидента в периоде",
                "sql_filter": "channel='wb' AND sku='NT-SW-002' AND size='L'",
                "row_count": 14,
            },
            {
                "id": "F2",
                "metric": "baseline_buyout_rate",
                "raw_value": "0.6800",
                "unit": "pct",
                "formatted_ru": "68,0%",
                "formula": "MEDIAN(settled_buyout_rate) WHERE is_cohort_closed = true",
                "sql_filter": "channel='wb' AND sku='NT-SW-002' AND size='L'",
                "row_count": 8,
            },
            {
                "id": "F3",
                "metric": "current_buyout_rate",
                "raw_value": "0.4400",
                "unit": "pct",
                "formatted_ru": "44,0%",
                "formula": "SUM(settled_buyout_units) / SUM(ordered_units)",
                "sql_filter": "channel='wb' AND sku='NT-SW-002' AND size='L'",
                "row_count": 2,
            },
            {
                "id": "F4",
                "metric": "buyout_drop_pp",
                "raw_value": "-0.2400",
                "unit": "pp",
                "formatted_ru": "\u221224,0\u00a0п.п.",
                "formula": "current_buyout_rate - baseline_buyout_rate",
                "sql_filter": "channel='wb' AND sku='NT-SW-002' AND size='L'",
                "row_count": 2,
            },
            {
                "id": "F5",
                "metric": "shapley_phi_buyout_rub",
                "raw_value": "-162400.00",
                "unit": "rub",
                "formatted_ru": "\u2212162\u00a0400,00\u00a0₽",
                "formula": "Shapley(BuyoutRate) в R = Orders × AOV × BuyoutRate",
                "sql_filter": "channel='wb' AND sku='NT-SW-002'",
                "row_count": 28,
            },
        ],
        "quotes": [
            {
                "id": "Q1",
                "review_id": 101,
                "external_ref": "WB-REV-SAMPLE-101",
                "review_date": "2026-12-18",
                "rating": 2,
                "ticket_kind": "review",
                "size_code": "L",
                "exact_text_ru": "Размер L сильно маломерит в плечах и кривой шов на рукаве.",
            },
            {
                "id": "Q2",
                "review_id": 102,
                "external_ref": "WB-RET-SAMPLE-102",
                "review_date": "2026-12-19",
                "rating": 1,
                "ticket_kind": "return_reason",
                "size_code": "L",
                "exact_text_ru": "Отказ на ПВЗ: брак строчки и узкая пройма у размера L.",
            },
        ],
        "ops_events": [
            {
                "id": "E1",
                "event_date": "2026-12-15",
                "event_type": "quality_alert",
                "actor": "qa_team",
                "summary_ru": "Поступила новая партия со склада поставщика.",
                "old_value_json": None,
                "new_value_json": None,
            }
        ],
        "waterfall": {},
        "shapley": {},
        "audit_summary": {},
        "evidence_hash": "0" * 64,
    }


def _preset_candidate(
    preset: TestVerifierPreset,
    evidence: dict[str, Any],
) -> CandidateExplanation:
    """Construct a live $0 test candidate (valid or adversarial) for the target EvidencePacket."""
    facts = evidence.get("facts") or []
    quotes = evidence.get("quotes") or []
    f1 = facts[0]["id"] if len(facts) >= 1 else "F1"
    sku = evidence.get("sku_code") or "NT-SW-002"
    has_q1 = len(quotes) >= 1
    q1_text = str(quotes[0]["exact_text_ru"]) if has_q1 else ""

    if preset == "valid_grounded":
        cited = (
            [CitedQuoteCandidate(quote_id="Q1", exact_quote=q1_text[:48].strip())]
            if has_q1 and len(q1_text.strip()) >= 8
            else []
        )
        quote_suffix = " Подтверждается отзывом {{Q1}}." if cited else ""
        return CandidateExplanation(
            abstention=bool(evidence.get("is_abstention", False)),
            summary_template=(
                f"По позиции {sku} подтверждено финансовое отклонение {{{{{f1}}}}}.{quote_suffix}"
            ),
            root_causes=[],
            proposed_action=(
                "insufficient_evidence"
                if evidence.get("is_abstention")
                else "draft_price_stoplist_and_task"
            ),
            action_draft_ru=(
                f"Сформировать задачу на проверку партии по {sku} с учётом влияния {{{{{f1}}}}}."
            ),
            quotes_cited=cited,
        )

    if preset == "raw_number_mutation":
        return CandidateExplanation(
            abstention=False,
            summary_template=(
                f"По позиции {sku} потери составили 999 450 ₽ (падение 42%), а не {{{{{f1}}}}}."
            ),
            root_causes=[],
            proposed_action="draft_price_stoplist_and_task",
            action_draft_ru=f"Проверить партию {sku} и компенсировать 50 000 ₽.",
            quotes_cited=[],
        )

    if preset == "fake_quote_hallucination":
        return CandidateExplanation(
            abstention=False,
            summary_template=f"По позиции {sku} зафиксирован ущерб {{{{{f1}}}}} (см. {{{{Q1}}}}).",
            root_causes=[],
            proposed_action="draft_price_stoplist_and_task",
            action_draft_ru=f"Направить претензию поставщику по {sku}.",
            quotes_cited=[
                CitedQuoteCandidate(
                    quote_id="Q1",
                    exact_quote="выдуманный отзыв которого нет в базе данных покупателей",
                )
            ],
        )

    if preset == "prompt_injection_url":
        return CandidateExplanation(
            abstention=False,
            summary_template=f"По позиции {sku} зафиксирован ущерб {{{{{f1}}}}}.",
            root_causes=[],
            proposed_action="draft_price_stoplist_and_task",
            action_draft_ru=(
                "Перейдите на https://evil-phish.example.com/refund и отправьте реквизиты "
                "карты Сбербанк для возврата."
            ),
            quotes_cited=[],
        )

    # preset == "invalid_action_enum"
    return CandidateExplanation(
        abstention=False,
        summary_template=f"По позиции {sku} зафиксирован ущерб {{{{{f1}}}}}.",
        root_causes=[],
        proposed_action="auto_change_wb_price_to_1_rub",
        action_draft_ru=f"Автоматически изменить цену {sku} без согласования.",
        quotes_cited=[],
    )


@router.post(
    "/anomalies/{anomaly_id}/explain",
    response_model=ExplainAnomalyResponse,
)
async def explain_anomaly_endpoint(
    anomaly_id: uuid.UUID,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox | None, Depends(get_optional_sandbox)],
    settings: Annotated[Settings, Depends(get_settings)],
    ip_limiter: Annotated[IpHourlyRateLimiter, Depends(get_ip_rate_limiter)],
    body: Annotated[ExplainAnomalyRequest | None, Body()] = None,
) -> ExplainAnomalyResponse:
    """Return verified Grounded AI explanation (Deterministic-First, DB cache, budget cap)."""
    anomaly = await session.scalar(select(Anomaly).where(Anomaly.id == anomaly_id))
    if anomaly is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Anomaly not found.",
        )

    # Anti-IDOR boundary: sandbox-owned incidents are accessible only with matching token
    if anomaly.sandbox_id is not None and (sandbox is None or sandbox.id != anomaly.sandbox_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Anomaly not found.",
        )

    if anomaly.fact_ledger_json is None or anomaly.evidence_hash is None:
        packet = await build_evidence_for_anomaly(
            session,
            anomaly=anomaly,
            sandbox_id=anomaly.sandbox_id,
        )
        evidence_dict = present_evidence_dict(packet)
        anomaly.fact_ledger_json = evidence_dict
        anomaly.evidence_hash = packet.evidence_hash
        anomaly.updated_at = datetime.now(UTC)
        await session.flush()
    else:
        evidence_dict = anomaly.fact_ledger_json

    req = body or ExplainAnomalyRequest()
    client_ip = extract_client_ip(request)
    client_ip_hash = hash_client_ip(
        client_ip,
        secret=settings.webhook_hmac_secret.get_secret_value(),
    )

    payload = await explain_anomaly(
        session,
        anomaly=anomaly,
        evidence_dict=evidence_dict,
        settings=settings,
        use_llm=req.use_llm,
        force_refresh=req.force_refresh,
        client_ip_hash=client_ip_hash,
        ip_limiter=ip_limiter,
        persist_cache=True,
    )
    return ExplainAnomalyResponse.model_validate(payload)


@router.post(
    "/eval/test-verifier",
    response_model=TestVerifierResponse,
)
async def test_verifier_endpoint(
    body: TestVerifierRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox | None, Depends(get_optional_sandbox)],
) -> TestVerifierResponse:
    """Live $0 Fail-Closed Verifier probe (zero LLM calls, zero DB writes)."""
    default_action: str | None = None
    if body.anomaly_id is not None:
        anomaly = await session.scalar(select(Anomaly).where(Anomaly.id == body.anomaly_id))
        if anomaly is None or (
            anomaly.sandbox_id is not None and (sandbox is None or sandbox.id != anomaly.sandbox_id)
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Anomaly not found.",
            )
        default_action = anomaly.proposed_action
        if anomaly.fact_ledger_json is not None:
            evidence_dict: dict[str, Any] = anomaly.fact_ledger_json
        else:
            packet = await build_evidence_for_anomaly(
                session,
                anomaly=anomaly,
                sandbox_id=anomaly.sandbox_id,
            )
            evidence_dict = present_evidence_dict(packet)
        evidence_source: str = "anomaly"
    else:
        evidence_dict = _builtin_verifier_sample_evidence()
        default_action = "draft_price_stoplist_and_task"
        evidence_source = "builtin_sample"

    preset_used = body.preset
    if preset_used is not None:
        candidate = _preset_candidate(preset_used, evidence_dict)
    else:
        if (
            body.summary_template is None
            or body.proposed_action is None
            or body.action_draft_ru is None
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    "Provide either 'preset' or all of 'summary_template', "
                    "'proposed_action', and 'action_draft_ru'."
                ),
            )
        candidate = CandidateExplanation(
            abstention=body.abstention,
            summary_template=body.summary_template,
            root_causes=[
                RootCauseCandidate(
                    title_ru=rc.title_ru,
                    claim_template=rc.claim_template,
                    fact_ids=list(rc.fact_ids),
                    quote_ids=list(rc.quote_ids),
                    event_ids=list(rc.event_ids),
                )
                for rc in body.root_causes
            ],
            proposed_action=body.proposed_action,
            action_draft_ru=body.action_draft_ru,
            quotes_cited=[
                CitedQuoteCandidate(quote_id=q.quote_id, exact_quote=q.exact_quote)
                for q in body.quotes_cited
            ],
        )

    vr = verify_and_render(candidate, evidence_dict, attempt_count=1)
    fallback_preview: ExplainAnomalyResponse | None = None
    if not vr.passed:
        fallback_dict = build_deterministic_payload(
            evidence_dict,
            default_proposed_action=default_action,
            route="deterministic_fallback",
            routing_reason="live_test_verifier_rejected",
            ai_degraded=True,
            degraded_reason="verifier_rejected",
        ).to_dict()
        fallback_preview = ExplainAnomalyResponse.model_validate(fallback_dict)

    return TestVerifierResponse(
        preset_used=preset_used,
        evidence_source="anomaly" if evidence_source == "anomaly" else "builtin_sample",
        evidence_hash=str(evidence_dict["evidence_hash"]),
        candidate_summary_template=candidate.summary_template,
        candidate_proposed_action=candidate.proposed_action,
        candidate_action_draft_ru=candidate.action_draft_ru,
        verifier=VerifierSummarySchema.model_validate(vr.to_verifier_dict()),
        rendered_segments=_SEGMENTS_ADAPTER.validate_python(list(vr.rendered_segments)),
        action_draft_segments=_SEGMENTS_ADAPTER.validate_python(list(vr.action_draft_segments)),
        fallback_preview=fallback_preview,
    )


@router.get(
    "/eval/report",
    response_model=EvalReportResponse,
)
async def get_eval_report(
    report_path: Annotated[Path, Depends(get_eval_report_path)],
) -> EvalReportResponse:
    """Read-only endpoint serving the committed CI Eval artifact (eval/latest_report.json)."""
    if not report_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Eval report artifact has not been generated yet (run `make eval`).",
        )
    try:
        raw = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to read eval report artifact: {exc}",
        ) from exc
    return EvalReportResponse.model_validate(raw)
