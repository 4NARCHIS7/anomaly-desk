"""Live PostgreSQL 16 integration tests for Stage 2 analytics engine & FastAPI REST API v1."""

from __future__ import annotations

import os
import uuid
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from backend.app.analytics.scanner import run_analytics_scan
from backend.app.config import Settings
from backend.app.db import build_async_engine, build_session_factory
from backend.app.main import create_app
from backend.app.models import Anomaly, IngestBatch, Sandbox
from backend.app.seed.rf_dataset import seed_database

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_LIVE_DB_TESTS") != "1",
    reason="Set RUN_LIVE_DB_TESTS=1 with running PostgreSQL 16 to run live integration tests.",
)


async def test_live_base_analytics_scan_enriches_all_6_incidents_idempotently() -> None:
    cfg = Settings(app_env="test")
    engine = build_async_engine(cfg)
    session_factory = build_session_factory(engine)

    try:
        async with session_factory() as session:
            await seed_database(session)
            s1 = await run_analytics_scan(session, sandbox_id=None, persist=True)
            await session.commit()

            hashes_first = {
                a.incident_key: a.evidence_hash
                for a in (
                    await session.execute(select(Anomaly).where(Anomaly.sandbox_id.is_(None)))
                )
                .scalars()
                .all()
            }
            s2 = await run_analytics_scan(session, sandbox_id=None, persist=True)
            await session.commit()

            base_anoms = (
                (await session.execute(select(Anomaly).where(Anomaly.sandbox_id.is_(None))))
                .scalars()
                .all()
            )

            assert s1.anomalies_enriched == 6
            assert s1.anomalies_created == 0
            assert s2.anomalies_enriched == 6
            assert s2.anomalies_created == 0
            assert len(base_anoms) == 6

            by_key = {a.incident_key: a for a in base_anoms}
            for key, anom in by_key.items():
                assert anom.fact_ledger_json is not None
                assert anom.evidence_hash is not None and len(anom.evidence_hash) == 64
                assert anom.evidence_hash == hashes_first[key]
                assert anom.version == 1

            # 1. Koledino phantom dims: 2.0L -> 8.5L (+325%) + exact waterfall balance
            kol_ledger = by_key["base:koledino_phantom_dims:2026-12-18"].fact_ledger_json
            assert kol_ledger is not None
            assert kol_ledger["waterfall"]["reconciliation_residual_rub"] == "0.00"
            assert kol_ledger["shapley"]["reconciliation_residual_rub"] == "0.00"
            assert any(
                f["metric"] == "measured_volume_l" and f["raw_value"] == "8.500"
                for f in kol_ledger["facts"]
            )
            assert any(e["event_type"] == "dimension_remeasure" for e in kol_ledger["ops_events"])

            # 2. Defective size L: buyout driver + Russian negative reviews in closed cohort window
            def_ledger = by_key["base:defective_size_l:2026-11-30"].fact_ledger_json
            assert def_ledger is not None
            assert def_ledger["shapley"]["dominant_driver"] == "buyout_rate"
            assert len(def_ledger["quotes"]) >= 5

            # 3. Ozon Khorugvino: negative net profit + exact 0.00 reconciliation
            oz_ledger = by_key["base:ozon_auto_promo_loc_drop:2026-12-16"].fact_ledger_json
            assert oz_ledger is not None
            assert Decimal(oz_ledger["waterfall"]["current_net_profit_rub"]) < Decimal("0.00")
            assert oz_ledger["waterfall"]["reconciliation_residual_rub"] == "0.00"

            # 6. Honest Abstention: open cohort lag, status=abstained, clean reviews
            abs_anom = by_key["base:cohort_lag_abstention:2026-12-14"]
            assert abs_anom.is_abstention is True
            assert abs_anom.status == "abstained"
            assert abs_anom.proposed_action == "insufficient_evidence"
            assert abs_anom.estimated_impact_rub is None
            assert abs_anom.fact_ledger_json is not None
            assert len(abs_anom.fact_ledger_json["quotes"]) >= 2
    finally:
        await engine.dispose()


