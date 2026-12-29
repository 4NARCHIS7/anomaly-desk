"""Typed Grounded AI, Fail-Closed Verifier, and UI Lineage segment contracts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

PROMPT_VERSION = "stage3-v1"

ExplainRoute = Literal[
    "deterministic_skip",
    "cache_hit",
    "llm_verified",
    "deterministic_fallback",
]

VerifierGateName = Literal[
    "no_raw_numbers",
    "exact_quotes",
    "action_enum_and_draft",
    "lineage_render",
]


class CitedQuoteCandidate(BaseModel):
    """Exact quote span cited by LLM or template for Gate 2 verification."""

    model_config = ConfigDict(extra="forbid")

    quote_id: str = Field(min_length=2, max_length=16)
    exact_quote: str = Field(min_length=1, max_length=2000)


class RootCauseCandidate(BaseModel):
    """Structured root cause referencing only verified FactLedger/Quote/Event IDs."""

    model_config = ConfigDict(extra="forbid")

    title_ru: str = Field(min_length=1, max_length=200)
    claim_template: str = Field(min_length=1, max_length=2000)
    fact_ids: list[str] = Field(default_factory=list, max_length=20)
    quote_ids: list[str] = Field(default_factory=list, max_length=10)
    event_ids: list[str] = Field(default_factory=list, max_length=10)


class CandidateExplanation(BaseModel):
    """Strict schema expected from OpenAI-compatible LLM or deterministic templates."""

    model_config = ConfigDict(extra="forbid")

    abstention: bool = False
    summary_template: str = Field(min_length=1, max_length=2000)
    root_causes: list[RootCauseCandidate] = Field(default_factory=list, max_length=8)
    proposed_action: str = Field(min_length=1, max_length=64)
    action_draft_ru: str = Field(min_length=1, max_length=2000)
    quotes_cited: list[CitedQuoteCandidate] = Field(default_factory=list, max_length=10)


@dataclass(frozen=True, slots=True)
class GateViolation:
    """Single Fail-Closed Verifier violation explaining why a candidate was rejected."""

    gate: VerifierGateName
    code: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return {
            "gate": self.gate,
            "code": self.code,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class GateCheckSummary:
    """Per-gate pass/fail status returned in API responses and eval traces."""

    no_raw_numbers: bool
    exact_quotes: bool
    action_enum_and_draft: bool
    lineage_render: bool

    def to_dict(self) -> dict[str, bool]:
        return {
            "no_raw_numbers": self.no_raw_numbers,
            "exact_quotes": self.exact_quotes,
            "action_enum_and_draft": self.action_enum_and_draft,
            "lineage_render": self.lineage_render,
        }


@dataclass(frozen=True, slots=True)
class VerifierResult:
    """Complete outcome of the 4-gate Fail-Closed Verifier."""

    passed: bool
    attempt_count: int
    gates: GateCheckSummary
    violations: tuple[GateViolation, ...]
    rendered_segments: tuple[dict[str, Any], ...]
    root_cause_segments: tuple[tuple[dict[str, Any], ...], ...]
    action_draft_segments: tuple[dict[str, Any], ...]

    def to_verifier_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "attempt_count": self.attempt_count,
            "gates": self.gates.to_dict(),
            "violations": [v.to_dict() for v in self.violations],
        }


@dataclass(frozen=True, slots=True)
class LlmUsageInfo:
    """Token, exact-Decimal USD cost, and latency telemetry."""

    input_tokens: int
    output_tokens: int
    estimated_cost_usd: str
    latency_ms: int
    daily_spent_usd: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "estimated_cost_usd": self.estimated_cost_usd,
            "latency_ms": self.latency_ms,
            "daily_spent_usd": self.daily_spent_usd,
        }


@dataclass(frozen=True, slots=True)
class ExplanationPayload:
    """Verified grounded explanation persisted in anomalies.ai_cache_payload and returned by API."""

    route: ExplainRoute
    routing_reason: str
    ai_degraded: bool
    degraded_reason: str | None
    prompt_version: str
    evidence_hash: str
    provider: str | None
    model: str | None
    abstention: bool
    summary_template: str
    root_causes: tuple[dict[str, Any], ...]
    proposed_action: str
    action_draft_ru: str
    quotes_cited: tuple[dict[str, str], ...]
    rendered_segments: tuple[dict[str, Any], ...]
    action_draft_segments: tuple[dict[str, Any], ...]
    verifier: dict[str, Any]
    llm_usage: dict[str, Any]
    generated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "route": self.route,
            "routing_reason": self.routing_reason,
            "ai_degraded": self.ai_degraded,
            "degraded_reason": self.degraded_reason,
            "prompt_version": self.prompt_version,
            "evidence_hash": self.evidence_hash,
            "provider": self.provider,
            "model": self.model,
            "abstention": self.abstention,
            "summary_template": self.summary_template,
            "root_causes": list(self.root_causes),
            "proposed_action": self.proposed_action,
            "action_draft_ru": self.action_draft_ru,
            "quotes_cited": list(self.quotes_cited),
            "rendered_segments": list(self.rendered_segments),
            "action_draft_segments": list(self.action_draft_segments),
            "verifier": self.verifier,
            "llm_usage": self.llm_usage,
            "generated_at": self.generated_at,
        }
