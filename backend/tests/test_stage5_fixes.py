"""Regression tests for Stage 5 live-run fixes: SSE single connection, DELETE sandbox, CSV+SSE."""

from __future__ import annotations

import asyncio
import os
import socket
import uuid
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import httpx
import psycopg
import pytest
import uvicorn
from sqlalchemy import func, select

from backend.app.config import Settings
from backend.app.db import build_async_engine, build_session_factory
from backend.app.integrations.sse import SseHub
from backend.app.main import create_app
from backend.app.models import IngestBatch, Sandbox, SandboxOverride

LIVE_DB = os.getenv("RUN_LIVE_DB_TESTS") == "1"


@pytest.mark.asyncio
async def test_sse_pg_listen_reuses_single_connection_across_timeouts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify _pg_listen_loop keeps 1 PG connection open across empty notifies(timeout) cycles."""
    hub = SseHub()
    connect_calls = 0
    notifies_calls = 0
    delivered: list[str] = []

    def _capture_publish(raw: str) -> int:
        delivered.append(raw)
        return 1

    monkeypatch.setattr(hub, "publish_raw", _capture_publish)

    class FakeConn:
        broken = False

        async def __aenter__(self) -> FakeConn:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def execute(self, sql: str) -> None:
            assert sql.startswith("LISTEN ")

        async def notifies(
            self,
            *,
            timeout: float | None = None,  # noqa: ASYNC109
        ) -> AsyncIterator[Any]:
            nonlocal notifies_calls
            notifies_calls += 1
            assert timeout == 2.0
            if notifies_calls in (1, 2):
                # Empty timeout cycles must NOT drop or reopen the PG connection
                return
            if notifies_calls == 3:
                yield SimpleNamespace(payload='{"event":"hitl.updated"}')
                return
            # 4th cycle triggers clean stop
            hub._stop_event.set()
            return

    async def _fake_connect(dsn: str, *, autocommit: bool = False) -> FakeConn:
        nonlocal connect_calls
        assert autocommit is True
        connect_calls += 1
        return FakeConn()

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", _fake_connect)

    await asyncio.wait_for(hub._pg_listen_loop("postgresql://fake/db"), timeout=2.0)
    assert connect_calls == 1
    assert notifies_calls == 4
    assert delivered == ['{"event":"hitl.updated"}']


@pytest.mark.asyncio
async def test_sse_pg_listen_reconnects_when_connection_broken(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify _pg_listen_loop reconnects cleanly if conn.broken becomes True."""
    hub = SseHub()
    connect_calls = 0

    class BrokenThenStopConn:
        def __init__(self, idx: int) -> None:
            self._idx = idx
            self.broken = False

        async def __aenter__(self) -> BrokenThenStopConn:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def execute(self, _sql: str) -> None:
            return None

        async def notifies(
            self,
            *,
            timeout: float | None = None,  # noqa: ASYNC109
        ) -> AsyncIterator[Any]:
            _ = timeout
            if self._idx == 1:
                self.broken = True
            else:
                hub._stop_event.set()
            items: tuple[Any, ...] = ()
            for item in items:
                yield item

    async def _fake_connect(dsn: str, *, autocommit: bool = False) -> BrokenThenStopConn:
        nonlocal connect_calls
        connect_calls += 1
        return BrokenThenStopConn(connect_calls)

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", _fake_connect)

    await asyncio.wait_for(hub._pg_listen_loop("postgresql://fake/db"), timeout=3.0)
    assert connect_calls == 2


