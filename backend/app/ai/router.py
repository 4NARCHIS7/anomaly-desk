"""Deterministic-First Routing: skip LLM ($0, 0 ms) whenever SQL + ops_events suffice."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

# Invariants completely explained by SQL ledger + ops_events without unstructured review clustering
_FULLY_DETERMINISTIC_INVARIANTS: frozenset[str] = frozenset({"INV-2", "INV-3", "INV-5"})


@dataclass(frozen=True, slots=True)
class RoutingDecision:
    """Outcome of Deterministic-First Routing before cache lookup or LLM invocation."""

    use_llm: bool
    reason: str


def decide_ai_route(
    evidence: Mapping[str, Any],
    *,
    allow_llm: bool = True,
) -> RoutingDecision:
    """Decide whether an incident genuinely requires LLM review clustering or skips at $0."""
    if bool(evidence.get("is_abstention", False)):
        return RoutingDecision(use_llm=False, reason="abstention_deterministic")

    if not allow_llm:
        return RoutingDecision(use_llm=False, reason="caller_disabled_llm")

    quotes = evidence.get("quotes") or ()
    if len(quotes) == 0:
        return RoutingDecision(use_llm=False, reason="no_unstructured_reviews")

    invariant_code = evidence.get("invariant_code")
    ops_events = evidence.get("ops_events") or ()
    if invariant_code in _FULLY_DETERMINISTIC_INVARIANTS and (
        len(ops_events) > 0 or invariant_code == "INV-5"
    ):
        return RoutingDecision(use_llm=False, reason="explained_by_sql_and_ops_events")

    return RoutingDecision(use_llm=True, reason="requires_review_clustering")
