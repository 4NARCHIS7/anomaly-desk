"""Live PostgreSQL 16 Stage 4 integration tests: HITL, SKIP LOCKED, CB/DLQ, SSRF, TG/SSE, export."""

from __future__ import annotations

import asyncio
import io
import os
import uuid
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.analytics.scanner import run_analytics_scan
from backend.app.config import Settings
from backend.app.db import build_async_engine, build_session_factory
from backend.app.domain.enums import (
    AnomalyStatus,
    CircuitBreakerState,
    OutboxJobType,
    OutboxStatus,
    WebhookDeliveryStatus,
    WebhookTargetMode,
)
from backend.app.integrations.telegram import (
    encode_callback_data,
    hash_link_token,
    process_telegram_update,
)
from backend.app.integrations.webhooks import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    deliver_webhook_job,
    verify_webhook_signature,
)
from backend.app.main import create_app
from backend.app.models import (
    AnomalyAuditLog,
    OutboxJob,
    RuntimeCircuitBreaker,
    Sandbox,
    SandboxTelegramLink,
)
from backend.app.sandbox.gc import purge_expired_sandboxes
from backend.app.seed.rf_dataset import seed_database
from backend.app.worker.circuit_breaker import inspector_cb_key
from backend.app.worker.runner import OutboxWorker

REPO_ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_LIVE_DB_TESTS") != "1",
    reason="Set RUN_LIVE_DB_TESTS=1 with running PostgreSQL 16 to run live Stage 4 tests.",
)