@pytest.mark.skipif(not LIVE_DB, reason="Requires live PostgreSQL 16 (RUN_LIVE_DB_TESTS=1)")
@pytest.mark.asyncio
async def test_delete_current_sandbox_cascades_and_frees_ip_quota() -> None:
    """Default 3/IP quota allows 3 active sandboxes, 4th -> 429, DELETE /current frees slot."""
    settings = Settings(app_env="test")
    assert settings.sandbox_max_per_ip == 3
    assert settings.sandbox_max_active == 25
    app = create_app(settings=settings, enable_sse_listener=False)
    unique_ip = "203.0.113.77"
    extra_tokens: list[str] = []

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r1 = await client.post("/api/v1/sandboxes", headers={"X-Forwarded-For": unique_ip})
            assert r1.status_code == 201
            sbx_id = r1.json()["sandbox_id"]
            token1 = r1.json()["sandbox_token"]

            # 2nd and 3rd sandboxes from same IP succeed under default sandbox_max_per_ip=3
            for _ in range(settings.sandbox_max_per_ip - 1):
                r_extra = await client.post(
                    "/api/v1/sandboxes", headers={"X-Forwarded-For": unique_ip}
                )
                assert r_extra.status_code == 201
                extra_tokens.append(r_extra.json()["sandbox_token"])

            # 4th create from same IP hits 429 while 3 are active
            r_dup = await client.post("/api/v1/sandboxes", headers={"X-Forwarded-For": unique_ip})
            assert r_dup.status_code == 429

            # Upload sample CSV so sandbox has child ingest_batches & sandbox_overrides
            sample = await client.get("/api/v1/sandboxes/sample-csv/normal_wb")
            assert sample.status_code == 200
            up = await client.post(
                "/api/v1/sandboxes/csv",
                params={"channel_code": "wb", "filename": "normal_wb.csv"},
                headers={"X-Sandbox-Token": token1, "Content-Type": "text/csv"},
                content=sample.content,
            )
            assert up.status_code == 200
            assert up.json()["status"] == "accepted"

            # DELETE /current -> 204 No Content and cascades child tables
            del_resp = await client.delete(
                "/api/v1/sandboxes/current",
                headers={"X-Sandbox-Token": token1},
            )
            assert del_resp.status_code == 204

            # Token is now rejected (401)
            after_del = await client.delete(
                "/api/v1/sandboxes/current",
                headers={"X-Sandbox-Token": token1},
            )
            assert after_del.status_code == 401

            # Same IP can immediately create a fresh sandbox without 429
            r2 = await client.post("/api/v1/sandboxes", headers={"X-Forwarded-For": unique_ip})
            assert r2.status_code == 201
            token2 = r2.json()["sandbox_token"]
            for tok in [token2, *extra_tokens]:
                assert (
                    await client.delete(
                        "/api/v1/sandboxes/current",
                        headers={"X-Sandbox-Token": tok},
                    )
                ).status_code == 204

    # Verify zero orphaned rows remain in PG 16
    eng = build_async_engine(settings)
    sf = build_session_factory(eng)
    try:
        async with sf() as session:
            assert (
                await session.scalar(
                    select(func.count()).select_from(Sandbox).where(Sandbox.id == sbx_id)
                )
                == 0
            )
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(SandboxOverride)
                    .where(SandboxOverride.sandbox_id == sbx_id)
                )
                == 0
            )
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(IngestBatch)
                    .where(IngestBatch.sandbox_id == sbx_id)
                )
                == 0
            )
    finally:
        await eng.dispose()


