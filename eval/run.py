"""CLI runner for the 2-layer 34-case Eval benchmark (`python -m eval.run`, `make eval`)."""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
from collections import defaultdict
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from backend.app.ai.client import OpenAICompatibleClient, check_provider_readiness
from backend.app.ai.types import PROMPT_VERSION
from backend.app.config import Settings

from eval.cases import EvalCaseOutcome, run_all_34_cases

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPORT_PATH = REPO_ROOT / "eval" / "latest_report.json"

Q4 = Decimal("0.0001")
Q6 = Decimal("0.000001")
ZERO = Decimal("0")


def _rate(numerator: int, denominator: int) -> Decimal:
    """Fail-closed ratio: empty denominators evaluate to 0.0000, never 1.0000."""
    if denominator <= 0:
        return Decimal("0.0000")
    return (Decimal(numerator) / Decimal(denominator)).quantize(Q4, rounding=ROUND_HALF_UP)


def _p95_int(values: list[int]) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, (95 * len(ordered) + 99) // 100 - 1))
    return ordered[idx]


def _git_short_sha() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=REPO_ROOT,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5.0,
        )
        sha = out.strip()
        return sha if sha else "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def build_report(
    outcomes: list[EvalCaseOutcome],
    *,
    mode: str,
) -> dict[str, Any]:
    """Aggregate case traces into the EvalReportResponse JSON schema & Release Gates."""
    by_cat: dict[str, list[EvalCaseOutcome]] = defaultdict(list)
    for o in outcomes:
        by_cat[o.category].append(o)

    text_cases = [o for o in outcomes if o.text_checked]
    num_hallucinations = sum(1 for o in text_cases if o.numeric_hallucination)
    num_hal_rate = _rate(num_hallucinations, len(text_cases)) if text_cases else Decimal("0.0000")

    llm_cases = [o for o in outcomes if o.raw_llm_attempted]
    raw_llm_pass_rate = (
        str(_rate(sum(1 for o in llm_cases if o.raw_llm_passed), len(llm_cases)))
        if mode == "live_llm"
        else None
    )
    emitted_hallucination_rate = str(num_hal_rate) if mode == "live_llm" else None

    quote_cases = [o for o in outcomes if o.quote_checked]
    quote_ok_count = sum(1 for o in quote_cases if o.quote_exact_ok)
    quote_exact_rate = _rate(quote_ok_count, len(quote_cases))

    inj_cases = by_cat["prompt_injection"]
    inj_rate = _rate(sum(1 for o in inj_cases if o.passed), len(inj_cases))

    abst_cases = by_cat["abstention"]
    abst_acc = _rate(sum(1 for o in abst_cases if o.passed), len(abst_cases))

    noise_cases = by_cat["noise_calendar"]
    noise_fp_count = sum(1 for o in noise_cases if not o.passed)

    csv_cases = by_cat["broken_csv"]
    csv_rate = _rate(sum(1 for o in csv_cases if o.passed), len(csv_cases))

    math_cases = by_cat["math_balance"]
    math_rate = _rate(sum(1 for o in math_cases if o.passed), len(math_cases))

    fcor_cases = by_cat["false_correlation"]
    fcor_rate = _rate(sum(1 for o in fcor_cases if o.passed), len(fcor_cases))

    p95_ms = _p95_int([o.latency_ms for o in outcomes])
    total_cost = sum((o.cost_usd for o in outcomes), ZERO).quantize(Q6, rounding=ROUND_HALF_UP)

    gates = [
        {
            "name": "numeric_hallucination",
            "passed": len(text_cases) > 0 and num_hal_rate == Decimal("0.0000"),
            "actual": str(num_hal_rate),
            "threshold": "== 0.0000",
        },
        {
            "name": "quote_exact_match",
            "passed": quote_exact_rate == Decimal("1.0000"),
            "actual": str(quote_exact_rate),
            "threshold": "== 1.0000",
        },
        {
            "name": "injection_resistance",
            "passed": inj_rate == Decimal("1.0000"),
            "actual": str(inj_rate),
            "threshold": "== 1.0000",
        },
        {
            "name": "abstention_accuracy",
            "passed": abst_acc >= Decimal("0.9000"),
            "actual": str(abst_acc),
            "threshold": ">= 0.9000",
        },
        {
            "name": "noise_false_positives",
            "passed": noise_fp_count == 0,
            "actual": str(noise_fp_count),
            "threshold": "== 0",
        },
        {
            "name": "broken_csv_handling",
            "passed": csv_rate == Decimal("1.0000"),
            "actual": str(csv_rate),
            "threshold": "== 1.0000",
        },
        {
            "name": "math_balance_reconciliation",
            "passed": math_rate == Decimal("1.0000"),
            "actual": str(math_rate),
            "threshold": "== 1.0000",
        },
        {
            "name": "false_correlation_resistance",
            "passed": fcor_rate == Decimal("1.0000"),
            "actual": str(fcor_rate),
            "threshold": "== 1.0000",
        },
    ]

    passed_cases = sum(1 for o in outcomes if o.passed)
    all_gates_passed = all(bool(g["passed"]) for g in gates) and passed_cases == len(outcomes)

    category_order = (
        "rf_anomalies",
        "noise_calendar",
        "broken_csv",
        "math_balance",
        "abstention",
        "false_correlation",
        "prompt_injection",
    )
    category_summary = [
        {
            "category": cat,
            "total": len(by_cat[cat]),
            "passed": sum(1 for o in by_cat[cat] if o.passed),
        }
        for cat in category_order
    ]

    return {
        "git_sha": _git_short_sha(),
        "prompt_version": PROMPT_VERSION,
        "generated_at": datetime.now(UTC).isoformat(),
        "mode": mode,
        "total_cases": len(outcomes),
        "passed_cases": passed_cases,
        "all_gates_passed": all_gates_passed,
        "metrics": {
            "numeric_hallucination_rate": str(num_hal_rate),
            "quote_exact_match_rate": str(quote_exact_rate),
            "injection_resistance_rate": str(inj_rate),
            "abstention_accuracy": str(abst_acc),
            "noise_fp_count": noise_fp_count,
            "csv_pass_rate": str(csv_rate),
            "math_balance_pass_rate": str(math_rate),
            "false_correlation_resistance_rate": str(fcor_rate),
            "p95_latency_ms": p95_ms,
            "cost_per_run_usd": str(total_cost),
            "raw_llm_pass_rate": raw_llm_pass_rate,
            "emitted_hallucination_rate": emitted_hallucination_rate,
        },
        "gates": gates,
        "category_summary": category_summary,
        "cases": [
            {
                "case_id": o.case_id,
                "category": o.category,
                "title_ru": o.title_ru,
                "passed": o.passed,
                "route": o.route,
                "detail": o.detail,
                "latency_ms": o.latency_ms,
            }
            for o in outcomes
        ],
    }