async def _ensure_migrated_and_seeded() -> None:
    proc = await asyncio.create_subprocess_exec(
        "uv",
        "run",
        "alembic",
        "upgrade",
        "head",
        cwd=REPO_ROOT,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate()
    assert proc.returncode == 0, stderr.decode()

    engine = build_async_engine(Settings(app_env="test"))
    factory = build_session_factory(engine)
    try:
        async with factory() as session:
            await seed_database(session)
            await run_analytics_scan(session, sandbox_id=None, persist=True)
    finally:
        await engine.dispose()


async def _cleanup_sandboxes(factory: Any, sandbox_ids: Sequence[uuid.UUID | str]) -> None:
    uuids = [uuid.UUID(str(s)) for s in sandbox_ids]
    async with factory() as sess:
        await sess.execute(delete(Sandbox).where(Sandbox.id.in_(uuids)))
        await sess.commit()


async def test_live_alembic_0003_roundtrip_and_zero_float() -> None:
    for cmd in (
        ("uv", "run", "alembic", "upgrade", "head"),
        ("uv", "run", "alembic", "downgrade", "-1"),
        ("uv", "run", "alembic", "upgrade", "head"),
        ("uv", "run", "alembic", "check"),
    ):
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=REPO_ROOT,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        assert proc.returncode == 0, f"{cmd} failed:\n{stdout.decode()}\n{stderr.decode()}"

    engine = build_async_engine(Settings(app_env="test"))
    try:
        async with engine.connect() as conn:
            floats = (
                await conn.execute(
                    text(
                        "SELECT table_name, column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' "
                        "AND data_type IN ('real', 'double precision', 'float4', 'float8')"
                    )
                )
            ).fetchall()
            assert floats == []
    finally:
        await engine.dispose()


async def test_live_hitl_cow_isolation_version_race_idempotency_and_abstention() -> None:
    await _ensure_migrated_and_seeded()
    app = create_app(Settings(app_env="test"))
    created_sandboxes: list[str] = []

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        try:
            sbx_a = (
                await client.post("/api/v1/sandboxes", headers={"X-Forwarded-For": "203.0.113.11"})
            ).json()
            sbx_b = (
                await client.post("/api/v1/sandboxes", headers={"X-Forwarded-For": "203.0.113.12"})
            ).json()
            created_sandboxes.extend([sbx_a["sandbox_id"], sbx_b["sandbox_id"]])
            tok_a = sbx_a["sandbox_token"]
            tok_b = sbx_b["sandbox_token"]

            base_list = (await client.get("/api/v1/anomalies")).json()["items"]
            inv2 = next(a for a in base_list if a["invariant_code"] == "INV-2")
            abstain = next(a for a in base_list if a["is_abstention"] is True)

            # 1. Anonymous HITL mutation is rejected (401)
            unauth = await client.post(
                f"/api/v1/anomalies/{inv2['id']}/actions",
                json={"target_status": "approved", "expected_version": 1, "idempotency_key": "k-1"},
            )
            assert unauth.status_code == 401

            # 2. Abstained incident CANNOT be approved (409), CAN be dismissed (200)
            bad_abstain = await client.post(
                f"/api/v1/anomalies/{abstain['id']}/actions",
                headers={"X-Sandbox-Token": tok_a, "Idempotency-Key": "abstain-approve-1"},
                json={"target_status": "approved", "expected_version": abstain["version"]},
            )
            assert bad_abstain.status_code == 409

            ok_dismiss_abstain = await client.post(
                f"/api/v1/anomalies/{abstain['id']}/actions",
                headers={"X-Sandbox-Token": tok_a, "Idempotency-Key": "abstain-dismiss-1"},
                json={"target_status": "dismissed", "expected_version": abstain["version"]},
            )
            assert ok_dismiss_abstain.status_code == 200
            assert ok_dismiss_abstain.json()["anomaly"]["status"] == "dismissed"

            # 3. Visitor A approves base INV-2 -> CoW cloned, base & Visitor B remain untouched
            act_1 = await client.post(
                f"/api/v1/anomalies/{inv2['id']}/actions",
                headers={"X-Sandbox-Token": tok_a, "Idempotency-Key": "approve-inv2-key1"},
                json={"target_status": "approved", "expected_version": inv2["version"]},
            )
            assert act_1.status_code == 200, act_1.text
            body_1 = act_1.json()
            assert body_1["idempotent_replay"] is False
            assert body_1["cloned_from_base_id"] == inv2["id"]
            clone_id = body_1["anomaly"]["id"]
            assert clone_id != inv2["id"]
            assert body_1["anomaly"]["status"] == "approved"
            assert body_1["anomaly"]["version"] == 2
            assert len(body_1["outbox_job_ids"]) == 1

            # Visitor B & anonymous still see untouched base INV-2 (status='new', version=1)
            list_b = (
                await client.get("/api/v1/anomalies", headers={"X-Sandbox-Token": tok_b})
            ).json()["items"]
            inv2_b = next(a for a in list_b if a["incident_key"] == inv2["incident_key"])
            assert inv2_b["status"] == "new"
            assert inv2_b["version"] == 1
            assert inv2_b["sandbox_id"] is None

            # Visitor A sees CoW-merged clone (status='approved', version=2)
            list_a = (
                await client.get("/api/v1/anomalies", headers={"X-Sandbox-Token": tok_a})
            ).json()["items"]
            inv2_a = next(a for a in list_a if a["incident_key"] == inv2["incident_key"])
            assert inv2_a["id"] == clone_id
            assert inv2_a["status"] == "approved"
            assert inv2_a["version"] == 2

            # Anti-IDOR: Visitor B cannot mutate Visitor A's sandbox clone
            idor = await client.post(
                f"/api/v1/anomalies/{clone_id}/actions",
                headers={"X-Sandbox-Token": tok_b, "Idempotency-Key": "idor-try-1"},
                json={"target_status": "resolved", "expected_version": 2},
            )
            assert idor.status_code == 404

            # 4. Idempotent replay with same Idempotency-Key creates 0 duplicate audit/outbox rows
            replay = await client.post(
                f"/api/v1/anomalies/{inv2['id']}/actions",
                headers={"X-Sandbox-Token": tok_a, "Idempotency-Key": "approve-inv2-key1"},
                json={"target_status": "approved", "expected_version": inv2["version"]},
            )
            assert replay.status_code == 200
            assert replay.json()["idempotent_replay"] is True
            assert replay.json()["audit_entry"]["id"] == body_1["audit_entry"]["id"]

            async with app.state.session_factory() as check_sess:
                audit_rows = (
                    (
                        await check_sess.execute(
                            select(AnomalyAuditLog)
                            .where(AnomalyAuditLog.anomaly_id == uuid.UUID(clone_id))
                            .order_by(AnomalyAuditLog.created_at.asc(), AnomalyAuditLog.id.asc())
                        )
                    )
                    .scalars()
                    .all()
                )
                # Inherited base registration entry (None -> new) + HITL approval (new -> approved)
                assert len(audit_rows) == 2
                assert audit_rows[0].from_status is None
                assert audit_rows[0].to_status == "new"
                assert audit_rows[1].from_status == "new"
                assert audit_rows[1].to_status == "approved"

            # 5. Concurrent version race (2 distinct Idempotency-Keys targeting version=2)
            r1, r2 = await asyncio.gather(
                client.post(
                    f"/api/v1/anomalies/{clone_id}/actions",
                    headers={"X-Sandbox-Token": tok_a, "Idempotency-Key": "race-resolve-1"},
                    json={"target_status": "resolved", "expected_version": 2},
                ),
                client.post(
                    f"/api/v1/anomalies/{clone_id}/actions",
                    headers={"X-Sandbox-Token": tok_a, "Idempotency-Key": "race-resolve-2"},
                    json={"target_status": "resolved", "expected_version": 2},
                ),
            )
            codes = sorted([r1.status_code, r2.status_code])
            assert codes == [200, 409]
        finally:
            await _cleanup_sandboxes(app.state.session_factory, created_sandboxes)


async def test_live_two_concurrent_workers_skip_locked_and_lease_recovery() -> None:
    await _ensure_migrated_and_seeded()
    cfg = Settings(app_env="test", worker_lease_seconds=30)
    engine = build_async_engine(cfg)
    factory = build_session_factory(engine)
    sbx_id = uuid.uuid4()
    now = datetime.now(UTC)

    try:
        async with factory() as sess:
            sbx = Sandbox(
                id=sbx_id,
                token_hash=uuid.uuid4().hex + uuid.uuid4().hex,
                client_ip_hash=uuid.uuid4().hex + uuid.uuid4().hex,
                status="active",
                expires_at=now + timedelta(hours=1),
            )
            sess.add(sbx)
            await sess.flush()
            for idx in range(10):
                sess.add(
                    OutboxJob(
                        id=uuid.uuid4(),
                        sandbox_id=sbx_id,
                        job_type=OutboxJobType.WEBHOOK_DELIVER.value,
                        idempotency_key=f"skip-locked-test-{sbx_id.hex}-{idx}",
                        payload_json={
                            "target_mode": WebhookTargetMode.INSPECTOR_SINK.value,
                            "event_type": "test.concurrent",
                        },
                        status=OutboxStatus.PENDING.value,
                        attempts=0,
                        max_attempts=3,
                        next_run_at=now - timedelta(seconds=1),
                    )
                )
            # Also seed 1 stuck processing job whose lease expired 120s ago
            stuck_id = uuid.uuid4()
            sess.add(
                OutboxJob(
                    id=stuck_id,
                    sandbox_id=sbx_id,
                    job_type=OutboxJobType.WEBHOOK_DELIVER.value,
                    idempotency_key=f"stale-lease-{sbx_id.hex}",
                    payload_json={
                        "target_mode": WebhookTargetMode.INSPECTOR_SINK.value,
                        "event_type": "test.lease",
                    },
                    status=OutboxStatus.PROCESSING.value,
                    attempts=1,
                    max_attempts=3,
                    locked_by="crashed-worker",
                    locked_at=now - timedelta(seconds=120),
                    next_run_at=now - timedelta(seconds=120),
                )
            )
            await sess.commit()

        executed_ids: list[uuid.UUID] = []

        async def _slow_handler(_sess: AsyncSession, job: OutboxJob, _cfg: Settings) -> None:
            executed_ids.append(job.id)
            await asyncio.sleep(0.03)

        worker_1 = OutboxWorker(
            factory,
            cfg,
            handlers={OutboxJobType.WEBHOOK_DELIVER.value: _slow_handler},
            worker_id="worker-1",
            batch_size=3,
        )
        worker_2 = OutboxWorker(
            factory,
            cfg,
            handlers={OutboxJobType.WEBHOOK_DELIVER.value: _slow_handler},
            worker_id="worker-2",
            batch_size=3,
        )

        # Drain all 11 jobs (10 pending + 1 recovered lease) with 2 concurrent workers
        for _ in range(5):
            await asyncio.gather(worker_1.run_once(), worker_2.run_once())

        # Zero double-processing: every job executed exactly once
        assert len(executed_ids) == 11
        assert len(set(executed_ids)) == 11
        assert stuck_id in executed_ids

        async with factory() as sess:
            statuses = (
                (await sess.execute(select(OutboxJob.status).where(OutboxJob.sandbox_id == sbx_id)))
                .scalars()
                .all()
            )
            assert statuses == [OutboxStatus.SUCCEEDED.value] * 11
    finally:
        await _cleanup_sandboxes(factory, [sbx_id])
        await engine.dispose()


async def test_live_webhook_fail_500_timeout_cb_isolation_dlq_replay_and_gc() -> None:
    await _ensure_migrated_and_seeded()
    cfg = Settings(
        app_env="test",
        worker_cb_failure_threshold=3,
        worker_cb_recovery_seconds=30,
    )
    app = create_app(cfg)
    created_sandboxes: list[str] = []

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        try:
            sbx_a = (
                await client.post("/api/v1/sandboxes", headers={"X-Forwarded-For": "203.0.113.21"})
            ).json()
            sbx_b = (
                await client.post("/api/v1/sandboxes", headers={"X-Forwarded-For": "203.0.113.22"})
            ).json()
            created_sandboxes.extend([sbx_a["sandbox_id"], sbx_b["sandbox_id"]])
            tok_a = sbx_a["sandbox_token"]
            tok_b = sbx_b["sandbox_token"]
            uuid_a = uuid.UUID(sbx_a["sandbox_id"])
            uuid_b = uuid.UUID(sbx_b["sandbox_id"])

            # 1. Sandbox A switches inspector to fail_500; Sandbox B stays normal
            mode_resp = await client.post(
                "/api/v1/webhooks/inspector/mode",
                headers={"X-Sandbox-Token": tok_a},
                json={"mode": "fail_500"},
            )
            assert mode_resp.status_code == 200
            assert mode_resp.json()["mode"] == "fail_500"

            # Enqueue 1 ping for A (max_attempts=4 for clean CB->HALF_OPEN->DLQ test) and 1 for B
            ping_a = (
                await client.post(
                    "/api/v1/webhooks/test-ping",
                    headers={"X-Sandbox-Token": tok_a},
                    json={"event_type": "demo.fail_test"},
                )
            ).json()
            job_a_id = uuid.UUID(ping_a["outbox_job_id"])
            async with app.state.session_factory() as sess:
                job_a = await sess.scalar(select(OutboxJob).where(OutboxJob.id == job_a_id))
                assert job_a is not None
                job_a.max_attempts = 4
                await sess.commit()

            await client.post(
                "/api/v1/webhooks/test-ping",
                headers={"X-Sandbox-Token": tok_b},
                json={"event_type": "demo.normal_b"},
            )

            worker = OutboxWorker(
                app.state.session_factory,
                cfg,
                handlers={OutboxJobType.WEBHOOK_DELIVER.value: deliver_webhook_job},
                worker_id="stage4-test-worker",
                base_backoff_seconds=2.0,
                use_jitter=False,
            )

            t0 = datetime.now(UTC)
            # Tick 1: B succeeds (200), A fails attempt 1 (HTTP 500)
            s1 = await worker.run_once(now=t0 + timedelta(seconds=1))
            assert s1.succeeded == 1
            assert s1.failed == 1

            # Tick 2 (after 2s backoff): A fails attempt 2
            s2 = await worker.run_once(now=t0 + timedelta(seconds=5))
            assert s2.failed == 1

            # Tick 3 (after 4s backoff): A fails attempt 3 -> CB for A trips OPEN!
            s3 = await worker.run_once(now=t0 + timedelta(seconds=12))
            assert s3.failed == 1

            # Verify CB A is OPEN, while Sandbox B can STILL deliver cleanly (per-sandbox isolation)
            async with app.state.session_factory() as sess:
                cb_a = await sess.scalar(
                    select(RuntimeCircuitBreaker).where(
                        RuntimeCircuitBreaker.target_key == inspector_cb_key(uuid_a)
                    )
                )
                assert cb_a is not None
                assert cb_a.state == CircuitBreakerState.OPEN.value

            # Enqueue second ping for B while A's CB is OPEN -> B still succeeds!
            await client.post(
                "/api/v1/webhooks/test-ping",
                headers={"X-Sandbox-Token": tok_b},
                json={"event_type": "demo.normal_b_while_a_open"},
            )
            # Advance past A's backoff (8s) but BEFORE CB cooldown (30s) -> A deferred, B delivered
            s4 = await worker.run_once(now=t0 + timedelta(seconds=25))
            assert s4.succeeded == 1
            assert s4.deferred_cb == 1

            # Switch A to timeout mode and advance past CB recovery cooldown (t0 + 50s):
            # HALF_OPEN probe fails attempt 4 -> max_attempts exhausted -> DLQ!
            await client.post(
                "/api/v1/webhooks/inspector/mode",
                headers={"X-Sandbox-Token": tok_a},
                json={"mode": "timeout"},
            )
            s5 = await worker.run_once(now=t0 + timedelta(seconds=50))
            assert s5.dlq == 1

            # Inspector API shows deliveries + 1 DLQ job for A
            insp_a = (
                await client.get("/api/v1/webhooks/inspector", headers={"X-Sandbox-Token": tok_a})
            ).json()
            assert len(insp_a["dlq_jobs"]) == 1
            assert insp_a["dlq_jobs"][0]["id"] == str(job_a_id)
            assert any(d["status"] == WebhookDeliveryStatus.DLQ.value for d in insp_a["deliveries"])

            # Runtime status shows Alembic 0003, worker heartbeat, outbox counts, and A's CB only
            rt_a = (
                await client.get("/api/v1/runtime/status", headers={"X-Sandbox-Token": tok_a})
            ).json()
            assert rt_a["alembic_revision"] == "0003_stage4_hitl_integrations"
            assert rt_a["worker_id"] == "stage4-test-worker"
            assert rt_a["outbox_counts"]["dlq"] >= 1
            cb_keys_a = {c["target_key"] for c in rt_a["circuit_breakers"]}
            assert inspector_cb_key(uuid_a) in cb_keys_a
            assert inspector_cb_key(uuid_b) not in cb_keys_a

            # Switch A back to normal, replay DLQ job -> succeeds and resets CB A to CLOSED
            await client.post(
                "/api/v1/webhooks/inspector/mode",
                headers={"X-Sandbox-Token": tok_a},
                json={"mode": "normal"},
            )
            rep = await client.post(
                f"/api/v1/webhooks/dlq/{job_a_id}/replay",
                headers={"X-Sandbox-Token": tok_a},
            )
            assert rep.status_code == 200
            assert rep.json()["status"] == "pending"

            s6 = await worker.run_once(now=t0 + timedelta(seconds=95))
            assert s6.succeeded == 1

            async with app.state.session_factory() as sess:
                cb_a_after = await sess.scalar(
                    select(RuntimeCircuitBreaker).where(
                        RuntimeCircuitBreaker.target_key == inspector_cb_key(uuid_a)
                    )
                )
                assert cb_a_after is not None
                assert cb_a_after.state == CircuitBreakerState.CLOSED.value

                # Verify TTL GC cascades per-sandbox CB row cleanly
                sbx_row = await sess.scalar(select(Sandbox).where(Sandbox.id == uuid_a))
                assert sbx_row is not None
                sbx_row.expires_at = t0 - timedelta(minutes=1)
                await sess.commit()

                purged = await purge_expired_sandboxes(sess, now=t0)
                await sess.commit()
                assert purged >= 1
                cb_gone = await sess.scalar(
                    select(RuntimeCircuitBreaker).where(
                        RuntimeCircuitBreaker.target_key == inspector_cb_key(uuid_a)
                    )
                )
                assert cb_gone is None
        finally:
            await _cleanup_sandboxes(app.state.session_factory, created_sandboxes)


async def test_live_ssrf_allowlisted_host_blocks_private_ips_redirects_and_signs_valid() -> None:
    await _ensure_migrated_and_seeded()
    cfg = Settings(
        app_env="test",
        webhook_hmac_secret=SecretStr("stage4-hmac-secret"),
        webhook_allowed_hosts="hooks.allowed.example",
    )
    engine = build_async_engine(cfg)
    factory = build_session_factory(engine)
    sbx_id = uuid.uuid4()
    now = datetime.now(UTC)

    try:
        async with factory() as sess:
            sess.add(
                Sandbox(
                    id=sbx_id,
                    token_hash=uuid.uuid4().hex + uuid.uuid4().hex,
                    client_ip_hash=uuid.uuid4().hex + uuid.uuid4().hex,
                    status="active",
                    expires_at=now + timedelta(hours=1),
                )
            )
            await sess.flush()

            # 1. SSRF private IP via DNS + redirect + valid public delivery
            ssrf_job = OutboxJob(
                id=uuid.uuid4(),
                sandbox_id=sbx_id,
                job_type=OutboxJobType.WEBHOOK_DELIVER.value,
                idempotency_key=f"ssrf-meta-{sbx_id.hex}",
                payload_json={
                    "target_mode": WebhookTargetMode.ALLOWLISTED_HOST.value,
                    "destination": "https://hooks.allowed.example/hook",
                    "event_type": "anomaly.approved",
                },
                status=OutboxStatus.PENDING.value,
                max_attempts=5,
                next_run_at=now,
            )
            redir_job = OutboxJob(
                id=uuid.uuid4(),
                sandbox_id=sbx_id,
                job_type=OutboxJobType.WEBHOOK_DELIVER.value,
                idempotency_key=f"ssrf-redir-{sbx_id.hex}",
                payload_json={
                    "target_mode": WebhookTargetMode.ALLOWLISTED_HOST.value,
                    "destination": "https://hooks.allowed.example/redir",
                    "event_type": "anomaly.approved",
                },
                status=OutboxStatus.PENDING.value,
                max_attempts=5,
                next_run_at=now,
            )
            ok_job = OutboxJob(
                id=uuid.uuid4(),
                sandbox_id=sbx_id,
                job_type=OutboxJobType.WEBHOOK_DELIVER.value,
                idempotency_key=f"ssrf-ok-{sbx_id.hex}",
                payload_json={
                    "target_mode": WebhookTargetMode.ALLOWLISTED_HOST.value,
                    "destination": "https://hooks.allowed.example/ok",
                    "event_type": "anomaly.approved",
                },
                status=OutboxStatus.PENDING.value,
                max_attempts=5,
                next_run_at=now,
            )
            sess.add_all([ssrf_job, redir_job, ok_job])
            await sess.commit()

        # Metadata IP 169.254.169.254 -> immediately DLQ (NonRetryableJobError)
        async def _meta_handler(s: AsyncSession, j: OutboxJob, c: Settings) -> None:
            await deliver_webhook_job(s, j, c, resolver=lambda _h, _p: ["169.254.169.254"])

        captured_headers: dict[str, str] = {}
        captured_body = b""

        def _mock_transport(req: httpx.Request) -> httpx.Response:
            nonlocal captured_body
            if req.url.path == "/redir":
                return httpx.Response(302, headers={"Location": "http://127.0.0.1/admin"})
            captured_headers.update(dict(req.headers))
            captured_body = req.content
            return httpx.Response(200, text="accepted")

        async def _http_handler(s: AsyncSession, j: OutboxJob, c: Settings) -> None:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(_mock_transport), follow_redirects=False
            ) as client:
                await deliver_webhook_job(
                    s, j, c, http_client=client, resolver=lambda _h, _p: ["93.184.216.34"]
                )

        # Process ssrf_job with metadata DNS
        w_meta = OutboxWorker(
            factory, cfg, handlers={OutboxJobType.WEBHOOK_DELIVER.value: _meta_handler}
        )
        res_ssrf, _ = await w_meta.process_job(ssrf_job)
        assert res_ssrf == OutboxStatus.DLQ

        # Process redir_job and ok_job with public DNS + MockTransport
        w_http = OutboxWorker(
            factory, cfg, handlers={OutboxJobType.WEBHOOK_DELIVER.value: _http_handler}
        )
        res_redir, _ = await w_http.process_job(redir_job)
        assert res_redir == OutboxStatus.DLQ

        res_ok, _ = await w_http.process_job(ok_job)
        assert res_ok == OutboxStatus.SUCCEEDED
        assert verify_webhook_signature(
            secret="stage4-hmac-secret",
            timestamp=int(captured_headers[TIMESTAMP_HEADER.lower()]),
            body_bytes=captured_body,
            signature_header=captured_headers[SIGNATURE_HEADER.lower()],
        )
    finally:
        await _cleanup_sandboxes(factory, [sbx_id])
        await engine.dispose()