@pytest.mark.skipif(not LIVE_DB, reason="Requires live PostgreSQL 16 (RUN_LIVE_DB_TESTS=1)")
@pytest.mark.asyncio
async def test_sse_stream_does_not_block_concurrent_csv_uploads() -> None:
    """Open SSE stream must release DB session/locks before streaming so CSV uploads never hang."""
    settings = Settings(app_env="test")
    app = create_app(settings=settings, enable_sse_listener=False)
    unique_ip = f"203.0.113.{uuid.uuid4().int % 200 + 20}"

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    server_task = asyncio.create_task(server.serve())
    try:
        for _ in range(50):
            if server.started:
                break
            await asyncio.sleep(0.05)
        assert server.started

        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5.0) as client:
            r = await client.post("/api/v1/sandboxes", headers={"X-Forwarded-For": unique_ip})
            assert r.status_code == 201
            token = r.json()["sandbox_token"]
            try:
                async with client.stream(
                    "GET", f"/api/v1/events/stream?sandbox_token={token}"
                ) as sse_resp:
                    assert sse_resp.status_code == 200
                    lines = sse_resp.aiter_lines()
                    first_line = await lines.__anext__()
                    assert first_line.startswith("event: sse.connected")

                    for preset, expected_status in (
                        ("broken_below_cogs_hard", "hard_blocked"),
                        ("promo_11_11_soft", "soft_quarantine"),
                        ("normal_wb", "accepted"),
                    ):
                        sample = await client.get(f"/api/v1/sandboxes/sample-csv/{preset}")
                        assert sample.status_code == 200
                        ch = sample.headers.get("x-sample-channel", "wb")
                        up = await client.post(
                            "/api/v1/sandboxes/csv",
                            params={"channel_code": ch, "filename": f"{preset}.csv"},
                            headers={"X-Sandbox-Token": token, "Content-Type": "text/csv"},
                            content=sample.content,
                        )
                        assert up.status_code == 200, up.text
                        assert up.json()["status"] == expected_status
            finally:
                await client.delete(
                    "/api/v1/sandboxes/current",
                    headers={"X-Sandbox-Token": token},
                )
    finally:
        server.should_exit = True
        await asyncio.wait_for(server_task, timeout=5.0)


