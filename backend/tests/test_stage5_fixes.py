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
    """DELETE /api/v1/sandboxes/current cascades child data and allows immediate re-create."""
    settings = Settings(app_env="test")
    app = create_app(settings=settings, enable_sse_listener=False)
    unique_ip = "203.0.113.77"

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r1 = await client.post("/api/v1/sandboxes", headers={"X-Forwarded-For": unique_ip})
            assert r1.status_code == 201
            sbx_id = r1.json()["sandbox_id"]
            token1 = r1.json()["sandbox_token"]

            # Second create from same IP hits 429 while active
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
            assert (
                await client.delete(
                    "/api/v1/sandboxes/current",
                    headers={"X-Sandbox-Token": token2},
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
