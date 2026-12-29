"""Grounded AI orchestration: cache, Deterministic-First routing, budget, Verifier, fallback."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.ai.budget import (
    ZERO_USD,
    IpHourlyRateLimiter,
    get_daily_spent_usd,
    q_usd,
    reconcile_daily_budget,
    refund_daily_budget,
    reserve_daily_budget,
)
from backend.app.ai.client import (
    LlmClientError,
    OpenAICompatibleClient,
    check_provider_readiness,
    estimate_max_request_cost_usd,
)
from backend.app.ai.prompts import build_llm_messages, generate_nonce
from backend.app.ai.router import decide_ai_route
from backend.app.ai.templates import build_deterministic_candidate
from backend.app.ai.types import (
    PROMPT_VERSION,
    CandidateExplanation,
    ExplainRoute,
    ExplanationPayload,
    GateViolation,
    LlmUsageInfo,
    VerifierResult,
)
from backend.app.ai.verifier import verify_and_render
from backend.app.analytics.scanner import build_evidence_for_anomaly
from backend.app.config import Settings
from backend.app.models import Anomaly

MAX_VERIFIER_ATTEMPTS = 2


def is_valid_ai_cache(
    cache_payload: Mapping[str, Any] | None,
    *,
    evidence_hash: str,
    prompt_version: str = PROMPT_VERSION,
) -> bool:
    """Return True iff stored ai_cache_payload matches (evidence_hash, prompt_version) & passed."""
    if not isinstance(cache_payload, Mapping):
        return False
    if cache_payload.get("evidence_hash") != evidence_hash:
        return False
    if cache_payload.get("prompt_version") != prompt_version:
        return False
    verifier = cache_payload.get("verifier")
    if not isinstance(verifier, Mapping) or verifier.get("passed") is not True:
        return False
    return isinstance(cache_payload.get("rendered_segments"), list)


def _assemble_payload(
    *,
    candidate: CandidateExplanation,
    verifier_result: VerifierResult,
    evidence_hash: str,
    route: ExplainRoute,
    routing_reason: str,
    ai_degraded: bool,
    degraded_reason: str | None,
    provider: str | None,
    model: str | None,
    usage: LlmUsageInfo,
) -> ExplanationPayload:
    root_causes_out: list[dict[str, Any]] = []
    for idx, rc in enumerate(candidate.root_causes):
        segs = (
            list(verifier_result.root_cause_segments[idx])
            if idx < len(verifier_result.root_cause_segments)
            else []
        )
        root_causes_out.append(
            {
                "title_ru": rc.title_ru,
                "claim_template": rc.claim_template,
                "fact_ids": list(rc.fact_ids),
                "quote_ids": list(rc.quote_ids),
                "event_ids": list(rc.event_ids),
                "rendered_segments": segs,
            }
        )

    return ExplanationPayload(
        route=route,
        routing_reason=routing_reason,
        ai_degraded=ai_degraded,
        degraded_reason=degraded_reason,
        prompt_version=PROMPT_VERSION,
        evidence_hash=evidence_hash,
        provider=provider,
        model=model,
        abstention=candidate.abstention,
        summary_template=candidate.summary_template,
        root_causes=tuple(root_causes_out),
        proposed_action=candidate.proposed_action,
        action_draft_ru=candidate.action_draft_ru,
        quotes_cited=tuple(
            {"quote_id": q.quote_id, "exact_quote": q.exact_quote} for q in candidate.quotes_cited
        ),
        rendered_segments=verifier_result.rendered_segments,
        action_draft_segments=verifier_result.action_draft_segments,
        verifier=verifier_result.to_verifier_dict(),
        llm_usage=usage.to_dict(),
        generated_at=datetime.now(UTC).isoformat(),
    )


def build_deterministic_payload(
    evidence_dict: Mapping[str, Any],
    *,
    default_proposed_action: str | None,
    route: ExplainRoute,
    routing_reason: str,
    ai_degraded: bool,
    degraded_reason: str | None,
    daily_spent_usd: Decimal = ZERO_USD,
    attempt_count: int = 1,
    total_input_tokens: int = 0,
    total_output_tokens: int = 0,
    total_cost_usd: Decimal = ZERO_USD,
    total_latency_ms: int = 0,
) -> ExplanationPayload:
    """Render and self-verify a 100%-grounded deterministic explanation."""
    candidate = build_deterministic_candidate(
        evidence_dict,
        default_proposed_action=default_proposed_action,
    )
    vr = verify_and_render(candidate, evidence_dict, attempt_count=attempt_count)
    if not vr.passed:
        raise RuntimeError(
            "Deterministic template failed Fail-Closed Verifier: "
            + "; ".join(f"{v.gate}:{v.code}:{v.detail}" for v in vr.violations)
        )
    usage = LlmUsageInfo(
        input_tokens=total_input_tokens,
        output_tokens=total_output_tokens,
        estimated_cost_usd=str(q_usd(total_cost_usd)),
        latency_ms=total_latency_ms,
        daily_spent_usd=str(q_usd(daily_spent_usd)),
    )
    return _assemble_payload(
        candidate=candidate,
        verifier_result=vr,
        evidence_hash=str(evidence_dict["evidence_hash"]),
        route=route,
        routing_reason=routing_reason,
        ai_degraded=ai_degraded,
        degraded_reason=degraded_reason,
        provider=None,
        model=None,
        usage=usage,
    )


def _payload_from_cache(
    cache_payload: Mapping[str, Any],
    *,
    daily_spent_usd: Decimal,
    routing_reason: str = "cache_hit",
) -> dict[str, Any]:
    copied = deepcopy(dict(cache_payload))
    copied["route"] = "cache_hit"
    copied["routing_reason"] = routing_reason
    copied["llm_usage"] = {
        "input_tokens": 0,
        "output_tokens": 0,
        "estimated_cost_usd": str(ZERO_USD),
        "latency_ms": 0,
        "daily_spent_usd": str(q_usd(daily_spent_usd)),
    }
    return copied


async def explain_anomaly(
    session: AsyncSession,
    *,
    anomaly: Anomaly,
    evidence_dict: Mapping[str, Any],
    settings: Settings,
    use_llm: bool = True,
    force_refresh: bool = False,
    client_ip_hash: str | None = None,
    ip_limiter: IpHourlyRateLimiter | None = None,
    llm_client: OpenAICompatibleClient | None = None,
    persist_cache: bool = True,
    read_only_mode: bool = False,
) -> dict[str, Any]:
    """Generate or retrieve a verified Grounded AI explanation for an anomaly."""
    evidence_hash = str(evidence_dict["evidence_hash"])
    daily_spent = await get_daily_spent_usd(session)
    cache_valid = is_valid_ai_cache(
        anomaly.ai_cache_payload,
        evidence_hash=evidence_hash,
        prompt_version=PROMPT_VERSION,
    )

    # 1. Production protection: never let force_refresh=True bypass valid cache on base incidents
    effective_force_refresh = force_refresh
    if settings.app_env == "production" and anomaly.sandbox_id is None and cache_valid:
        effective_force_refresh = False

    # 2. DB cache hit by (evidence_hash, prompt_version) -> $0, 0 ms
    if cache_valid and not effective_force_refresh and anomaly.ai_cache_payload is not None:
        return _payload_from_cache(anomaly.ai_cache_payload, daily_spent_usd=daily_spent)

    # 3. Deterministic-First Routing (skip LLM at $0, 0 ms when SQL + ops_events suffice)
    decision = decide_ai_route(evidence_dict, allow_llm=use_llm)
    if not decision.use_llm:
        payload = build_deterministic_payload(
            evidence_dict,
            default_proposed_action=anomaly.proposed_action,
            route="deterministic_skip",
            routing_reason=decision.reason,
            ai_degraded=False,
            degraded_reason=None,
            daily_spent_usd=daily_spent,
        ).to_dict()
        if persist_cache and not read_only_mode:
            anomaly.ai_cache_payload = payload
            anomaly.updated_at = datetime.now(UTC)
            await session.commit()
        return payload

    # 4. Read-only mode (e.g. MCP SET TRANSACTION READ ONLY): never bypass DB budget ledger
    if read_only_mode:
        return build_deterministic_payload(
            evidence_dict,
            default_proposed_action=anomaly.proposed_action,
            route="deterministic_fallback",
            routing_reason=decision.reason,
            ai_degraded=True,
            degraded_reason="mcp_read_only_mode",
            daily_spent_usd=daily_spent,
        ).to_dict()

    # 5. Provider readiness check (disabled / ollama in prod / missing API key)
    not_ready = check_provider_readiness(settings)
    if not_ready is not None:
        payload = build_deterministic_payload(
            evidence_dict,
            default_proposed_action=anomaly.proposed_action,
            route="deterministic_fallback",
            routing_reason=decision.reason,
            ai_degraded=True,
            degraded_reason=not_ready,
            daily_spent_usd=daily_spent,
        ).to_dict()
        if persist_cache:
            anomaly.ai_cache_payload = payload
            anomaly.updated_at = datetime.now(UTC)
            await session.commit()
        return payload

    # 6. Per-IP hourly rate limit -> soft fallback to deterministic template
    if (
        ip_limiter is not None
        and client_ip_hash is not None
        and not ip_limiter.try_consume(client_ip_hash)
    ):
        return build_deterministic_payload(
            evidence_dict,
            default_proposed_action=anomaly.proposed_action,
            route="deterministic_fallback",
            routing_reason=decision.reason,
            ai_degraded=True,
            degraded_reason="ip_rate_limited",
            daily_spent_usd=daily_spent,
        ).to_dict()

    # 7. Live LLM invocation with atomic daily USD budget cap + max 1 verifier retry
    client = llm_client or OpenAICompatibleClient(settings)
    reserve_usd = estimate_max_request_cost_usd(
        provider=settings.llm_provider,
        model=settings.llm_model,
    )

    total_in = 0
    total_out = 0
    total_cost = ZERO_USD
    total_latency = 0
    last_violations: tuple[GateViolation, ...] = ()
    degraded_reason = "verifier_rejected"
    attempts_made = 0

    for attempt in range(1, MAX_VERIFIER_ATTEMPTS + 1):
        reservation = await reserve_daily_budget(
            session,
            reserve_usd=reserve_usd,
            daily_cap_usd=settings.llm_daily_budget_usd,
        )
        if reservation is None:
            degraded_reason = "budget_exceeded"
            daily_spent = await get_daily_spent_usd(session)
            break

        attempts_made = attempt
        nonce = generate_nonce()
        messages = build_llm_messages(
            evidence_dict,
            nonce=nonce,
            retry_violations=last_violations,
        )
        try:
            completion = await client.complete_json(messages)
        except LlmClientError as exc:
            daily_spent = await refund_daily_budget(
                session,
                usage_date=reservation.usage_date,
                reserved_usd=reservation.reserved_usd,
            )
            degraded_reason = exc.reason
            break

        daily_spent = await reconcile_daily_budget(
            session,
            usage_date=reservation.usage_date,
            reserved_usd=reservation.reserved_usd,
            actual_usd=completion.estimated_cost_usd,
            input_tokens=completion.input_tokens,
            output_tokens=completion.output_tokens,
        )
        total_in += completion.input_tokens
        total_out += completion.output_tokens
        total_cost = q_usd(total_cost + completion.estimated_cost_usd)
        total_latency += completion.latency_ms

        vr = verify_and_render(
            completion.parsed_json,
            evidence_dict,
            attempt_count=attempt,
        )
        if vr.passed:
            candidate = CandidateExplanation.model_validate(completion.parsed_json)
            usage = LlmUsageInfo(
                input_tokens=total_in,
                output_tokens=total_out,
                estimated_cost_usd=str(total_cost),
                latency_ms=total_latency,
                daily_spent_usd=str(daily_spent),
            )
            payload = _assemble_payload(
                candidate=candidate,
                verifier_result=vr,
                evidence_hash=evidence_hash,
                route="llm_verified",
                routing_reason=decision.reason,
                ai_degraded=False,
                degraded_reason=None,
                provider=completion.provider,
                model=completion.model,
                usage=usage,
            ).to_dict()
            if persist_cache:
                anomaly.ai_cache_payload = payload
                anomaly.updated_at = datetime.now(UTC)
                await session.commit()
            return payload

        last_violations = vr.violations
        degraded_reason = "verifier_rejected"

    # Fail-closed fallback to verified Deterministic Template Renderer
    # Do not overwrite ai_cache_payload on transient/budget/verifier errors so retries stay clean
    return build_deterministic_payload(
        evidence_dict,
        default_proposed_action=anomaly.proposed_action,
        route="deterministic_fallback",
        routing_reason=decision.reason,
        ai_degraded=True,
        degraded_reason=degraded_reason,
        daily_spent_usd=daily_spent,
        attempt_count=max(1, attempts_made),
        total_input_tokens=total_in,
        total_output_tokens=total_out,
        total_cost_usd=total_cost,
        total_latency_ms=total_latency,
    ).to_dict()


async def warm_base_ai_cache(
    session: AsyncSession,
    *,
    settings: Settings,
    use_llm: bool = False,
    force_refresh: bool = False,
    llm_client: OpenAICompatibleClient | None = None,
) -> dict[str, Any]:
    """Pre-warm verified ai_cache_payload for all base incidents (0-spinner demo startup)."""
    anomalies = (
        (
            await session.execute(
                select(Anomaly)
                .where(Anomaly.sandbox_id.is_(None))
                .order_by(Anomaly.incident_key.asc())
            )
        )
        .scalars()
        .all()
    )

    warmed: list[dict[str, str | bool]] = []
    for anomaly in anomalies:
        if anomaly.fact_ledger_json is None or anomaly.evidence_hash is None:
            packet = await build_evidence_for_anomaly(
                session,
                anomaly=anomaly,
                sandbox_id=None,
            )
            anomaly.fact_ledger_json = packet.to_dict()
            anomaly.evidence_hash = packet.evidence_hash
            await session.flush()

        assert anomaly.fact_ledger_json is not None
        payload = await explain_anomaly(
            session,
            anomaly=anomaly,
            evidence_dict=anomaly.fact_ledger_json,
            settings=settings,
            use_llm=use_llm,
            force_refresh=force_refresh,
            llm_client=llm_client,
            persist_cache=True,
        )
        warmed.append(
            {
                "incident_key": anomaly.incident_key,
                "route": str(payload["route"]),
                "ai_degraded": bool(payload["ai_degraded"]),
                "verifier_passed": bool(payload["verifier"]["passed"]),
            }
        )

    return {
        "prompt_version": PROMPT_VERSION,
        "warmed_count": len(warmed),
        "incidents": warmed,
    }
