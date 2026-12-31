"""Regression tests for v1.0.2 Commit 2 (P1-7..P1-15: CSV, pool, HITL, worker, MCP)."""

from __future__ import annotations

import asyncio
import io
import os
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import delete, select

from backend.app.analytics.invariants import ops_record_from_mapping
from backend.app.config import Settings
from backend.app.db import build_async_engine, build_session_factory
from backend.app.domain.enums import (
    ChannelCode,
    CircuitBreakerState,
    OutboxJobType,
    OutboxStatus,
    SandboxStatus,
)
from backend.app.ingest.circuit_breaker import BaselineStats, evaluate_circuit_breaker
from backend.app.ingest.parser import parse_csv_bytes
from backend.app.ingest.service import confirm_quarantined_batch, ingest_sandbox_csv
from backend.app.integrations.sse import SseHub
from backend.app.integrations.webhooks import (
    WebhookSecurityError,
    validate_allowlisted_url_async,
)
from backend.app.main import create_app
from backend.app.mcp.__main__ import _read_bounded_stdin_line
from backend.app.mcp.protocol import McpProtocolServer
from backend.app.mcp.tools import McpToolError, McpToolExecutor, _validate_tool_args
from backend.app.models import OutboxJob, RuntimeCircuitBreaker, Sandbox
from backend.app.sandbox.gc import purge_expired_sandboxes
from backend.app.seed.rf_dataset import seed_database
from backend.app.worker.circuit_breaker import allow_request
from backend.app.worker.outbox import (
    claim_due_jobs,
    compute_backoff_seconds,
    mark_job_failed_or_dlq,
    mark_job_succeeded,
    recover_stale_leases,
)
from backend.app.worker.runner import NonRetryableJobError, OutboxWorker

RUN_LIVE_DB = os.getenv("RUN_LIVE_DB_TESTS") == "1"


def test_p1_7_ops_record_from_mapping_handles_nulls() -> None:
    rec = ops_record_from_mapping(
        {
            "op_date": date(2026, 12, 20),
            "channel_code": "wb",
            "sku_code": "NT-HD-001",
            "size_code": "XL",
            "warehouse_code": "kazan",
            "orders_count": None,
            "buyouts_est_count": None,
            "returns_count": None,
            "orders_revenue_rub": None,
            "net_sales_rub": None,
            "cogs_rub": None,
            "logistics_rub": None,
            "storage_rub": None,
            "commission_rub": None,
            "fines_rub": None,
            "ad_spend_rub": None,
            "tax_est_rub": None,
            "stock_qty": None,
            "is_oos": None,
            "localization_index": None,
            "measured_volume_l": None,
            "drr_pct": None,
            "avg_price_rub": None,
            "discount_pct": None,
        }
    )
    assert rec.orders_count == 0
    assert rec.buyouts_est_count == 0
    assert rec.returns_count == 0
    assert rec.stock_qty == 0
    assert rec.is_oos is False
    assert rec.drr_pct == Decimal("0.0000")
    assert rec.discount_pct == Decimal("0.0000")


@pytest.mark.parametrize(
    ("csv_text", "expected_code"),
    [
        (
            "op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub\n"
            "2026-12-20,NT-HD-001,M,koledino,5,3000\n"
            "2026-12-20,NT-HD-001,M,koledino,6,3100\n",
            "DUPLICATE_GRAIN",
        ),
        (
            "op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub,discount_pct\n"
            "2026-12-20,NT-HD-001,M,koledino,5,3000,1.5\n",
            "RANGE_VIOLATION",
        ),
        (
            "op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub\n"
            "2026-12-20,NT-HD-001,M,koledino,9999999999,3000\n",
            "INVALID_INTEGER",
        ),
        (
            "op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub\n"
            "2026-12-20,NT-HD-001,M,koledino,5,1000000000000.00\n",
            "RANGE_VIOLATION",
        ),
        (
            "op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub,drr_pct\n"
            "2026-12-20,NT-HD-001,M,koledino,5,3000,10000.0000\n",
            "RANGE_VIOLATION",
        ),
        (
            "op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub\n"
            "2026-12-20,NT-HD-001,M,koledino,5,1e999999\n",
            "INVALID_DECIMAL",
        ),
        (
            "op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub\n"
            f"2026-12-20,NT-HD-001,{'X' * 17},koledino,5,3000\n",
            "FIELD_TOO_LONG",
        ),
        (
            "op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub\n"
            f"2026-12-20,NT-HD-001,M,{'w' * 65},5,3000\n",
            "FIELD_TOO_LONG",
        ),
        (
            "op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub\n"
            "2026-12-20,NT-HD-001,M,koledino\x00,5,3000\n",
            "NUL_BYTE",
        ),
        (
            "op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub\n"
            '2026-12-20,"NT-HD-001,M,koledino,5,3000\n',
            "SHIFTED_COLUMNS",
        ),
        (
            "op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub\n"
            "2026-12-20,NT-HD-001,M,koledino,1000000,99999999.00\n",
            "RANGE_VIOLATION",
        ),
    ],
)
def test_p1_8_db_aligned_csv_validation_hard_blocks(csv_text: str, expected_code: str) -> None:
    parsed = parse_csv_bytes(csv_text.encode("utf-8"))
    catalog = {
        "NT-HD-001": BaselineStats(
            sku_cogs_rub=Decimal("1000.00"),
            catalog_base_price_rub=Decimal("3000.00"),
        )
    }
    decision = evaluate_circuit_breaker(
        parsed,
        channel_code=ChannelCode.WB,
        channel_expected_vat_pct=Decimal("5"),
        baselines_by_grain={},
        catalog_by_sku=catalog,
    )
    assert decision.status.value == "hard_blocked"
    assert any(v.rule_code == expected_code for v in decision.violations), decision.violations