async def test_live_telegram_link_callback_pg_notify_sse_and_exports() -> None:
    await _ensure_migrated_and_seeded()
    cfg = Settings(
        app_env="test",
        telegram_bot_username="anomalydesk_test_bot",
        telegram_webhook_secret=SecretStr("tg-sec-live"),
    )
    app = create_app(cfg, enable_sse_listener=True)
    created_sandboxes: list[str] = []

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        try:
            # Give the background PG LISTEN connection a brief moment to subscribe
            await asyncio.sleep(0.15)

            sbx_a = (
                await client.post("/api/v1/sandboxes", headers={"X-Forwarded-For": "203.0.113.31"})
            ).json()
            sbx_b = (
                await client.post("/api/v1/sandboxes", headers={"X-Forwarded-For": "203.0.113.32"})
            ).json()
            created_sandboxes.extend([sbx_a["sandbox_id"], sbx_b["sandbox_id"]])
            tok_a = sbx_a["sandbox_token"]
            uuid_a = uuid.UUID(sbx_a["sandbox_id"])
            uuid_b = uuid.UUID(sbx_b["sandbox_id"])

            # Subscribe directly to live SseHub queues (fed by real PG LISTEN/NOTIFY!)
            q_a = app.state.sse_hub.subscribe(uuid_a)
            q_b = app.state.sse_hub.subscribe(uuid_b)

            base_list = (await client.get("/api/v1/anomalies")).json()["items"]
            inv2 = next(a for a in base_list if a["invariant_code"] == "INV-2")
            abstain = next(a for a in base_list if a["is_abstention"] is True)

            # 1. Telegram preview works in preview_only mode without bot token
            prev = (
                await client.get(
                    f"/api/v1/telegram/preview/{inv2['id']}",
                    headers={"X-Sandbox-Token": tok_a},
                )
            ).json()
            assert prev["mode"] == "preview_only"
            assert "0 write-токенов" in prev["blast_radius_notice_ru"]
            assert any(
                b["target_status"] == "approved" and not b["disabled"] for b in prev["buttons"]
            )

            # 2. Personal Telegram link + group chat rejection + private chat binding + callback
            async with app.state.session_factory() as sess:
                sbx_row = await sess.scalar(select(Sandbox).where(Sandbox.id == uuid_a))
                assert sbx_row is not None
                raw_link_tok = f"sbx_tg_{uuid.uuid4().hex[:16]}"
                sess.add(
                    SandboxTelegramLink(
                        sandbox_id=uuid_a,
                        link_token_hash=hash_link_token(raw_link_tok),
                        expires_at=sbx_row.expires_at,
                    )
                )
                await sess.commit()

                # Group chat MUST be rejected
                grp = await process_telegram_update(
                    sess,
                    update_payload={
                        "message": {
                            "text": f"/start {raw_link_tok}",
                            "chat": {"id": -100999, "type": "supergroup"},
                            "from": {"id": 555, "username": "alice"},
                        }
                    },
                    settings=cfg,
                )
                assert grp["reason"] == "group_chat_forbidden"

                # Private chat binds cleanly
                priv = await process_telegram_update(
                    sess,
                    update_payload={
                        "message": {
                            "text": f"/start {raw_link_tok}",
                            "chat": {"id": 777001, "type": "private"},
                            "from": {"id": 777001, "username": "alice"},
                        }
                    },
                    settings=cfg,
                )
                assert priv["handled"] == "linked"

                # Replaying the exact same /start token MUST fail (one-time deep-link token)
                replay = await process_telegram_update(
                    sess,
                    update_payload={
                        "message": {
                            "text": f"/start {raw_link_tok}",
                            "chat": {"id": 777002, "type": "private"},
                            "from": {"id": 777002, "username": "mallory"},
                        }
                    },
                    settings=cfg,
                )
                assert replay["handled"] == "rejected"
                assert replay["reason"] == "invalid_or_expired_token"

                # Inline callback on abstained incident -> conflict, NOT approved
                abstain_cb = encode_callback_data(
                    uuid.UUID(abstain["id"]),
                    int(abstain["version"]),
                    AnomalyStatus.APPROVED,
                )
                cb_abstain = await process_telegram_update(
                    sess,
                    update_payload={
                        "callback_query": {
                            "id": "cb-abstain-1",
                            "data": abstain_cb,
                            "from": {"id": 777001, "username": "alice"},
                            "message": {
                                "message_id": 10,
                                "chat": {"id": 777001, "type": "private"},
                            },
                        }
                    },
                    settings=cfg,
                )
                assert cb_abstain["handled"] == "callback_conflict"

            # Valid Telegram webhook callback via HTTP endpoint with secret header
            ok_cb_data = encode_callback_data(
                uuid.UUID(inv2["id"]),
                int(inv2["version"]),
                AnomalyStatus.APPROVED,
            )
            wh_resp = await client.post(
                "/api/v1/integrations/telegram/webhook",
                headers={"X-Telegram-Bot-Api-Secret-Token": "tg-sec-live"},
                json={
                    "callback_query": {
                        "id": "cb-ok-inv2",
                        "data": ok_cb_data,
                        "from": {"id": 777001, "username": "alice"},
                        "message": {"message_id": 11, "chat": {"id": 777001, "type": "private"}},
                    }
                },
            )
            assert wh_resp.status_code == 200
            assert wh_resp.json()["handled"] == "callback_applied"
            assert wh_resp.json()["status"] == "approved"
            clone_id = wh_resp.json()["anomaly_id"]

            # Verify live PG NOTIFY delivered event strictly to Sandbox A's SSE queue, NOT B!
            received_frames: list[str] = []
            for _ in range(2):
                frame = await asyncio.wait_for(q_a.get(), timeout=3.0)
                received_frames.append(frame)
            assert any("event: hitl.updated" in f and clone_id in f for f in received_frames)
            assert q_b.empty()

            app.state.sse_hub.unsubscribe(uuid_a, q_a)
            app.state.sse_hub.unsubscribe(uuid_b, q_b)

            # 3. Export routes: GET /anomalies/export (before {anomaly_id}!) + /{id}/export
            for fmt in ("csv", "xlsx", "md"):
                resp_list = await client.get(
                    f"/api/v1/anomalies/export?format={fmt}",
                    headers={"X-Sandbox-Token": tok_a},
                )
                assert resp_list.status_code == 200, f"list export {fmt} failed: {resp_list.text}"
                assert resp_list.headers["x-content-type-options"] == "nosniff"
                if fmt == "csv":
                    assert resp_list.content.startswith(b"\xef\xbb\xbf")
                elif fmt == "xlsx":
                    with zipfile.ZipFile(io.BytesIO(resp_list.content), "r") as zf:
                        for name in zf.namelist():
                            ET.fromstring(zf.read(name))

                resp_one = await client.get(
                    f"/api/v1/anomalies/{clone_id}/export?format={fmt}",
                    headers={"X-Sandbox-Token": tok_a},
                )
                assert resp_one.status_code == 200
                if fmt == "md":
                    assert "FactLedger" in resp_one.content.decode("utf-8")

            # Anti-IDOR on sandbox clone export
            idor_exp = await client.get(
                f"/api/v1/anomalies/{clone_id}/export?format=md",
                headers={"X-Sandbox-Token": sbx_b["sandbox_token"]},
            )
            assert idor_exp.status_code == 404
        finally:
            await _cleanup_sandboxes(app.state.session_factory, created_sandboxes)
