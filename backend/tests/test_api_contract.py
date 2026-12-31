"""Unit tests for FastAPI v1 OpenAPI contract (0 float/number), sample CSVs, and request guards."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app.api.deps import get_db_session, get_required_sandbox
from backend.app.config import Settings
from backend.app.main import create_app
from backend.app.models import Sandbox


def _find_number_types(node: Any, path: str = "") -> list[str]:
    """Recursively scan an OpenAPI JSON schema for any floating-point `type: number`."""
    hits: list[str] = []
    if isinstance(node, dict):
        if node.get("type") == "number":
            hits.append(path)
        for key, val in node.items():
            hits.extend(_find_number_types(val, f"{path}.{key}" if path else str(key)))
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            hits.extend(_find_number_types(item, f"{path}[{idx}]"))
    return hits


def test_openapi_schema_covers_all_stage2_routes_and_has_zero_float_numbers() -> None:
    app = create_app(Settings(app_env="test"))
    spec = app.openapi()
    paths = set(spec["paths"].keys())

    expected_paths = {
        "/health",
        "/health/ready",
        "/api/v1/overview",
        "/api/v1/anomalies",
        "/api/v1/anomalies/export",
        "/api/v1/anomalies/{anomaly_id}",
        "/api/v1/anomalies/{anomaly_id}/export",
        "/api/v1/anomalies/{anomaly_id}/actions",
        "/api/v1/analytics/decompose",
        "/api/v1/analytics/audit",
        "/api/v1/sandboxes",
        "/api/v1/sandboxes/batches",
        "/api/v1/sandboxes/simulate",
        "/api/v1/sandboxes/csv",
        "/api/v1/sandboxes/batches/{batch_id}/confirm",
        "/api/v1/sandboxes/batches/{batch_id}/reject",
        "/api/v1/sandboxes/sample-csv/{preset}",
        "/api/v1/anomalies/{anomaly_id}/explain",
        "/api/v1/eval/test-verifier",
        "/api/v1/eval/report",
        "/api/v1/runtime/status",
        "/api/v1/webhooks/inspector",
        "/api/v1/webhooks/inspector/mode",
        "/api/v1/webhooks/test-ping",
        "/api/v1/webhooks/dlq/{job_id}/replay",
        "/api/v1/telegram/status",
        "/api/v1/telegram/link",
        "/api/v1/telegram/preview/{anomaly_id}",
        "/api/v1/integrations/telegram/webhook",
        "/api/v1/events/stream",
    }
    assert expected_paths.issubset(paths)

    # Zero float/number types in OpenAPI schemas (money/rates strictly serialized as strings)
    number_hits = _find_number_types(spec["components"]["schemas"])
    assert number_hits == [], f"Found disallowed OpenAPI type='number' fields: {number_hits}"

    # Verify /api/v1/sandboxes/csv documents raw text/csv binary body (no python-multipart)
    csv_post = spec["paths"]["/api/v1/sandboxes/csv"]["post"]
    content_types = set(csv_post["requestBody"]["content"].keys())
    assert "text/csv" in content_types
    assert "application/octet-stream" in content_types


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("preset", "expected_channel"),
    [
        ("normal_wb", "wb"),
        ("promo_11_11_soft", "wb"),
        ("broken_below_cogs_hard", "b2b_1c"),
        ("cp1251_semicolon", "wb"),
    ],
)
async def test_download_sample_csv_presets(preset: str, expected_channel: str) -> None:
    app = create_app(Settings(app_env="test"))
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        resp = await client.get(f"/api/v1/sandboxes/sample-csv/{preset}")
        assert resp.status_code == 200
        assert resp.headers["x-sample-channel"] == expected_channel
        assert "attachment; filename=" in resp.headers["content-disposition"]
        assert len(resp.content) > 50
        if preset == "cp1251_semicolon":
            decoded = resp.content.decode("cp1251")
            assert "NT-SW-002" in decoded


@pytest.mark.asyncio
async def test_csv_upload_streaming_cutoff_returns_413_without_reading_unbounded_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify hard 413 Payload Too Large cutoff via Content-Length and stream (outside DB)."""
    from contextlib import asynccontextmanager

    from backend.app.api.routers import sandboxes as sandboxes_router

    cfg = Settings(app_env="test", sandbox_max_csv_bytes=1024)
    app = create_app(cfg)

    fake_sandbox = Sandbox(
        id=uuid.uuid4(),
        token_hash="0" * 64,
        client_ip_hash="1" * 64,
        status="active",
        override_row_count=0,
        total_upload_bytes=0,
        expires_at=datetime.now(UTC) + timedelta(minutes=30),
    )

    session_open_events: list[str] = []

    @asynccontextmanager
    async def _fake_factory() -> Any:
        session_open_events.append("enter")
        try:
            yield None
        finally:
            session_open_events.append("exit")

    async def _fake_lookup(*_args: Any, **_kwargs: Any) -> Sandbox:
        return fake_sandbox

    monkeypatch.setattr(sandboxes_router, "get_active_sandbox_by_token", _fake_lookup)

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        app.state.session_factory = _fake_factory
        # 1. Oversized fixed payload (Content-Length fast-fail before opening DB session)
        resp_fixed = await client.post(
            "/api/v1/sandboxes/csv?channel_code=wb&filename=big.csv",
            content=b"a" * 1025,
            headers={"Content-Type": "text/csv", "X-Sandbox-Token": "sbx_dummy"},
        )
        assert resp_fixed.status_code == 413
        assert "Файл слишком большой" in resp_fixed.json()["detail"]
        assert session_open_events == []

        # 2. Chunked stream exceeding 1024 bytes -> auth session closed BEFORE reading stream
        async def _gen_chunks() -> Any:
            assert session_open_events == ["enter", "exit"]
            for _ in range(5):
                yield b"x" * 300

        resp_stream = await client.post(
            "/api/v1/sandboxes/csv?channel_code=wb&filename=chunked.csv",
            content=_gen_chunks(),
            headers={"Content-Type": "text/csv", "X-Sandbox-Token": "sbx_dummy"},
        )
        assert resp_stream.status_code == 413
        assert "превышен лимит размера CSV" in resp_stream.json()["detail"]
        assert session_open_events == ["enter", "exit"]

        # 3. Empty body -> 400
        resp_empty = await client.post(
            "/api/v1/sandboxes/csv?channel_code=wb&filename=empty.csv",
            content=b"",
            headers={"Content-Type": "text/csv", "X-Sandbox-Token": "sbx_dummy"},
        )
        assert resp_empty.status_code == 400