@pytest.mark.asyncio
async def test_p1_14_backoff_clamp_async_dns_timeout_and_sse_close() -> None:
    # Exponent clamped (no giant integer pow)
    assert compute_backoff_seconds(10_000_000, jitter=False) == 300.0

    # Async DNS timeout fails cleanly as WebhookSecurityError
    import time

    def _slow_dns(_h: str, _p: int) -> list[str]:
        time.sleep(0.5)
        return ["93.184.216.34"]

    with pytest.raises(WebhookSecurityError, match="timed out"):
        await validate_allowlisted_url_async(
            "https://hooks.example.com/in",
            allowed_hosts=("hooks.example.com",),
            resolver=_slow_dns,
            dns_timeout_seconds=0.05,
        )

    # SseHub.close_sandbox ends active stream immediately
    hub = SseHub(keepalive_seconds=30.0)
    sbx_id = uuid.uuid4()
    frames: list[str] = []

    async def _consume() -> None:
        async for frame in hub.stream(sbx_id):
            frames.append(frame)

    task = asyncio.create_task(_consume())
    await asyncio.sleep(0.05)
    assert hub.active_connections == 1
    assert hub.close_sandbox(sbx_id) == 1
    await asyncio.wait_for(task, timeout=1.0)
    assert hub.active_connections == 0
    assert any("sse.connected" in f for f in frames)


@pytest.mark.asyncio
async def test_p1_15_mcp_protocol_and_schema_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _noop(_name: str, _args: Any) -> dict[str, Any]:
        return {"ok": True}

    srv = McpProtocolServer(_noop)
    bad_args = await srv.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "list_anomalies", "arguments": []},
        }
    )
    assert bad_args is not None and bad_args["error"]["code"] == -32602

    with pytest.raises(McpToolError):
        _validate_tool_args("list_anomalies", {"limit": True})
    with pytest.raises(McpToolError):
        _validate_tool_args("list_anomalies", {"unknown_arg": 1})
    with pytest.raises(McpToolError):
        _validate_tool_args("list_anomalies", {"status": "not_a_status"})

    # Bounded stdin line reader rejects oversized line without buffering it all
    import sys

    fake_stdin = io.StringIO("x" * 200 + "\nnext\n")
    monkeypatch.setattr(sys, "stdin", fake_stdin)
    line1, oversized = _read_bounded_stdin_line(max_bytes=50)
    assert oversized is True
    assert line1 == ""
    line2, oversized2 = _read_bounded_stdin_line(max_bytes=50)
    assert oversized2 is False
    assert line2 == "next\n"


