"""Grounded AI package: Deterministic-First routing, OpenAI-compatible client, 4-gate Verifier."""

from backend.app.ai.budget import IpHourlyRateLimiter, hash_client_ip
from backend.app.ai.client import OpenAICompatibleClient
from backend.app.ai.prompts import build_llm_messages, generate_nonce, wrap_untrusted
from backend.app.ai.router import decide_ai_route
from backend.app.ai.service import explain_anomaly, is_valid_ai_cache, warm_base_ai_cache
from backend.app.ai.templates import build_deterministic_candidate
from backend.app.ai.types import PROMPT_VERSION, CandidateExplanation, VerifierResult
from backend.app.ai.verifier import normalize_for_quote, verify_and_render

__all__ = [
    "PROMPT_VERSION",
    "CandidateExplanation",
    "IpHourlyRateLimiter",
    "OpenAICompatibleClient",
    "VerifierResult",
    "build_deterministic_candidate",
    "build_llm_messages",
    "decide_ai_route",
    "explain_anomaly",
    "generate_nonce",
    "hash_client_ip",
    "is_valid_ai_cache",
    "normalize_for_quote",
    "verify_and_render",
    "warm_base_ai_cache",
    "wrap_untrusted",
]