async def test_live_api_overview_anomalies_decompose_and_audit() -> None:
    cfg = Settings(app_env="test")
    app = create_app(cfg)

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        # Ensure seeded & enriched
        async with app.state.session_factory() as session:
            await seed_database(session)
            await run_analytics_scan(session, sandbox_id=None, persist=True)
            await session.commit()

        # 1. GET /api/v1/overview (30-second facade with 4 classic P&L rows)
        ov_resp = await client.get("/api/v1/overview?days=30")
        assert ov_resp.status_code == 200
        ov = ov_resp.json()
        assert ov["is_sandbox"] is False
        assert ov["accounting_badge"] in {"estimated", "settled", "mixed"}
        assert len(ov["timeseries"]) == 30
        assert ov["active_anomalies_count"] == 5

        pnl = ov["pnl_summary"]
        assert [r["key"] for r in pnl["rows"]] == [
            "net_sales",
            "cogs",
            "channel_and_tax_costs",
            "net_profit",
        ]
        # Verify strict COGS vs channel_and_tax_costs separation & algebraic identity
        bd = pnl["cost_breakdown"]
        bd_sum = (
            Decimal(bd["logistics_rub"])
            + Decimal(bd["storage_rub"])
            + Decimal(bd["commission_rub"])
            + Decimal(bd["fines_rub"])
            + Decimal(bd["ad_spend_rub"])
            + Decimal(bd["tax_est_rub"])
        )
        assert bd_sum == Decimal(pnl["channel_and_tax_costs_rub"])
        assert Decimal(pnl["net_sales_rub"]) - Decimal(pnl["cogs_rub"]) - Decimal(
            pnl["channel_and_tax_costs_rub"]
        ) == Decimal(pnl["net_profit_rub"])
        assert pnl["rows"][2]["cost_breakdown"] == bd
        assert pnl["rows"][3]["margin_pct"] == pnl["net_margin_pct"]
        assert len(ov["top_bleeders"]) == 6

        # 2. GET /api/v1/anomalies + GET /api/v1/anomalies/{id}
        list_resp = await client.get("/api/v1/anomalies")
        assert list_resp.status_code == 200
        listed = list_resp.json()
        assert listed["total"] == 6

        no_abs_resp = await client.get("/api/v1/anomalies?include_abstentions=false")
        assert no_abs_resp.status_code == 200
        assert no_abs_resp.json()["total"] == 5

        koledino_item = next(
            it
            for it in listed["items"]
            if it["incident_key"] == "base:koledino_phantom_dims:2026-12-18"
        )
        detail_resp = await client.get(f"/api/v1/anomalies/{koledino_item['id']}")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert detail["has_fact_ledger"] is True
        assert detail["fact_ledger"]["evidence_hash"] == koledino_item["evidence_hash"]
        assert len(detail["fact_ledger"]["facts"]) >= 8
        assert detail["waterfall"]["reconciliation_residual_rub"] == "0.00"
        assert detail["shapley"]["reconciliation_residual_rub"] == "0.00"
        assert len(detail["ops_events"]) >= 1
        assert len(detail["audit_trail"]) >= 1

        # 3. POST /api/v1/analytics/decompose (Scenario #3 negative margin Ozon)
        dec_resp = await client.post(
            "/api/v1/analytics/decompose",
            json={
                "baseline_start": "2026-12-04",
                "baseline_end": "2026-12-15",
                "current_start": "2026-12-16",
                "current_end": "2026-12-27",
                "channel_code": "ozon",
                "sku_code": "NT-JK-003",
                "warehouse_code": "ozon_khorugvino",
                "group_by": "channel_sku_warehouse",
            },
        )
        assert dec_resp.status_code == 200
        dec = dec_resp.json()
        assert Decimal(dec["waterfall"]["baseline_net_profit_rub"]) > Decimal("0.00")
        assert Decimal(dec["waterfall"]["current_net_profit_rub"]) < Decimal("0.00")
        assert dec["waterfall"]["reconciliation_residual_rub"] == "0.00"
        assert dec["waterfall"]["slices_residual_rub"] == "0.00"
        assert dec["shapley"]["reconciliation_residual_rub"] == "0.00"

        # 4. GET /api/v1/analytics/audit (full 90-day window)
        aud_resp = await client.get(
            "/api/v1/analytics/audit?start_date=2026-09-29&end_date=2026-12-27"
        )
        assert aud_resp.status_code == 200
        aud = aud_resp.json()
        assert aud["expected_days"] == 90
        assert aud["present_days"] == 90
        assert aud["completeness_pct"] == "1.0000"
        assert aud["duplicate_grains"] == 0
        assert aud["open_cohorts"] > 0
        assert aud["negative_or_invalid_rows"] > 0  # B2B below-COGS rows flagged
        assert set(aud["promo_codes"]) == {"nov_11", "black_friday"}