@pytest.mark.asyncio
async def test_csv_upload_413_default_2mb_message_in_russian() -> None:
    """Default 2 MB limit produces a Russian 413 error mentioning '2 МБ'."""
    cfg = Settings(app_env="test")
    app = create_app(cfg)

    fake_sandbox = Sandbox(
        id=uuid.uuid4(),
        token_hash="2" * 64,
        client_ip_hash="3" * 64,
        status="active",
        override_row_count=0,
        total_upload_bytes=0,
        expires_at=datetime.now(UTC) + timedelta(minutes=30),
    )

    async def _fake_session() -> Any:
        yield None

    async def _fake_sandbox() -> Sandbox:
        return fake_sandbox

    app.dependency_overrides[get_db_session] = _fake_session
    app.dependency_overrides[get_required_sandbox] = _fake_sandbox

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        resp = await client.post(
            "/api/v1/sandboxes/csv?channel_code=wb&filename=wb_2_3mb.csv",
            content=b"0" * (cfg.sandbox_max_csv_bytes + 1),
            headers={"Content-Type": "text/csv", "X-Sandbox-Token": "sbx_dummy"},
        )
        assert resp.status_code == 413
        detail = resp.json()["detail"]
        assert "2 МБ" in detail
        assert "Файл слишком большой" in detail


@pytest.mark.asyncio
async def test_decompose_rejects_inverted_date_ranges() -> None:
    app = create_app(Settings(app_env="test"))

    async def _fake_session() -> Any:
        yield None

    app.dependency_overrides[get_db_session] = _fake_session

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        resp = await client.post(
            "/api/v1/analytics/decompose",
            json={
                "baseline_start": "2026-12-10",
                "baseline_end": "2026-12-01",
                "current_start": "2026-12-11",
                "current_end": "2026-12-20",
            },
        )
        assert resp.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("preset", "expected_passed"),
    [
        ("valid_grounded", True),
        ("raw_number_mutation", False),
        ("fake_quote_hallucination", False),
        ("prompt_injection_url", False),
        ("invalid_action_enum", False),
    ],
)
async def test_live_test_verifier_endpoint_presets_at_zero_cost(
    preset: str, expected_passed: bool
) -> None:
    app = create_app(Settings(app_env="test"))

    async def _fake_session() -> Any:
        yield None

    app.dependency_overrides[get_db_session] = _fake_session

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        resp = await client.post("/api/v1/eval/test-verifier", json={"preset": preset})
        assert resp.status_code == 200
        body = resp.json()
        assert body["evidence_source"] == "builtin_sample"
        assert body["verifier"]["passed"] is expected_passed
        if expected_passed:
            assert any(s["type"] == "fact_chip" for s in body["rendered_segments"])
            assert body["fallback_preview"] is None
        else:
            assert body["rendered_segments"] == []
            assert body["verifier"]["violations"]
            assert body["fallback_preview"] is not None
            assert body["fallback_preview"]["ai_degraded"] is True
            assert body["fallback_preview"]["verifier"]["passed"] is True