@pytest.mark.skipif(not LIVE_DB, reason="Requires live PostgreSQL 16 (RUN_LIVE_DB_TESTS=1)")
@pytest.mark.asyncio
async def test_e2e_polish_cow_overview_dedup_audit_inheritance_and_sandbox_batches() -> None:
    """Verify CoW dedup on /overview, clone audit trail inheritance, and GET /sandboxes/batches."""
    settings = Settings(app_env="test")
    app = create_app(settings=settings, enable_sse_listener=False)
    ip_a = f"203.0.113.{uuid.uuid4().int % 100 + 110}"
    ip_b = f"203.0.113.{uuid.uuid4().int % 100 + 111}"
    tokens_to_clean: list[str] = []

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        try:
            # 1. Anonymous GET /api/v1/sandboxes/batches -> 401
            assert (await client.get("/api/v1/sandboxes/batches")).status_code == 401

            sbx_a = (
                await client.post("/api/v1/sandboxes", headers={"X-Forwarded-For": ip_a})
            ).json()
            sbx_b = (
                await client.post("/api/v1/sandboxes", headers={"X-Forwarded-For": ip_b})
            ).json()
            tok_a = sbx_a["sandbox_token"]
            tok_b = sbx_b["sandbox_token"]
            tokens_to_clean.extend([tok_a, tok_b])

            # 2. Baseline overview before HITL approval
            ov_before = (
                await client.get("/api/v1/overview?days=30", headers={"X-Sandbox-Token": tok_a})
            ).json()
            list_before = (
                await client.get("/api/v1/anomalies", headers={"X-Sandbox-Token": tok_a})
            ).json()
            inv2_base = next(it for it in list_before["items"] if it["invariant_code"] == "INV-2")
            base_detail = (
                await client.get(
                    f"/api/v1/anomalies/{inv2_base['id']}",
                    headers={"X-Sandbox-Token": tok_a},
                )
            ).json()
            assert len(base_detail["audit_trail"]) >= 1
            assert base_detail["audit_trail"][0]["from_status"] is None
            assert base_detail["audit_trail"][0]["to_status"] == "new"

            # 3. Approve base INV-2 -> creates CoW clone with inherited registration audit entry
            act = await client.post(
                f"/api/v1/anomalies/{inv2_base['id']}/actions",
                headers={
                    "X-Sandbox-Token": tok_a,
                    "Idempotency-Key": f"e2e-app-{uuid.uuid4().hex[:8]}",
                },
                json={"target_status": "approved", "expected_version": inv2_base["version"]},
            )
            assert act.status_code == 200, act.text
            clone_id = act.json()["anomaly"]["id"]
            assert clone_id != inv2_base["id"]

            clone_detail = (
                await client.get(
                    f"/api/v1/anomalies/{clone_id}",
                    headers={"X-Sandbox-Token": tok_a},
                )
            ).json()
            trail = clone_detail["audit_trail"]
            assert len(trail) == 2
            assert trail[0]["from_status"] is None
            assert trail[0]["to_status"] == "new"
            assert trail[1]["from_status"] == "new"
            assert trail[1]["to_status"] == "approved"

            # 4. GET /api/v1/overview deduplicates CoW clone over base row by incident_key
            ov_after = (
                await client.get("/api/v1/overview?days=30", headers={"X-Sandbox-Token": tok_a})
            ).json()
            list_after = (
                await client.get("/api/v1/anomalies", headers={"X-Sandbox-Token": tok_a})
            ).json()

            marker_ids = {
                m["anomaly_id"] for pt in ov_after["timeseries"] for m in pt["anomaly_markers"]
            }
            marker_keys = {
                m["incident_key"] for pt in ov_after["timeseries"] for m in pt["anomaly_markers"]
            }
            assert len(marker_ids) == len(marker_keys)
            assert inv2_base["id"] not in marker_ids
            assert clone_id in marker_ids
            assert len(marker_ids) <= list_after["total"]
            assert len({b["incident_key"] for b in ov_after["top_bleeders"]}) == len(
                ov_after["top_bleeders"]
            )
            assert ov_after["active_anomalies_count"] == ov_before["active_anomalies_count"] - 1

            # 5. CSV upload (missing RU headers -> RU detail) + accepted CSV + GET /batches
            raw_bad_wb = (
                "\ufeffНомер отчёта;Артикул поставщика;К перечислению\n1;NT-HD-001;2500\n"
            ).encode()
            bad_up = await client.post(
                "/api/v1/sandboxes/csv?channel_code=wb&filename=raw_wb.csv",
                headers={"X-Sandbox-Token": tok_a, "Content-Type": "text/csv"},
                content=raw_bad_wb,
            )
            assert bad_up.status_code == 200
            assert bad_up.json()["status"] == "hard_blocked"
            bad_detail = bad_up.json()["breaker_reasons"][0]["detail"]
            assert "Артикул поставщика" in bad_detail
            assert "дата, артикул, размер, склад, заказы, цена" in bad_detail

            sample_cp = await client.get("/api/v1/sandboxes/sample-csv/cp1251_semicolon")
            assert sample_cp.status_code == 200
            ok_up = await client.post(
                "/api/v1/sandboxes/csv?channel_code=wb&filename=wb_cp1251.csv",
                headers={"X-Sandbox-Token": tok_a, "Content-Type": "text/csv"},
                content=sample_cp.content,
            )
            assert ok_up.status_code == 200
            assert ok_up.json()["status"] == "accepted"

            batches_a = await client.get(
                "/api/v1/sandboxes/batches",
                headers={"X-Sandbox-Token": tok_a},
            )
            assert batches_a.status_code == 200
            body_a = batches_a.json()
            assert body_a["sandbox_id"] == sbx_a["sandbox_id"]
            assert body_a["override_row_count"] >= 1
            assert len(body_a["batches"]) == 2
            assert {b["filename"] for b in body_a["batches"]} == {"raw_wb.csv", "wb_cp1251.csv"}
            assert any(a["id"] == clone_id for a in body_a["detected_anomalies"])

            # Anti-IDOR: Sandbox B sees 0 of Sandbox A's batches, overrides, or CoW anomalies
            batches_b = await client.get(
                "/api/v1/sandboxes/batches",
                headers={"X-Sandbox-Token": tok_b},
            )
            assert batches_b.status_code == 200
            body_b = batches_b.json()
            assert body_b["sandbox_id"] == sbx_b["sandbox_id"]
            assert body_b["override_row_count"] == 0
            assert body_b["batches"] == []
            assert body_b["detected_anomalies"] == []
        finally:
            for tok in tokens_to_clean:
                await client.delete("/api/v1/sandboxes/current", headers={"X-Sandbox-Token": tok})
