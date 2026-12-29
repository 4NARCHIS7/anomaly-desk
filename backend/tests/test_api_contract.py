"""Unit tests for FastAPI v1 OpenAPI contract (0 float/number), sample CSVs, and request guards."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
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
        "/api/v1/anomalies/{anomaly_id}",
        "/api/v1/analytics/decompose",
        "/api/v1/analytics/audit",
        "/api/v1/sandboxes",
        "/api/v1/sandboxes/simulate",
        "/api/v1/sandboxes/csv",
        "/api/v1/sandboxes/batches/{batch_id}/confirm",
        "/api/v1/sandboxes/batches/{batch_id}/reject",
        "/api/v1/sandboxes/sample-csv/{preset}",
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
async def test_csv_upload_streaming_cutoff_returns_413_without_reading_unbounded_body() -> None:
    """Verify hard 413 Payload Too Large cutoff via both Content-Length and chunked stream."""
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
        # 1. Oversized fixed payload (Content-Length fast-fail)
        resp_fixed = await client.post(
            "/api/v1/sandboxes/csv?channel_code=wb&filename=big.csv",
            content=b"a" * 1025,
            headers={"Content-Type": "text/csv", "X-Sandbox-Token": "sbx_dummy"},
        )
        assert resp_fixed.status_code == 413

        # 2. Chunked stream (no Content-Length) exceeding 1024 bytes -> hard stream cutoff 413
        async def _gen_chunks() -> Any:
            for _ in range(5):
                yield b"x" * 300

        resp_stream = await client.post(
            "/api/v1/sandboxes/csv?channel_code=wb&filename=chunked.csv",
            content=_gen_chunks(),
            headers={"Content-Type": "text/csv", "X-Sandbox-Token": "sbx_dummy"},
        )
        assert resp_stream.status_code == 413

        # 3. Empty body -> 400
        resp_empty = await client.post(
            "/api/v1/sandboxes/csv?channel_code=wb&filename=empty.csv",
            content=b"",
            headers={"Content-Type": "text/csv", "X-Sandbox-Token": "sbx_dummy"},
        )
        assert resp_empty.status_code == 400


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