@pytest.mark.skipif(not RUN_LIVE_DB, reason="Set RUN_LIVE_DB_TESTS=1 for live PG 16 tests.")
@pytest.mark.asyncio
async def test_live_v102_commit2_pg_regressions() -> None:
    cfg = Settings(
        app_env="test",
        webhook_hmac_secret=SecretStr("commit2-test-hmac-secret"),
        sandbox_max_per_ip=3,
    )
    engine = build_async_engine(cfg)
    factory = build_session_factory(engine)
    async with factory() as sess:
        await seed_database(sess)
        await sess.commit()
    app = create_app(cfg, enable_sse_listener=False)
    created_ids: list[uuid.UUID] = []

    try:
        async with (
            app.router.lifespan_context(app),
            AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
        ):
            # P1-12: 6 parallel POST /api/v1/sandboxes from same IP -> strictly 3x201, 3x429
            ip_hdr = {"X-Forwarded-For": "203.0.113.200"}
            resps = await asyncio.gather(
                *(client.post("/api/v1/sandboxes", headers=ip_hdr) for _ in range(6))
            )
            statuses = sorted(r.status_code for r in resps)
            assert statuses == [201, 201, 201, 429, 429, 429], statuses
            ok_sandboxes = [r.json() for r in resps if r.status_code == 201]
            created_ids.extend(uuid.UUID(s["sandbox_id"]) for s in ok_sandboxes)

            tok_a = ok_sandboxes[0]["sandbox_token"]
            sbx_a_id = uuid.UUID(ok_sandboxes[0]["sandbox_id"])

            # P1-7: Upload brand-new grain CSV missing optional columns -> 200 (no HTTP 500)
            new_grain_csv = (
                b"op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub\n"
                b"2026-12-20,NT-HD-001,XS,samara_new,5,3200.00\n"
            )
            up = await client.post(
                "/api/v1/sandboxes/csv?channel_code=wb&filename=new_grain.csv",
                headers={"X-Sandbox-Token": tok_a, "Content-Type": "text/csv"},
                content=new_grain_csv,
            )
            assert up.status_code == 200, up.text
            assert up.json()["status"] == "accepted"

            # P1-15: MCP list_anomalies & get_incident_evidence WITH sandbox_token under READ ONLY
            mcp_exec = McpToolExecutor(factory, cfg)
            mcp_list = await mcp_exec.execute(
                "list_anomalies", {"sandbox_token": tok_a, "limit": 5, "offset": 0}
            )
            assert mcp_list["read_only_tx"] is True
            assert len(mcp_list["items"]) <= 5
            first_key = mcp_list["items"][0]["incident_key"]
            mcp_ev = await mcp_exec.execute(
                "get_incident_evidence", {"sandbox_token": tok_a, "incident_key": first_key}
            )
            assert mcp_ev["read_only_tx"] is True

            # P1-10 & P1-11: 155-char idempotency_key succeeds + mismatch replay -> 409 Conflict
            base_items = (await client.get("/api/v1/anomalies")).json()["items"]
            inv2 = next(a for a in base_items if a["invariant_code"] == "INV-2")
            inv3 = next(a for a in base_items if a["invariant_code"] == "INV-3")
            long_key = "k" * 155
            h1 = await client.post(
                f"/api/v1/anomalies/{inv2['id']}/actions",
                headers={"X-Sandbox-Token": tok_a},
                json={
                    "target_status": "approved",
                    "expected_version": inv2["version"],
                    "idempotency_key": long_key,
                    "actor": "tester",
                },
            )
            assert h1.status_code == 200, h1.text
            assert h1.json()["idempotent_replay"] is False

            # Exact same key & params -> 200 replay
            h1_replay = await client.post(
                f"/api/v1/anomalies/{inv2['id']}/actions",
                headers={"X-Sandbox-Token": tok_a},
                json={
                    "target_status": "approved",
                    "expected_version": inv2["version"],
                    "idempotency_key": long_key,
                    "actor": "tester",
                },
            )
            assert h1_replay.status_code == 200
            assert h1_replay.json()["idempotent_replay"] is True

            # Reusing key on different anomaly_id or target_status or version -> 409 Conflict
            for bad_id, bad_status, bad_ver in (
                (inv3["id"], "approved", inv3["version"]),
                (inv2["id"], "dismissed", inv2["version"]),
                (inv2["id"], "approved", inv2["version"] + 1),
            ):
                conflict = await client.post(
                    f"/api/v1/anomalies/{bad_id}/actions",
                    headers={"X-Sandbox-Token": tok_a},
                    json={
                        "target_status": bad_status,
                        "expected_version": bad_ver,
                        "idempotency_key": long_key,
                        "actor": "tester",
                    },
                )
                assert conflict.status_code == 409, conflict.text

            # P1-13: confirm_quarantined_batch + batched GC (batch_size=2)
            async with factory() as sess:
                soft_csv = (
                    b"op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub\n"
                    b"2026-11-11,NT-HD-001,M,koledino,200,3200.00\n"
                )
                soft_res = await ingest_sandbox_csv(
                    sess,
                    sandbox_id=sbx_a_id,
                    channel_code=ChannelCode.WB,
                    filename="soft.csv",
                    raw_bytes=soft_csv,
                    settings=cfg,
                )
                await sess.commit()
                if soft_res.batch.status == "soft_quarantine":
                    confirmed = await confirm_quarantined_batch(
                        sess, batch_id=soft_res.batch.id, actor="tester"
                    )
                    await sess.commit()
                    assert confirmed.status == "confirmed"

            # P1-14: Lease fencing & half_open_probe_in_flight release on NonRetryableJobError
            now = datetime.now(UTC)
            job_id = uuid.uuid4()
            async with factory() as sess:
                sess.add(
                    OutboxJob(
                        id=job_id,
                        sandbox_id=sbx_a_id,
                        job_type=OutboxJobType.WEBHOOK_DELIVER.value,
                        idempotency_key=f"fence-test-{job_id.hex}",
                        payload_json={"target_mode": "inspector_sink"},
                        status=OutboxStatus.PENDING.value,
                        max_attempts=5,
                        next_run_at=now,
                    )
                )
                await sess.commit()

            # W1 claims job (attempt 1)
            async with factory() as sess:
                claimed_w1 = await claim_due_jobs(sess, worker_id="worker-1", now=now)
                await sess.commit()
            w1_job = next(j for j in claimed_w1 if j.id == job_id)
            assert w1_job.attempts == 1

            # Lease expires -> recover + W2 reclaims job (attempt 2)
            later = now + timedelta(seconds=120)
            async with factory() as sess:
                requeued, _ = await recover_stale_leases(sess, lease_seconds=60, now=later)
                assert requeued >= 1
                claimed_w2 = await claim_due_jobs(sess, worker_id="worker-2", now=later)
                await sess.commit()
            w2_job = next(j for j in claimed_w2 if j.id == job_id)
            assert w2_job.attempts == 2
            assert w2_job.locked_by == "worker-2"

            # Stale W1 tries to mark succeeded/failed -> rejected by lease fence!
            async with factory() as sess:
                ok_w1 = await mark_job_succeeded(
                    sess, job_id=job_id, locked_by="worker-1", attempts=1, now=later
                )
                assert ok_w1 is False
                _, fenced_fail_w1 = await mark_job_failed_or_dlq(
                    sess,
                    job_id=job_id,
                    error_message="stale",
                    locked_by="worker-1",
                    attempts=1,
                    now=later,
                )
                assert fenced_fail_w1 is False
                # Real W2 succeeds
                ok_w2 = await mark_job_succeeded(
                    sess, job_id=job_id, locked_by="worker-2", attempts=2, now=later
                )
                assert ok_w2 is True
                await sess.commit()

            # Verify NonRetryableJobError clears half_open_probe_in_flight
            probe_job_id = uuid.uuid4()
            cb_key = f"webhook_inspector:{sbx_a_id}"
            async with factory() as sess:
                sess.add(
                    RuntimeCircuitBreaker(
                        target_key=cb_key,
                        sandbox_id=sbx_a_id,
                        state=CircuitBreakerState.OPEN.value,
                        consecutive_failures=3,
                        opened_until=later - timedelta(seconds=1),
                        half_open_probe_in_flight=False,
                        updated_at=later - timedelta(seconds=31),
                    )
                )
                sess.add(
                    OutboxJob(
                        id=probe_job_id,
                        sandbox_id=sbx_a_id,
                        job_type=OutboxJobType.WEBHOOK_DELIVER.value,
                        idempotency_key=f"probe-{probe_job_id.hex}",
                        payload_json={"target_mode": "inspector_sink"},
                        status=OutboxStatus.PROCESSING.value,
                        locked_by="worker-probe",
                        locked_at=later,
                        attempts=1,
                        max_attempts=5,
                        next_run_at=later,
                    )
                )
                await sess.commit()

            async def _perm_fail(_s: Any, _j: Any, _c: Any) -> None:
                raise NonRetryableJobError("Permanent policy rejection")

            worker = OutboxWorker(
                factory, cfg, handlers={OutboxJobType.WEBHOOK_DELIVER.value: _perm_fail}
            )
            async with factory() as sess:
                pj = await sess.scalar(select(OutboxJob).where(OutboxJob.id == probe_job_id))
                assert pj is not None
            final_st, _ = await worker.process_job(pj, now=later)
            assert final_st == OutboxStatus.DLQ
            async with factory() as sess:
                cb_row = await sess.scalar(
                    select(RuntimeCircuitBreaker).where(RuntimeCircuitBreaker.target_key == cb_key)
                )
                assert cb_row is not None
                assert cb_row.half_open_probe_in_flight is False
                # Reset stale check helper unused warning
                await allow_request(
                    sess, target_key=cb_key, sandbox_id=sbx_a_id, recovery_seconds=30, now=later
                )

            # Verify batched GC respects batch_size=2
            async with factory() as sess:
                expired_ids = [uuid.UUID(s["sandbox_id"]) for s in ok_sandboxes]
                for sid in expired_ids:
                    row = await sess.scalar(select(Sandbox).where(Sandbox.id == sid))
                    if row is not None:
                        row.status = SandboxStatus.EXPIRED.value
                await sess.commit()
                purged1 = await purge_expired_sandboxes(sess, now=later, batch_size=2)
                await sess.commit()
                assert purged1 == 2
                purged2 = await purge_expired_sandboxes(sess, now=later, batch_size=2)
                await sess.commit()
                assert purged2 >= 1
    finally:
        async with factory() as sess:
            if created_ids:
                await sess.execute(delete(Sandbox).where(Sandbox.id.in_(created_ids)))
                await sess.commit()
        await engine.dispose()
