"""Live PostgreSQL 16 integration tests for Stage 1 (CoW, Circuit Breaker, TTL GC, HITL lock)."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from backend.app.config import Settings
from backend.app.db import build_async_engine, build_session_factory
from backend.app.domain.enums import (
    ActorChannel,
    AnomalyKind,
    AnomalySeverity,
    AnomalyStatus,
    ChannelCode,
    IngestBatchStatus,
    OutboxStatus,
    ProposedAction,
    WebhookDeliveryStatus,
    WebhookTargetMode,
)
from backend.app.ingest.service import (
    confirm_quarantined_batch,
    ingest_sandbox_csv,
    reject_quarantined_batch,
)
from backend.app.models import (
    Anomaly,
    AnomalyAuditLog,
    Channel,
    DailyOps,
    IngestBatch,
    OutboxJob,
    Sandbox,
    SandboxOverride,
    Sku,
    WebhookDelivery,
)
from backend.app.sandbox.cow import fetch_effective_daily_ops
from backend.app.sandbox.gc import purge_expired_sandboxes
from backend.app.sandbox.manager import (
    SandboxExpiredError,
    SandboxQuotaError,
    create_sandbox,
    get_active_sandbox_by_token,
)
from backend.app.seed.rf_dataset import seed_database

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_LIVE_DB_TESTS") != "1",
    reason="Set RUN_LIVE_DB_TESTS=1 with running PostgreSQL 16 to run live integration tests.",
)


async def test_live_csv_ingest_idempotency_encodings_and_cow_isolation() -> None:
    cfg = Settings(app_env="test")
    engine = build_async_engine(cfg)
    session_factory = build_session_factory(engine)
    created_ids: list[uuid.UUID] = []

    try:
        async with session_factory() as session:
            await seed_database(session)
            wb = await session.scalar(select(Channel).where(Channel.code == "wb"))
            b2b = await session.scalar(select(Channel).where(Channel.code == "b2b_1c"))
            hd1 = await session.scalar(select(Sku).where(Sku.sku_code == "NT-HD-001"))
            kn5 = await session.scalar(select(Sku).where(Sku.sku_code == "NT-KN-005"))
            assert wb and b2b and hd1 and kn5

            sbx_a = await create_sandbox(session, client_ip="198.51.100.10", settings=cfg)
            sbx_b = await create_sandbox(session, client_ip="198.51.100.11", settings=cfg)
            created_ids.extend([sbx_a.sandbox.id, sbx_b.sandbox.id])
            await session.commit()

            # Verify token lookup works and does not store raw token
            resolved = await get_active_sandbox_by_token(session, raw_token=sbx_a.raw_token)
            assert resolved.id == sbx_a.sandbox.id
            assert resolved.token_hash != sbx_a.raw_token

            # Baseline row before any override
            base_before = await fetch_effective_daily_ops(
                session,
                None,
                start_date=date(2026, 12, 20),
                end_date=date(2026, 12, 20),
                channel_id=wb.id,
                sku_id=hd1.id,
            )
            koledino_m_before = next(
                r
                for r in base_before
                if r["size_code"] == "M" and r["warehouse_code"] == "koledino"
            )
            orig_orders = int(koledino_m_before["orders_count"])
            new_orders = orig_orders + 2  # Within +/-30% threshold -> accepted immediately

            # 1. UTF-8 BOM semicolon CSV with Russian decimal comma
            utf8_bom_csv = (
                "\ufeffop_date;sku_code;size_code;warehouse_code;orders_count;avg_price_rub\n"
                f"2026-12-20;NT-HD-001;M;koledino;{new_orders};3 410,00\n"
            ).encode()
            res1 = await ingest_sandbox_csv(
                session,
                sandbox_id=sbx_a.sandbox.id,
                channel_code=ChannelCode.WB,
                filename="wb_update.csv",
                raw_bytes=utf8_bom_csv,
                settings=cfg,
            )
            await session.commit()
            assert res1.is_duplicate is False
            assert res1.batch.status == IngestBatchStatus.ACCEPTED.value
            assert res1.batch.detected_encoding == "utf-8-sig"
            assert res1.batch.staged_rows is None
            assert res1.batch.accepted_rows == 1

            # 2. Idempotent re-upload of identical bytes returns same batch, zero duplicate rows
            res_dup = await ingest_sandbox_csv(
                session,
                sandbox_id=sbx_a.sandbox.id,
                channel_code=ChannelCode.WB,
                filename="wb_update_retry.csv",
                raw_bytes=utf8_bom_csv,
                settings=cfg,
            )
            assert res_dup.is_duplicate is True
            assert res_dup.batch.id == res1.batch.id

            # 3. cp1251 CSV with Russian headers on B2B-1C
            cp1251_csv = (
                "дата;артикул;размер;склад;заказы;цена;валюта;ндс\n"
                "22.12.2026;NT-KN-005;LOT;b2b_main_1c;23;1 980,00;RUB;20\n"
            ).encode("cp1251")
            res_cp = await ingest_sandbox_csv(
                session,
                sandbox_id=sbx_a.sandbox.id,
                channel_code=ChannelCode.B2B_1C,
                filename="1c_b2b_cp1251.csv",
                raw_bytes=cp1251_csv,
                settings=cfg,
            )
            await session.commit()
            assert res_cp.batch.detected_encoding == "cp1251"
            assert res_cp.batch.status == IngestBatchStatus.ACCEPTED.value

            # 4. CoW Isolation check: Sandbox A sees override; Base and Sandbox B untouched!
            eff_a = await fetch_effective_daily_ops(
                session,
                sbx_a.sandbox.id,
                start_date=date(2026, 12, 20),
                end_date=date(2026, 12, 20),
                channel_id=wb.id,
                sku_id=hd1.id,
            )
            eff_b = await fetch_effective_daily_ops(
                session,
                sbx_b.sandbox.id,
                start_date=date(2026, 12, 20),
                end_date=date(2026, 12, 20),
                channel_id=wb.id,
                sku_id=hd1.id,
            )
            eff_base = await fetch_effective_daily_ops(
                session,
                None,
                start_date=date(2026, 12, 20),
                end_date=date(2026, 12, 20),
                channel_id=wb.id,
                sku_id=hd1.id,
            )

            row_a = next(
                r for r in eff_a if r["size_code"] == "M" and r["warehouse_code"] == "koledino"
            )
            row_b = next(
                r for r in eff_b if r["size_code"] == "M" and r["warehouse_code"] == "koledino"
            )
            row_base = next(
                r for r in eff_base if r["size_code"] == "M" and r["warehouse_code"] == "koledino"
            )

            assert row_a["orders_count"] == new_orders
            assert row_a["avg_price_rub"] == Decimal("3410.00")
            assert row_a["is_overridden"] is True
            assert row_b["orders_count"] == orig_orders
            assert row_b["is_overridden"] is False
            assert row_base["orders_count"] == orig_orders

            # 5. CoW delete tombstone hides row only inside Sandbox A
            delete_csv = (
                b"op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub,override_op\n"
                b"2026-12-20,NT-HD-001,S,koledino,0,0,delete\n"
            )
            res_del = await ingest_sandbox_csv(
                session,
                sandbox_id=sbx_a.sandbox.id,
                channel_code=ChannelCode.WB,
                filename="delete_row.csv",
                raw_bytes=delete_csv,
                settings=cfg,
            )
            await session.commit()
            assert res_del.batch.status == IngestBatchStatus.ACCEPTED.value

            eff_a_after_del = await fetch_effective_daily_ops(
                session,
                sbx_a.sandbox.id,
                start_date=date(2026, 12, 20),
                end_date=date(2026, 12, 20),
                channel_id=wb.id,
                sku_id=hd1.id,
            )
            eff_base_after_del = await fetch_effective_daily_ops(
                session,
                None,
                start_date=date(2026, 12, 20),
                end_date=date(2026, 12, 20),
                channel_id=wb.id,
                sku_id=hd1.id,
            )
            assert not any(
                r["size_code"] == "S" and r["warehouse_code"] == "koledino" for r in eff_a_after_del
            )
            assert any(
                r["size_code"] == "S" and r["warehouse_code"] == "koledino"
                for r in eff_base_after_del
            )
    finally:
        if created_ids:
            async with session_factory() as cleanup:
                await cleanup.execute(delete(Sandbox).where(Sandbox.id.in_(created_ids)))
                await cleanup.commit()
        await engine.dispose()


async def test_live_circuit_breaker_hard_blocked_and_soft_quarantine_staged_rows() -> None:
    cfg = Settings(app_env="test")
    engine = build_async_engine(cfg)
    session_factory = build_session_factory(engine)
    created_ids: list[uuid.UUID] = []

    try:
        async with session_factory() as session:
            await seed_database(session)
            wb = await session.scalar(select(Channel).where(Channel.code == "wb"))
            hd1 = await session.scalar(select(Sku).where(Sku.sku_code == "NT-HD-001"))
            assert wb and hd1

            sbx = await create_sandbox(session, client_ip="198.51.100.20", settings=cfg)
            created_ids.append(sbx.sandbox.id)
            await session.commit()

            # 1. Hard-blocked CSV (price below COGS) writes 0 overrides and NULL staged_rows
            bad_csv = (
                b"op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub\n"
                b"2026-12-26,NT-KN-005,LOT,b2b_main_1c,20,1190.00\n"
            )
            hard_res = await ingest_sandbox_csv(
                session,
                sandbox_id=sbx.sandbox.id,
                channel_code=ChannelCode.B2B_1C,
                filename="bad_1c_price.csv",
                raw_bytes=bad_csv,
                settings=cfg,
            )
            await session.commit()
            assert hard_res.batch.status == IngestBatchStatus.HARD_BLOCKED.value
            assert hard_res.batch.staged_rows is None
            assert hard_res.batch.accepted_rows == 0
            assert any(r["rule_code"] == "PRICE_BELOW_COGS" for r in hard_res.batch.breaker_reasons)

            ov_count = await session.scalar(
                select(func.count())
                .select_from(SandboxOverride)
                .where(SandboxOverride.sandbox_id == sbx.sandbox.id)
            )
            assert ov_count == 0

            # 2. Soft-quarantine CSV on Black Friday (2026-11-27, +90% orders jump)
            bf_csv = (
                b"op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub\n"
                b"2026-11-27,NT-HD-001,M,koledino,75,3106.00\n"
            )
            soft_res = await ingest_sandbox_csv(
                session,
                sandbox_id=sbx.sandbox.id,
                channel_code=ChannelCode.WB,
                filename="bf_surge.csv",
                raw_bytes=bf_csv,
                settings=cfg,
            )
            await session.commit()
            assert soft_res.batch.status == IngestBatchStatus.SOFT_QUARANTINE.value
            assert soft_res.batch.promo_context == "black_friday"
            assert soft_res.batch.staged_rows is not None
            assert len(soft_res.batch.staged_rows) == 1

            # Confirm merges staged_rows -> sandbox_overrides AND clears staged_rows to NULL
            confirmed = await confirm_quarantined_batch(
                session, batch_id=soft_res.batch.id, actor="ops_lead"
            )
            await session.commit()
            assert confirmed.status == IngestBatchStatus.CONFIRMED.value
            assert confirmed.staged_rows is None
            assert confirmed.accepted_rows == 1
            assert confirmed.confirmed_by == "ops_lead"

            eff_bf = await fetch_effective_daily_ops(
                session,
                sbx.sandbox.id,
                start_date=date(2026, 11, 27),
                end_date=date(2026, 11, 27),
                channel_id=wb.id,
                sku_id=hd1.id,
            )
            bf_row = next(
                r for r in eff_bf if r["size_code"] == "M" and r["warehouse_code"] == "koledino"
            )
            assert bf_row["orders_count"] == 75
            assert bf_row["is_overridden"] is True

            # 3. Soft-quarantine reject clears staged_rows to NULL without merging
            nov11_csv = (
                b"op_date,sku_code,size_code,warehouse_code,orders_count,avg_price_rub\n"
                b"2026-11-11,NT-HD-001,L,koledino,80,3106.00\n"
            )
            soft2 = await ingest_sandbox_csv(
                session,
                sandbox_id=sbx.sandbox.id,
                channel_code=ChannelCode.WB,
                filename="nov11_surge.csv",
                raw_bytes=nov11_csv,
                settings=cfg,
            )
            await session.commit()
            assert soft2.batch.status == IngestBatchStatus.SOFT_QUARANTINE.value
            assert soft2.batch.promo_context == "nov_11"
            assert soft2.batch.staged_rows is not None

            rejected = await reject_quarantined_batch(
                session, batch_id=soft2.batch.id, actor="ops_lead"
            )
            await session.commit()
            assert rejected.status == IngestBatchStatus.REJECTED.value
            assert rejected.staged_rows is None
            assert rejected.accepted_rows == 0
    finally:
        if created_ids:
            async with session_factory() as cleanup:
                await cleanup.execute(delete(Sandbox).where(Sandbox.id.in_(created_ids)))
                await cleanup.commit()
        await engine.dispose()


async def test_live_sandbox_quotas_and_ttl_gc_cascades_all_child_tables() -> None:
    cfg = Settings(
        app_env="test", sandbox_max_per_ip=1, sandbox_max_active=2, sandbox_ttl_minutes=15
    )
    engine = build_async_engine(cfg)
    session_factory = build_session_factory(engine)
    created_ids: list[uuid.UUID] = []
    now = datetime.now(UTC)

    try:
        async with session_factory() as session:
            await seed_database(session)
            wb = await session.scalar(select(Channel).where(Channel.code == "wb"))
            hd1 = await session.scalar(select(Sku).where(Sku.sku_code == "NT-HD-001"))
            assert wb and hd1

            sbx1 = await create_sandbox(session, client_ip="198.51.100.30", settings=cfg, now=now)
            created_ids.append(sbx1.sandbox.id)

            # Per-IP quota (configured max=1 active per IP)
            with pytest.raises(SandboxQuotaError, match="client IP"):
                await create_sandbox(session, client_ip="198.51.100.30", settings=cfg, now=now)

            sbx2 = await create_sandbox(session, client_ip="198.51.100.31", settings=cfg, now=now)
            created_ids.append(sbx2.sandbox.id)

            # Global active sandbox quota (configured max=2)
            with pytest.raises(SandboxQuotaError, match="Global active sandbox quota"):
                await create_sandbox(session, client_ip="198.51.100.32", settings=cfg, now=now)

            # Populate all 5 sandbox-cascaded child tables on sbx1
            sbx_id = sbx1.sandbox.id
            batch = IngestBatch(
                id=uuid.uuid4(),
                sandbox_id=sbx_id,
                channel_code="wb",
                filename="gc_test.csv",
                detected_encoding="utf-8",
                file_sha256="a" * 64,
                row_count=1,
                accepted_rows=1,
                rejected_rows=0,
                status=IngestBatchStatus.ACCEPTED.value,
                breaker_reasons=[],
            )
            session.add(batch)
            await session.flush()

            session.add(
                SandboxOverride(
                    sandbox_id=sbx_id,
                    op_date=date(2026, 12, 20),
                    channel_id=wb.id,
                    sku_id=hd1.id,
                    size_code="M",
                    warehouse_code="koledino",
                    batch_id=batch.id,
                    override_op="upsert",
                    orders_count=30,
                )
            )
            sbx_anom = Anomaly(
                id=uuid.uuid4(),
                sandbox_id=sbx_id,
                incident_key="sbx:gc_test:1",
                title_ru="Тестовый инцидент песочницы",
                anomaly_kind=AnomalyKind.MAD_OUTLIER.value,
                severity=AnomalySeverity.MEDIUM.value,
                status=AnomalyStatus.NEW.value,
                proposed_action=ProposedAction.PAUSE_ADS_OR_CAP_BID.value,
                channel_id=wb.id,
                sku_id=hd1.id,
                period_start=date(2026, 12, 18),
                period_end=date(2026, 12, 20),
                estimated_impact_rub=Decimal("-12500.00"),
                fact_ledger_json={"F1": {"value": "-12500.00", "unit": "RUB"}},
                version=1,
            )
            session.add(sbx_anom)
            await session.flush()

            session.add(
                AnomalyAuditLog(
                    anomaly_id=sbx_anom.id,
                    from_status=None,
                    to_status=AnomalyStatus.NEW.value,
                    actor="gc_test",
                    actor_channel=ActorChannel.SYSTEM.value,
                )
            )
            outbox = OutboxJob(
                id=uuid.uuid4(),
                sandbox_id=sbx_id,
                job_type="webhook_dispatch",
                idempotency_key=f"gc-test:{sbx_id}",
                payload_json={"anomaly_id": str(sbx_anom.id)},
                status=OutboxStatus.PENDING.value,
            )
            session.add(outbox)
            await session.flush()

            session.add(
                WebhookDelivery(
                    id=uuid.uuid4(),
                    sandbox_id=sbx_id,
                    outbox_job_id=outbox.id,
                    anomaly_id=sbx_anom.id,
                    target_mode=WebhookTargetMode.INSPECTOR_SINK.value,
                    destination="local://inspector",
                    event_type="anomaly.approved",
                    signature_hmac_sha256="0" * 64,
                    request_payload={"ok": True},
                    status=WebhookDeliveryStatus.PENDING.value,
                )
            )
            await session.commit()

            # Past TTL: token lookup fails with SandboxExpiredError and GC cascades everything
            past_ttl = now + timedelta(minutes=20)
            with pytest.raises(SandboxExpiredError):
                await get_active_sandbox_by_token(session, raw_token=sbx1.raw_token, now=past_ttl)

            purged = await purge_expired_sandboxes(session, now=past_ttl)
            await session.commit()
            assert purged == 2

            for model in (SandboxOverride, IngestBatch, Anomaly, OutboxJob, WebhookDelivery):
                remaining = await session.scalar(
                    select(func.count()).select_from(model).where(model.sandbox_id == sbx_id)
                )
                assert remaining == 0

            audit_remaining = await session.scalar(
                select(func.count())
                .select_from(AnomalyAuditLog)
                .where(AnomalyAuditLog.anomaly_id == sbx_anom.id)
            )
            assert audit_remaining == 0

            # Base 90-day rows must remain untouched
            base_daily = await session.scalar(select(func.count()).select_from(DailyOps))
            base_anoms = await session.scalar(
                select(func.count()).select_from(Anomaly).where(Anomaly.sandbox_id.is_(None))
            )
            assert base_daily == 2700
            assert base_anoms == 6
    finally:
        if created_ids:
            async with session_factory() as cleanup:
                await cleanup.execute(delete(Sandbox).where(Sandbox.id.in_(created_ids)))
                await cleanup.commit()
        await engine.dispose()


async def test_live_anomaly_hitl_status_check_and_optimistic_lock_version() -> None:
    cfg = Settings(app_env="test")
    engine = build_async_engine(cfg)
    session_factory = build_session_factory(engine)
    sbx_id: uuid.UUID | None = None

    try:
        async with session_factory() as session:
            await seed_database(session)
            wb = await session.scalar(select(Channel).where(Channel.code == "wb"))
            hd1 = await session.scalar(select(Sku).where(Sku.sku_code == "NT-HD-001"))
            assert wb and hd1
            wb_id = wb.id
            hd1_id = hd1.id

            sbx = await create_sandbox(session, client_ip="198.51.100.40", settings=cfg)
            sbx_id = sbx.sandbox.id
            await session.commit()

            # 1. Invalid non-canonical status ('open') rejected by PostgreSQL CHECK constraint
            invalid = Anomaly(
                id=uuid.uuid4(),
                sandbox_id=sbx_id,
                incident_key="sbx:invalid_status",
                title_ru="Недопустимый статус",
                anomaly_kind=AnomalyKind.MAD_OUTLIER.value,
                severity=AnomalySeverity.MEDIUM.value,
                status="open",
                channel_id=wb_id,
                sku_id=hd1_id,
                period_start=date(2026, 12, 20),
                period_end=date(2026, 12, 21),
                version=1,
            )
            session.add(invalid)
            with pytest.raises(IntegrityError):
                await session.commit()
            await session.rollback()

            # 2. Optimistic locking with version column + fact_ledger_json persistence
            anom = Anomaly(
                id=uuid.uuid4(),
                sandbox_id=sbx_id,
                incident_key="sbx:optimistic_lock_test",
                title_ru="Проверка optimistic locking",
                anomaly_kind=AnomalyKind.PHANTOM_DIMENSIONS.value,
                severity=AnomalySeverity.CRITICAL.value,
                status=AnomalyStatus.NOTIFIED.value,
                proposed_action=ProposedAction.DRAFT_MP_DIMENSION_DISPUTE.value,
                channel_id=wb_id,
                sku_id=hd1_id,
                period_start=date(2026, 12, 18),
                period_end=date(2026, 12, 27),
                estimated_impact_rub=Decimal("-45000.00"),
                fact_ledger_json={"F1": {"raw": "8.500", "unit": "L"}},
                version=1,
            )
            session.add(anom)
            await session.commit()

            # First concurrent writer succeeds (version 1 -> 2)
            upd1 = await session.execute(
                update(Anomaly)
                .where(Anomaly.id == anom.id, Anomaly.version == 1)
                .values(status=AnomalyStatus.APPROVED.value, version=Anomaly.version + 1)
                .returning(Anomaly.version)
            )
            assert upd1.scalar_one_or_none() == 2
            await session.commit()

            # Second stale writer with version=1 hits 0 rows (conflict detected cleanly)
            upd2 = await session.execute(
                update(Anomaly)
                .where(Anomaly.id == anom.id, Anomaly.version == 1)
                .values(status=AnomalyStatus.DISMISSED.value, version=Anomaly.version + 1)
                .returning(Anomaly.version)
            )
            assert upd2.scalar_one_or_none() is None

            reloaded = await session.get(Anomaly, anom.id)
            assert reloaded is not None
            assert reloaded.status == AnomalyStatus.APPROVED.value
            assert reloaded.version == 2
            assert reloaded.fact_ledger_json == {"F1": {"raw": "8.500", "unit": "L"}}
    finally:
        if sbx_id is not None:
            async with session_factory() as cleanup:
                await cleanup.execute(delete(Sandbox).where(Sandbox.id == sbx_id))
                await cleanup.commit()
        await engine.dispose()