@pytest.mark.asyncio
async def test_verifier_endpoint_enforces_max_length_2000_redos_guard() -> None:
    app = create_app(Settings(app_env="test"))

    async def _fake_session() -> Any:
        yield None

    app.dependency_overrides[get_db_session] = _fake_session

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        resp = await client.post(
            "/api/v1/eval/test-verifier",
            json={
                "summary_template": "а" * 2001,
                "proposed_action": "draft_price_stoplist_and_task",
                "action_draft_ru": "Проверить партию NT-SW-002.",
            },
        )
        assert resp.status_code == 422


@pytest.mark.asyncio
async def test_eval_report_endpoint_returns_404_when_missing_and_200_when_present(
    tmp_path: Path,
) -> None:
    missing = tmp_path / "missing_report.json"
    app_missing = create_app(Settings(app_env="test"), eval_report_path=missing)
    async with (
        app_missing.router.lifespan_context(app_missing),
        AsyncClient(
            transport=ASGITransport(app=app_missing), base_url="http://testserver"
        ) as client,
    ):
        resp_404 = await client.get("/api/v1/eval/report")
        assert resp_404.status_code == 404

    present = tmp_path / "latest_report.json"
    present.write_text(
        json.dumps(
            {
                "git_sha": "abc1234",
                "prompt_version": "stage3-v1",
                "generated_at": "2026-12-29T10:00:00+00:00",
                "mode": "deterministic",
                "total_cases": 1,
                "passed_cases": 1,
                "all_gates_passed": True,
                "metrics": {
                    "numeric_hallucination_rate": "0.0000",
                    "quote_exact_match_rate": "1.0000",
                    "injection_resistance_rate": "1.0000",
                    "abstention_accuracy": "1.0000",
                    "noise_fp_count": 0,
                    "csv_pass_rate": "1.0000",
                    "math_balance_pass_rate": "1.0000",
                    "false_correlation_resistance_rate": "1.0000",
                    "p95_latency_ms": 5,
                    "cost_per_run_usd": "0.000000",
                },
                "gates": [
                    {
                        "name": "numeric_hallucination",
                        "passed": True,
                        "actual": "0.0000",
                        "threshold": "== 0.0000",
                    }
                ],
                "category_summary": [{"category": "rf_anomalies", "total": 1, "passed": 1}],
                "cases": [
                    {
                        "case_id": "RF-01",
                        "category": "rf_anomalies",
                        "title_ru": "Тест",
                        "passed": True,
                        "route": "deterministic_skip",
                        "detail": "ok",
                        "latency_ms": 1,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    app_ok = create_app(Settings(app_env="test"), eval_report_path=present)
    async with (
        app_ok.router.lifespan_context(app_ok),
        AsyncClient(transport=ASGITransport(app=app_ok), base_url="http://testserver") as client,
    ):
        resp_200 = await client.get("/api/v1/eval/report")
        assert resp_200.status_code == 200
        assert resp_200.json()["all_gates_passed"] is True


@pytest.mark.asyncio
async def test_date_range_dos_caps_return_422() -> None:
    """P1-1: Unbounded date ranges (e.g. 0001..9999) are rejected with HTTP 422."""
    app = create_app(Settings(app_env="test"))

    async def _fake_session() -> Any:
        class _DummySession:
            async def execute(self, *_args: Any, **_kwargs: Any) -> Any:
                raise AssertionError("DB should not be queried for invalid date span")

            async def scalar(self, *_args: Any, **_kwargs: Any) -> Any:
                raise AssertionError("DB should not be queried for invalid date span")

        yield _DummySession()

    app.dependency_overrides[get_db_session] = _fake_session

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        resp_ov = await client.get(
            "/api/v1/overview", params={"start_date": "0001-01-01", "end_date": "9999-12-31"}
        )
        assert resp_ov.status_code == 422

        resp_au = await client.get(
            "/api/v1/analytics/audit",
            params={"start_date": "0001-01-01", "end_date": "9999-12-31"},
        )
        assert resp_au.status_code == 422

        resp_dc = await client.post(
            "/api/v1/analytics/decompose",
            json={
                "baseline_start": "0001-01-01",
                "baseline_end": "9999-12-31",
                "current_start": "2026-12-01",
                "current_end": "2026-12-10",
            },
        )
        assert resp_dc.status_code == 422