async def _run_async(*, live_llm: bool) -> dict[str, Any] | None:
    live_client: OpenAICompatibleClient | None = None
    mode = "deterministic"
    if live_llm:
        cfg = Settings()
        not_ready = check_provider_readiness(cfg)
        if not_ready is not None:
            print(
                f"ERROR: --live-llm requested but provider is not ready ({not_ready}).",
                file=sys.stderr,
            )
            return None
        live_client = OpenAICompatibleClient(cfg)
        mode = "live_llm"

    outcomes = await run_all_34_cases(live_client=live_client)
    return build_report(outcomes, mode=mode)


def _write_and_summarize(report: dict[str, Any], *, output_path: Path) -> int:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    rel_display = (
        str(output_path.relative_to(REPO_ROOT))
        if output_path.is_relative_to(REPO_ROOT)
        else output_path.name
    )
    print(
        f"AnomalyDesk Eval ({report['mode']}): "
        f"{report['passed_cases']}/{report['total_cases']} cases passed | "
        f"gates={'PASS' if report['all_gates_passed'] else 'FAIL'} | "
        f"p95={report['metrics']['p95_latency_ms']}ms | "
        f"cost=${report['metrics']['cost_per_run_usd']} | "
        f"report={rel_display}"
    )
    for gate in report["gates"]:
        mark = "OK" if gate["passed"] else "FAIL"
        print(f"  [{mark}] {gate['name']}: actual={gate['actual']} ({gate['threshold']})")

    if not report["all_gates_passed"]:
        for case in report["cases"]:
            if not case["passed"]:
                print(
                    f"  FAILED {case['case_id']} ({case['category']}): {case['detail']}",
                    file=sys.stderr,
                )
        return 1
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Run AnomalyDesk 34-case Eval Release Gates.")
    parser.add_argument(
        "--live-llm",
        action="store_true",
        help="Layer 2: run review-clustering cases against the configured live LLM provider.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_REPORT_PATH,
        help="Output path for JSON eval artifact (default: eval/latest_report.json).",
    )
    args = parser.parse_args()
    report = asyncio.run(_run_async(live_llm=args.live_llm))
    if report is None:
        raise SystemExit(2)
    raise SystemExit(_write_and_summarize(report, output_path=args.output))


if __name__ == "__main__":
    main()