async def test_live_api_sandbox_simulate_csv_quarantine_and_anti_idor() -> None:
    cfg = Settings(app_env="test")
    app = create_app(cfg)
    created_sandbox_ids: list[uuid.UUID] = []

    try:
        async with (
            app.router.lifespan_context(app),
            AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
        ):
            async with app.state.session_factory() as session:
                await seed_database(session)

            # 1. Default per-IP quota allows 3 active sandboxes per IP; 4th -> 429
            sbx_a_resp = await client.post(
                "/api/v1/sandboxes", headers={"X-Forwarded-For": "203.0.113.10"}
            )
            assert sbx_a_resp.status_code == 201
            sbx_a = sbx_a_resp.json()
            created_sandbox_ids.append(uuid.UUID(sbx_a["sandbox_id"]))
            token_a = sbx_a["sandbox_token"]

            for _ in range(cfg.sandbox_max_per_ip - 1):
                extra_resp = await client.post(
                    "/api/v1/sandboxes", headers={"X-Forwarded-For": "203.0.113.10"}
                )
                assert extra_resp.status_code == 201
                created_sandbox_ids.append(uuid.UUID(extra_resp.json()["sandbox_id"]))

            over_ip_resp = await client.post(
                "/api/v1/sandboxes", headers={"X-Forwarded-For": "203.0.113.10"}
            )
            assert over_ip_resp.status_code == 429

            sbx_b_resp = await client.post(
                "/api/v1/sandboxes", headers={"X-Forwarded-For": "203.0.113.11"}
            )
            assert sbx_b_resp.status_code == 201
            sbx_b = sbx_b_resp.json()
            created_sandbox_ids.append(uuid.UUID(sbx_b["sandbox_id"]))
            token_b = sbx_b["sandbox_token"]

            # 2. 1-click simulation on Sandbox A -> creates sandbox anomaly on kazan
            sim_resp = await client.post(
                "/api/v1/sandboxes/simulate",
                json={"preset": "phantom_dims_spike"},
                headers={"X-Sandbox-Token": token_a},
            )
            assert sim_resp.status_code == 200
            sim = sim_resp.json()
            assert sim["override_row_count"] > 0
            assert len(sim["detected_anomalies"]) == 1
            sim_anom = sim["detected_anomalies"][0]
            assert sim_anom["warehouse_code"] == "kazan"
            assert sim_anom["invariant_code"] == "INV-2"
            assert sim_anom["has_fact_ledger"] is True

            # Sandbox A sees 7 anomalies (6 base + 1 simulated); base & Sandbox B see only 6!
            list_a = (
                await client.get("/api/v1/anomalies", headers={"X-Sandbox-Token": token_a})
            ).json()
            list_b = (
                await client.get("/api/v1/anomalies", headers={"X-Sandbox-Token": token_b})
            ).json()
            list_base = (await client.get("/api/v1/anomalies")).json()
            assert list_a["total"] == 7
            assert list_b["total"] == 6
            assert list_base["total"] == 6

            # Overview reflects sandbox mode & override count
            ov_a = (
                await client.get("/api/v1/overview?days=14", headers={"X-Sandbox-Token": token_a})
            ).json()
            assert ov_a["is_sandbox"] is True
            assert ov_a["sandbox_override_count"] == sim["override_row_count"]

            # Anti-IDOR: Sandbox B & unauthenticated cannot access Sandbox A's anomaly detail
            assert (
                await client.get(
                    f"/api/v1/anomalies/{sim_anom['id']}", headers={"X-Sandbox-Token": token_a}
                )
            ).status_code == 200
            assert (
                await client.get(
                    f"/api/v1/anomalies/{sim_anom['id']}", headers={"X-Sandbox-Token": token_b}
                )
            ).status_code == 404
            assert (await client.get(f"/api/v1/anomalies/{sim_anom['id']}")).status_code == 404

            # 3. Streaming raw CSV uploads using downloaded sample presets
            # 3a. Hard-blocked below-COGS CSV
            hard_csv = (
                await client.get("/api/v1/sandboxes/sample-csv/broken_below_cogs_hard")
            ).content
            hard_up = await client.post(
                "/api/v1/sandboxes/csv?channel_code=b2b_1c&filename=bad.csv",
                content=hard_csv,
                headers={"Content-Type": "text/csv", "X-Sandbox-Token": token_a},
            )
            assert hard_up.status_code == 200
            assert hard_up.json()["status"] == "hard_blocked"
            assert any(
                r["rule_code"] == "PRICE_BELOW_COGS" for r in hard_up.json()["breaker_reasons"]
            )

            # 3b. cp1251 semicolon CSV -> accepted + idempotent duplicate on re-upload
            cp_csv = (await client.get("/api/v1/sandboxes/sample-csv/cp1251_semicolon")).content
            cp_up1 = await client.post(
                "/api/v1/sandboxes/csv?channel_code=wb&filename=wb_1251.csv",
                content=cp_csv,
                headers={"Content-Type": "text/csv", "X-Sandbox-Token": token_a},
            )
            assert cp_up1.status_code == 200
            assert cp_up1.json()["status"] == "accepted"
            assert cp_up1.json()["detected_encoding"] == "cp1251"
            assert cp_up1.json()["is_duplicate"] is False

            cp_up2 = await client.post(
                "/api/v1/sandboxes/csv?channel_code=wb&filename=wb_1251_retry.csv",
                content=cp_csv,
                headers={"Content-Type": "text/csv", "X-Sandbox-Token": token_a},
            )
            assert cp_up2.status_code == 200
            assert cp_up2.json()["is_duplicate"] is True
            assert cp_up2.json()["batch_id"] == cp_up1.json()["batch_id"]

            # 3c. Promo 11.11 soft_quarantine -> anti-IDOR block on B, confirm on A, 409 on replay
            soft_csv = (await client.get("/api/v1/sandboxes/sample-csv/promo_11_11_soft")).content
            soft_up = await client.post(
                "/api/v1/sandboxes/csv?channel_code=wb&filename=nov11.csv",
                content=soft_csv,
                headers={"Content-Type": "text/csv", "X-Sandbox-Token": token_a},
            )
            assert soft_up.status_code == 200
            soft_data = soft_up.json()
            assert soft_data["status"] == "soft_quarantine"
            assert soft_data["promo_context"] == "nov_11"
            batch_id = soft_data["batch_id"]

            # Sandbox B cannot confirm Sandbox A's batch (404 anti-IDOR)
            assert (
                await client.post(
                    f"/api/v1/sandboxes/batches/{batch_id}/confirm",
                    headers={"X-Sandbox-Token": token_b},
                )
            ).status_code == 404

            conf_resp = await client.post(
                f"/api/v1/sandboxes/batches/{batch_id}/confirm",
                json={"actor": "ops_lead"},
                headers={"X-Sandbox-Token": token_a},
            )
            assert conf_resp.status_code == 200
            assert conf_resp.json()["status"] == "confirmed"
            assert conf_resp.json()["accepted_rows"] == 1

            # Verify staged_rows cleared to NULL in PostgreSQL
            async with app.state.session_factory() as check_sess:
                db_batch = await check_sess.get(IngestBatch, uuid.UUID(batch_id))
                assert db_batch is not None
                assert db_batch.staged_rows is None

            # Confirming an already-confirmed batch returns 409 Conflict
            assert (
                await client.post(
                    f"/api/v1/sandboxes/batches/{batch_id}/confirm",
                    headers={"X-Sandbox-Token": token_a},
                )
            ).status_code == 409

            # 3d. Soft-quarantine reject flow on Sandbox B
            soft_b = await client.post(
                "/api/v1/sandboxes/csv?channel_code=wb&filename=nov11_b.csv",
                content=soft_csv,
                headers={"Content-Type": "text/csv", "X-Sandbox-Token": token_b},
            )
            assert soft_b.status_code == 200
            batch_b_id = soft_b.json()["batch_id"]

            rej_resp = await client.post(
                f"/api/v1/sandboxes/batches/{batch_b_id}/reject",
                json={"actor": "ops_reviewer"},
                headers={"X-Sandbox-Token": token_b},
            )
            assert rej_resp.status_code == 200
            assert rej_resp.json()["status"] == "rejected"
            assert rej_resp.json()["accepted_rows"] == 0
    finally:
        if created_sandbox_ids:
            engine = build_async_engine(cfg)
            session_factory = build_session_factory(engine)
            async with session_factory() as cleanup:
                await cleanup.execute(delete(Sandbox).where(Sandbox.id.in_(created_sandbox_ids)))
                await cleanup.commit()
            await engine.dispose()
