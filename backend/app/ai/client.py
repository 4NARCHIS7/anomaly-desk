"""Zero-tool OpenAI-compatible async HTTP client using httpx (DeepSeek V3 / OpenRouter / Ollama)."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import httpx

from backend.app.ai.budget import ZERO_USD, q_usd
from backend.app.config import Settings

# Conservative per-1M token USD pricing (pure Decimal, zero FLOAT)
_PRICING_PER_1M_USD: dict[str, tuple[Decimal, Decimal]] = {
    "deepseek-chat": (Decimal("0.28"), Decimal("0.42")),
    "deepseek-reasoner": (Decimal("0.55"), Decimal("2.19")),
    "qwen/qwen-2.5-72b-instruct": (Decimal("0.35"), Decimal("0.40")),
    "anthropic/claude-3.5-haiku": (Decimal("0.80"), Decimal("4.00")),
}
_DEFAULT_PROVIDER_PRICING_PER_1M: dict[str, tuple[Decimal, Decimal]] = {
    "deepseek": (Decimal("0.28"), Decimal("0.42")),
    "openrouter": (Decimal("0.80"), Decimal("2.50")),
    "ollama": (Decimal("0.00"), Decimal("0.00")),
    "disabled": (Decimal("0.00"), Decimal("0.00")),
}

_ONE_MILLION = Decimal("1000000")
_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)


class LlmClientError(Exception):
    """Typed provider/configuration failure triggering fail-closed deterministic fallback."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


@dataclass(frozen=True, slots=True)
class LlmCompletionResult:
    """Raw JSON text and exact Decimal cost telemetry from an OpenAI-compatible provider."""

    raw_text: str
    parsed_json: dict[str, Any]
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: Decimal
    latency_ms: int
    provider: str
    model: str


def estimate_cost_usd(
    *,
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
) -> Decimal:
    """Compute exact Decimal USD cost quantized to 6 decimal places (NUMERIC(10,6))."""
    if provider in {"ollama", "disabled"}:
        return ZERO_USD
    in_rate, out_rate = _PRICING_PER_1M_USD.get(
        model.strip().lower(),
        _DEFAULT_PROVIDER_PRICING_PER_1M.get(provider, (Decimal("0.80"), Decimal("2.50"))),
    )
    in_cost = (Decimal(max(0, input_tokens)) * in_rate) / _ONE_MILLION
    out_cost = (Decimal(max(0, output_tokens)) * out_rate) / _ONE_MILLION
    return q_usd(in_cost + out_cost)


def estimate_max_request_cost_usd(
    *,
    provider: str,
    model: str,
    max_input_tokens: int = 4000,
    max_output_tokens: int = 900,
) -> Decimal:
    """Upper-bound USD reservation before invoking a live LLM endpoint."""
    return estimate_cost_usd(
        provider=provider,
        model=model,
        input_tokens=max_input_tokens,
        output_tokens=max_output_tokens,
    )


def parse_strict_json_object(raw_text: str) -> dict[str, Any]:
    """Parse a single JSON object (stripping accidental markdown fences) or raise ValueError."""
    text = raw_text.strip()
    match = _FENCE_RE.match(text)
    if match:
        text = match.group(1).strip()
    loaded = json.loads(text)
    if not isinstance(loaded, dict):
        raise ValueError("LLM response must be a JSON object.")
    return loaded


def check_provider_readiness(settings: Settings) -> str | None:
    """Return a degraded_reason string if live LLM cannot run, or None when ready."""
    if settings.llm_provider == "disabled":
        return "llm_disabled"
    if settings.llm_provider == "ollama" and settings.app_env == "production":
        return "ollama_forbidden_in_production"
    if (
        settings.llm_provider in {"deepseek", "openrouter"}
        and not settings.llm_api_key.get_secret_value().strip()
    ):
        return "missing_api_key"
    return None


class OpenAICompatibleClient:
    """Minimal zero-tool OpenAI-compatible chat completions client over httpx."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self._transport = transport

    def _endpoint_url(self) -> str:
        base = self.settings.llm_base_url.strip().rstrip("/")
        if self.settings.llm_provider == "ollama" and not base:
            base = "http://127.0.0.1:11434/v1"
        return f"{base}/chat/completions"

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        api_key = self.settings.llm_api_key.get_secret_value().strip()
        if api_key and self.settings.llm_provider != "ollama":
            headers["Authorization"] = f"Bearer {api_key}"
        if self.settings.llm_provider == "openrouter":
            headers["X-Title"] = "AnomalyDesk"
        return headers

    async def complete_json(
        self,
        messages: Sequence[dict[str, str]],
        *,
        max_tokens: int = 900,
    ) -> LlmCompletionResult:
        """Invoke /chat/completions strictly without tools and parse JSON response."""
        not_ready = check_provider_readiness(self.settings)
        if not_ready is not None:
            raise LlmClientError(not_ready, f"LLM provider unavailable: {not_ready}")

        # Zero tools / functions / tool_choice by construction (ADR-0002)
        payload: dict[str, Any] = {
            "model": self.settings.llm_model,
            "messages": list(messages),
            "temperature": 0,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
        }

        started = time.monotonic()
        timeout = httpx.Timeout(float(self.settings.llm_timeout_seconds))
        try:
            async with httpx.AsyncClient(
                timeout=timeout,
                transport=self._transport,
            ) as client:
                response = await client.post(
                    self._endpoint_url(),
                    headers=self._headers(),
                    json=payload,
                )
        except httpx.TimeoutException as exc:
            raise LlmClientError("provider_timeout", "LLM request timed out.") from exc
        except httpx.HTTPError as exc:
            raise LlmClientError("provider_network_error", f"LLM transport error: {exc}") from exc

        latency_ms = int((time.monotonic() - started) * 1000)

        if response.status_code >= 400:
            raise LlmClientError(
                f"provider_http_{response.status_code}",
                f"LLM provider returned HTTP {response.status_code}.",
            )

        try:
            body = response.json()
            choices = body.get("choices") or []
            if not choices or not isinstance(choices, list):
                raise ValueError("Missing choices in LLM response.")
            content = str(choices[0]["message"]["content"])
            usage = body.get("usage") or {}
            input_tokens = int(usage.get("prompt_tokens") or 0)
            output_tokens = int(usage.get("completion_tokens") or 0)
        except (ValueError, KeyError, TypeError) as exc:
            raise LlmClientError("provider_invalid_envelope", f"Malformed response: {exc}") from exc

        try:
            parsed_json = parse_strict_json_object(content)
        except ValueError as exc:
            raise LlmClientError("provider_invalid_json", f"Invalid JSON output: {exc}") from exc

        cost = estimate_cost_usd(
            provider=self.settings.llm_provider,
            model=self.settings.llm_model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        return LlmCompletionResult(
            raw_text=content,
            parsed_json=parsed_json,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            estimated_cost_usd=cost,
            latency_ms=latency_ms,
            provider=self.settings.llm_provider,
            model=self.settings.llm_model,
        )
