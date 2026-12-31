"""Live PostgreSQL 16 Stage 3 integration tests (0002 budget cap, Grounded AI, API, MCP RO)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import delete, select, text
from sqlalchemy.exc import DBAPIError

from backend.app.ai.budget import (
    IpHourlyRateLimiter,
    get_daily_spent_usd,
    reconcile_daily_budget,
    refund_daily_budget,
    reserve_daily_budget,
)
from backend.app.ai.client import OpenAICompatibleClient
from backend.app.ai.service import explain_anomaly, warm_base_ai_cache
from backend.app.ai.types import PROMPT_VERSION
from backend.app.analytics.scanner import run_analytics_scan
from backend.app.config import Settings
from backend.app.db import build_async_engine, build_session_factory
from backend.app.main import create_app
from backend.app.mcp.tools import McpToolExecutor, run_in_read_only_tx
from backend.app.models import Anomaly, LlmUsageDaily, Sandbox
from backend.app.seed.rf_dataset import seed_database

REPO_ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_LIVE_DB_TESTS") != "1",
    reason="Set RUN_LIVE_DB_TESTS=1 with running PostgreSQL 16 to run live Stage 3 tests.",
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


async def test_live_alembic_0002_roundtrip_and_check_clean() -> None:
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


async def test_live_atomic_daily_budget_cap_under_concurrency() -> None:
    await _ensure_migrated_and_seeded()
    engine = build_async_engine(Settings(app_env="test"))
    factory = build_session_factory(engine)
    test_date = date(2099, 1, 15)

    try:
        async with factory() as cleanup_sess:
            await cleanup_sess.execute(
                delete(LlmUsageDaily).where(LlmUsageDaily.usage_date == test_date)
            )
            await cleanup_sess.commit()

        # 8 concurrent workers each requesting $0.20 against a $0.50 daily cap -> at most 2 succeed
        async def _try_reserve() -> bool:
            async with factory() as sess:
                res = await reserve_daily_budget(
                    sess,
                    reserve_usd=Decimal("0.200000"),
                    daily_cap_usd=Decimal("0.500000"),
                    usage_date=test_date,
                )
                return res is not None

        results = await asyncio.gather(*[_try_reserve() for _ in range(8)])
        assert sum(results) == 2

        async with factory() as sess:
            spent = await get_daily_spent_usd(sess, usage_date=test_date)
            assert spent == Decimal("0.400000")

            # Reconcile first reservation from $0.20 down to actual $0.05
            after_rec = await reconcile_daily_budget(
                sess,
                usage_date=test_date,
                reserved_usd=Decimal("0.200000"),
                actual_usd=Decimal("0.050000"),
                input_tokens=1200,
                output_tokens=300,
            )
            assert after_rec == Decimal("0.250000")

            # Refund second reservation ($0.20)
            after_ref = await refund_daily_budget(
                sess,
                usage_date=test_date,
                reserved_usd=Decimal("0.200000"),
            )
            assert after_ref == Decimal("0.050000")

            # Cleanup isolated test date
            await sess.execute(delete(LlmUsageDaily).where(LlmUsageDaily.usage_date == test_date))
            await sess.commit()
    finally:
        await engine.dispose()


async def test_live_warm_cache_retry_fallback_prod_lock_and_rate_limit() -> None:
    await _ensure_migrated_and_seeded()
    cfg_disabled = Settings(app_env="test", llm_provider="disabled")
    engine = build_async_engine(cfg_disabled)
    factory = build_session_factory(engine)
    today_utc = datetime.now(UTC).date()

    try:
        async with factory() as session:
            # 1. Pre-warm all 6 base incidents ($0 deterministic, 0 spinners)
            summary = await warm_base_ai_cache(
                session, settings=cfg_disabled, use_llm=False, force_refresh=True
            )
            assert summary["warmed_count"] == 6
            assert all(item["verifier_passed"] is True for item in summary["incidents"])

            # Reset today's usage row for deterministic assertions below
            await session.execute(
                delete(LlmUsageDaily).where(LlmUsageDaily.usage_date == today_utc)
            )
            await session.commit()

            # 2. Production cache lock: force_refresh=True MUST NOT bypass valid base cache
            sw_anomaly = await session.scalar(
                select(Anomaly).where(
                    Anomaly.sandbox_id.is_(None),
                    Anomaly.invariant_code == "INV-4",
                )
            )
            assert sw_anomaly is not None
            assert sw_anomaly.fact_ledger_json is not None

            prod_cfg = Settings(
                app_env="production",
                llm_provider="deepseek",
                llm_api_key=SecretStr("sk-dummy"),
                webhook_hmac_secret=SecretStr("prod-test-hmac-secret-32-bytes!!"),
            )
            prod_res = await explain_anomaly(
                session,
                anomaly=sw_anomaly,
                evidence_dict=sw_anomaly.fact_ledger_json,
                settings=prod_cfg,
                use_llm=True,
                force_refresh=True,
                persist_cache=False,
            )
            assert prod_res["route"] == "cache_hit"
            assert prod_res["llm_usage"]["latency_ms"] == 0

            # 3. Live LLM mock: Attempt 1 leaks raw number -> Gate 1 REJECT -> Attempt 2 passes!
            call_counter = 0

            def _retry_transport(request: httpx.Request) -> httpx.Response:
                nonlocal call_counter
                call_counter += 1
                if call_counter == 1:
                    # Raw number leak -> Gate 1 REJECT
                    content = json.dumps(
                        {
                            "abstention": False,
                            "summary_template": "По NT-SW-002 убыток 184 210 ₽.",
                            "root_causes": [],
                            "proposed_action": "draft_price_stoplist_and_task",
                            "action_draft_ru": "Проверить партию NT-SW-002.",
                            "quotes_cited": [],
                        }
                    )
                else:
                    q1 = sw_anomaly.fact_ledger_json["quotes"][0]["exact_text_ru"]  # type: ignore[index]
                    content = json.dumps(
                        {
                            "abstention": False,
                            "summary_template": (
                                "По позиции NT-SW-002 подтверждено отклонение {{F1}} ({{Q1}})."
                            ),
                            "root_causes": [],
                            "proposed_action": "draft_price_stoplist_and_task",
                            "action_draft_ru": (
                                "Провести проверку размерной сетки NT-SW-002 ввиду {{F1}}."
                            ),
                            "quotes_cited": [
                                {"quote_id": "Q1", "exact_quote": q1[:36].strip()},
                            ],
                        }
                    )
                return httpx.Response(
                    200,
                    json={
                        "choices": [{"message": {"content": content}}],
                        "usage": {"prompt_tokens": 800, "completion_tokens": 250},
                    },
                )

            live_cfg = Settings(
                app_env="test",
                llm_provider="deepseek",
                llm_model="deepseek-chat",
                llm_api_key=SecretStr("sk-dummy"),
                llm_daily_budget_usd=Decimal("0.50"),
            )
            mock_client = OpenAICompatibleClient(
                live_cfg, transport=httpx.MockTransport(_retry_transport)
            )
            limiter = IpHourlyRateLimiter(max_requests=1, window_seconds=3600.0)

            res_live = await explain_anomaly(
                session,
                anomaly=sw_anomaly,
                evidence_dict=sw_anomaly.fact_ledger_json,
                settings=live_cfg,
                use_llm=True,
                force_refresh=True,
                client_ip_hash="ip_hash_1",
                ip_limiter=limiter,
                llm_client=mock_client,
                persist_cache=False,
            )
            assert call_counter == 2
            assert res_live["route"] == "llm_verified"
            assert res_live["ai_degraded"] is False
            assert res_live["verifier"]["passed"] is True
            assert res_live["verifier"]["attempt_count"] == 2
            assert Decimal(res_live["llm_usage"]["daily_spent_usd"]) > Decimal("0")

            # 4. Second live call from same IP hits per-IP rate limit -> soft deterministic fallback
            res_rl = await explain_anomaly(
                session,
                anomaly=sw_anomaly,
                evidence_dict=sw_anomaly.fact_ledger_json,
                settings=live_cfg,
                use_llm=True,
                force_refresh=True,
                client_ip_hash="ip_hash_1",
                ip_limiter=limiter,
                llm_client=mock_client,
                persist_cache=False,
            )
            assert res_rl["route"] == "deterministic_fallback"
            assert res_rl["ai_degraded"] is True
            assert res_rl["degraded_reason"] == "ip_rate_limited"
            assert res_rl["verifier"]["passed"] is True

            # Clean up today's test LLM usage row
            await session.execute(
                delete(LlmUsageDaily).where(LlmUsageDaily.usage_date == today_utc)
            )
            await session.commit()
    finally:
        await engine.dispose()


async def test_live_api_explain_idor_test_verifier_and_eval_report() -> None:
    await _ensure_migrated_and_seeded()
    app = create_app(Settings(app_env="test", llm_provider="disabled"))

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        # 1. List anomalies & verify base explain returns verified segments + cached_explanation
        anoms = (await client.get("/api/v1/anomalies")).json()["items"]
        assert len(anoms) >= 6
        dims_id = next(a["id"] for a in anoms if a["invariant_code"] == "INV-2")

        exp_resp = await client.post(f"/api/v1/anomalies/{dims_id}/explain", json={})
        assert exp_resp.status_code == 200
        exp_body = exp_resp.json()
        assert exp_body["verifier"]["passed"] is True
        assert exp_body["prompt_version"] == PROMPT_VERSION
        assert any(s["type"] == "fact_chip" for s in exp_body["rendered_segments"])

        # GET detail now serves cached_explanation read-only with 0 spinner
        detail_resp = await client.get(f"/api/v1/anomalies/{dims_id}")
        assert detail_resp.status_code == 200
        assert detail_resp.json()["cached_explanation"] is not None

        # 2. Live $0 Test Verifier against real seeded anomaly
        tv_bad = await client.post(
            "/api/v1/eval/test-verifier",
            json={"anomaly_id": dims_id, "preset": "raw_number_mutation"},
        )
        assert tv_bad.status_code == 200
        assert tv_bad.json()["evidence_source"] == "anomaly"
        assert tv_bad.json()["verifier"]["passed"] is False
        assert tv_bad.json()["fallback_preview"]["verifier"]["passed"] is True

        # 3. Anti-IDOR on sandbox anomaly /explain & /test-verifier (distinct client IPs for quota)
        sbx_a_resp = await client.post(
            "/api/v1/sandboxes", headers={"X-Forwarded-For": "203.0.113.201"}
        )
        assert sbx_a_resp.status_code == 201, sbx_a_resp.text
        sbx_a = sbx_a_resp.json()

        sbx_b_resp = await client.post(
            "/api/v1/sandboxes", headers={"X-Forwarded-For": "203.0.113.202"}
        )
        assert sbx_b_resp.status_code == 201, sbx_b_resp.text
        sbx_b = sbx_b_resp.json()
        sim = (
            await client.post(
                "/api/v1/sandboxes/simulate",
                headers={"X-Sandbox-Token": sbx_a["sandbox_token"]},
                json={"preset": "phantom_dims_spike"},
            )
        ).json()
        sbx_anom_id = sim["detected_anomalies"][0]["id"]

        # Owner succeeds
        ok_sbx = await client.post(
            f"/api/v1/anomalies/{sbx_anom_id}/explain",
            headers={"X-Sandbox-Token": sbx_a["sandbox_token"]},
            json={},
        )
        assert ok_sbx.status_code == 200

        # Foreign token & unauthenticated -> 404 anti-IDOR
        idor_b = await client.post(
            f"/api/v1/anomalies/{sbx_anom_id}/explain",
            headers={"X-Sandbox-Token": sbx_b["sandbox_token"]},
            json={},
        )
        assert idor_b.status_code == 404

        idor_anon = await client.post(f"/api/v1/anomalies/{sbx_anom_id}/explain", json={})
        assert idor_anon.status_code == 404

        idor_tv = await client.post(
            "/api/v1/eval/test-verifier",
            headers={"X-Sandbox-Token": sbx_b["sandbox_token"]},
            json={"anomaly_id": sbx_anom_id, "preset": "valid_grounded"},
        )
        assert idor_tv.status_code == 404

        # Clean up test sandboxes cleanly
        async with app.state.session_factory() as cleanup_sess:
            await cleanup_sess.execute(
                delete(Sandbox).where(Sandbox.id.in_([sbx_a["sandbox_id"], sbx_b["sandbox_id"]]))
            )
            await cleanup_sess.commit()

        # 4. GET /api/v1/eval/report reads real committed eval/latest_report.json
        rep = await client.get("/api/v1/eval/report")
        assert rep.status_code == 200
        rep_body = rep.json()
        assert rep_body["total_cases"] == 38
        assert rep_body["all_gates_passed"] is True


async def test_live_mcp_all_5_tools_and_postgres_read_only_tx_enforcement() -> None:
    await _ensure_migrated_and_seeded()
    cfg = Settings(app_env="test", llm_provider="disabled")
    engine = build_async_engine(cfg)
    factory = build_session_factory(engine)
    executor = McpToolExecutor(factory, cfg)

    try:
        # 1. Prove PostgreSQL itself rejects any write inside run_in_read_only_tx
        async def _illegal_write(sess: Any) -> int:
            await sess.execute(
                text(
                    "INSERT INTO llm_usage_daily (usage_date, request_count) "
                    "VALUES ('2099-12-31', 1)"
                )
            )
            return 1

        with pytest.raises(DBAPIError):
            await run_in_read_only_tx(factory, _illegal_write)

        # 2. Execute all 5 read-only MCP tools against live PG 16
        listed = await executor.execute("list_anomalies", {"limit": 3, "offset": 0})
        assert listed["read_only_tx"] is True
        assert len(listed["items"]) == 3
        assert listed["total"] >= 6
        first_id = listed["items"][0]["id"]

        ev_res = await executor.execute("get_incident_evidence", {"anomaly_id": first_id})
        assert ev_res["read_only_tx"] is True
        assert "untrusted_data_notice" in ev_res["evidence"]
        for q in ev_res["evidence"]["quotes"]:
            assert q["untrusted_text"] is True
            assert "nonce_wrapped_text" in q

        dec_res = await executor.execute(
            "decompose_metric",
            {
                "baseline_start": "2026-11-30",
                "baseline_end": "2026-12-13",
                "current_start": "2026-12-14",
                "current_end": "2026-12-27",
                "group_by": "channel",
            },
        )
        assert dec_res["read_only_tx"] is True
        assert dec_res["waterfall"]["reconciliation_residual_rub"] == "0.00"
        assert dec_res["shapley"]["reconciliation_residual_rub"] == "0.00"

        aud_res = await executor.execute("audit_period", {})
        assert aud_res["read_only_tx"] is True
        assert Decimal(aud_res["completeness_pct"]) > Decimal("0")

        exp_res = await executor.execute(
            "explain_incident", {"anomaly_id": first_id, "use_llm": False}
        )
        assert exp_res["read_only_tx"] is True
        assert exp_res["explanation"]["verifier"]["passed"] is True

        # 3. Live subprocess stdio JSON-RPC call hitting PostgreSQL 16
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "backend.app.mcp",
            cwd=REPO_ROOT,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        wire = (
            "\n".join(
                [
                    json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": 2,
                            "method": "tools/call",
                            "params": {"name": "list_anomalies", "arguments": {"limit": 2}},
                        }
                    ),
                ]
            )
            + "\n"
        ).encode("utf-8")
        out_b, err_b = await asyncio.wait_for(proc.communicate(wire), timeout=20.0)
        assert proc.returncode == 0, err_b.decode()
        resp_lines = [json.loads(ln) for ln in out_b.decode("utf-8").splitlines() if ln.strip()]
        assert len(resp_lines) == 2
        assert resp_lines[1]["result"]["isError"] is False
        assert len(resp_lines[1]["result"]["structuredContent"]["items"]) == 2
    finally:
        await engine.dispose()
