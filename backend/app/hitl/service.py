"""ACID HITL action service: CoW base cloning, version locking, idempotency, Outbox & NOTIFY."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.domain.enums import (
    ActorChannel,
    AnomalyStatus,
    OutboxJobType,
    OutboxStatus,
    ProposedAction,
    WebhookTargetMode,
)
from backend.app.hitl.state_machine import (
    HitlBadRequestError,
    HitlConflictError,
    HitlNotFoundError,
    validate_transition,
)
from backend.app.models import (
    Anomaly,
    AnomalyAuditLog,
    OutboxJob,
    Sandbox,
    SandboxTelegramLink,
)

EVENT_CHANNEL = "anomalydesk_events"
_MAX_NOTIFY_BYTES = 7500


@dataclass(frozen=True, slots=True)
class HitlActionResult:
    """Outcome of a single ACID HITL transition (fresh or idempotent replay)."""

    anomaly: Anomaly
    audit_log: AnomalyAuditLog
    outbox_job_ids: tuple[uuid.UUID, ...]
    idempotent_replay: bool
    cloned_from_base_id: uuid.UUID | None


def merge_cow_anomalies(
    rows: Sequence[Anomaly],
    *,
    sandbox_id: uuid.UUID | None,
) -> list[Anomaly]:
    """Merge base + sandbox anomalies by incident_key so sandbox clones shadow base rows."""
    if sandbox_id is None:
        return [r for r in rows if r.sandbox_id is None]

    by_key: dict[str, Anomaly] = {}
    for row in rows:
        if row.sandbox_id is None:
            if row.incident_key not in by_key:
                by_key[row.incident_key] = row
        elif row.sandbox_id == sandbox_id:
            # Sandbox row strictly overrides any base row sharing incident_key
            by_key[row.incident_key] = row
    return list(by_key.values())


async def emit_realtime_event(
    session: AsyncSession,
    *,
    sandbox_id: uuid.UUID | None,
    event_type: str,
    payload: dict[str, Any],
) -> None:
    """Publish a transactional PostgreSQL NOTIFY event (delivered strictly after COMMIT)."""
    envelope: dict[str, Any] = {
        "event": event_type,
        "sandbox_id": str(sandbox_id) if sandbox_id is not None else None,
        "ts": datetime.now(UTC).isoformat(),
        "data": payload,
    }
    raw = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    if len(raw.encode("utf-8")) > _MAX_NOTIFY_BYTES:
        slim = {
            "event": event_type,
            "sandbox_id": str(sandbox_id) if sandbox_id is not None else None,
            "ts": envelope["ts"],
            "data": {"truncated": True, "anomaly_id": payload.get("anomaly_id")},
        }
        raw = json.dumps(slim, ensure_ascii=False, separators=(",", ":"))
    await session.execute(
        text("SELECT pg_notify(:channel, :payload)"),
        {"channel": EVENT_CHANNEL, "payload": raw},
    )


async def _ensure_cow_sandbox_target(
    session: AsyncSession,
    *,
    source: Anomaly,
    sandbox: Sandbox,
    expected_version: int,
    now: datetime,
) -> tuple[Anomaly, uuid.UUID | None]:
    """Return a mutable sandbox-owned Anomaly row, CoW-cloning read-only base rows on demand."""
    if source.sandbox_id is not None:
        return source, None

    # Check if this visitor's sandbox already cloned this base incident_key
    existing = await session.scalar(
        select(Anomaly).where(
            Anomaly.sandbox_id == sandbox.id,
            Anomaly.incident_key == source.incident_key,
        )
    )
    if existing is not None:
        return existing, source.id

    # Guard against stale version BEFORE inserting a fresh clone
    if expected_version != source.version:
        raise HitlConflictError(
            f"Optimistic lock conflict: expected version {expected_version}, "
            f"actual version is {source.version}.",
            code="version_conflict",
        )

    clone_id = uuid.uuid4()
    clone_stmt = (
        pg_insert(Anomaly)
        .values(
            id=clone_id,
            sandbox_id=sandbox.id,
            incident_key=source.incident_key,
            title_ru=source.title_ru,
            anomaly_kind=source.anomaly_kind,
            invariant_code=source.invariant_code,
            severity=source.severity,
            status=source.status,
            proposed_action=source.proposed_action,
            channel_id=source.channel_id,
            sku_id=source.sku_id,
            size_code=source.size_code,
            warehouse_code=source.warehouse_code,
            period_start=source.period_start,
            period_end=source.period_end,
            estimated_impact_rub=source.estimated_impact_rub,
            is_abstention=source.is_abstention,
            evidence_hash=source.evidence_hash,
            fact_ledger_json=source.fact_ledger_json,
            ai_cache_payload=source.ai_cache_payload,
            version=source.version,
            created_at=source.created_at,
            updated_at=now,
        )
        .on_conflict_do_nothing(constraint="uq_anomalies_sandbox_incident_key")
        .returning(Anomaly.id)
    )
    inserted_id = await session.scalar(clone_stmt)
    if inserted_id is not None:
        cloned = await session.scalar(select(Anomaly).where(Anomaly.id == inserted_id))
        assert cloned is not None
        # Inherit the base incident's registration audit trail so clone history stays intact
        base_audits = (
            (
                await session.execute(
                    select(AnomalyAuditLog)
                    .where(AnomalyAuditLog.anomaly_id == source.id)
                    .order_by(AnomalyAuditLog.created_at.asc(), AnomalyAuditLog.id.asc())
                )
            )
            .scalars()
            .all()
        )
        for base_entry in base_audits:
            session.add(
                AnomalyAuditLog(
                    anomaly_id=cloned.id,
                    sandbox_id=sandbox.id,
                    idempotency_key=None,
                    from_status=base_entry.from_status,
                    to_status=base_entry.to_status,
                    action_enum=base_entry.action_enum,
                    actor=base_entry.actor,
                    actor_channel=base_entry.actor_channel,
                    reason=base_entry.reason,
                    metadata_json={
                        **(base_entry.metadata_json or {}),
                        "inherited_from_base_audit_id": base_entry.id,
                        "cloned_from_base_id": str(source.id),
                    },
                    created_at=base_entry.created_at,
                )
            )
        if base_audits:
            await session.flush()
        return cloned, source.id

    # Concurrent request beat us to cloning; reload the winning row for version check
    winner = await session.scalar(
        select(Anomaly).where(
            Anomaly.sandbox_id == sandbox.id,
            Anomaly.incident_key == source.incident_key,
        )
    )
    if winner is None:
        raise HitlConflictError("Concurrent CoW clone conflict; please retry.", code="race")
    return winner, source.id


async def apply_hitl_action(
    session: AsyncSession,
    *,
    anomaly_id: uuid.UUID,
    sandbox: Sandbox,
    target_status: AnomalyStatus,
    expected_version: int,
    idempotency_key: str,
    actor: str,
    actor_channel: ActorChannel,
    reason: str | None = None,
    requested_action: ProposedAction | None = None,
    webhook_target_mode: WebhookTargetMode = WebhookTargetMode.INSPECTOR_SINK,
    webhook_destination: str = "inspector://local-sink",
    telegram_message_id: int | None = None,
    now: datetime | None = None,
) -> HitlActionResult:
    """Execute one atomic HITL transition inside the caller's DB transaction.

    Guarantees:
    1. Per-sandbox idempotency via advisory xact lock + unique (sandbox_id, idempotency_key).
    2. Public demo isolation: base incidents (sandbox_id IS NULL) are CoW-cloned, never mutated.
    3. Canonical state machine + abstention protection -> HitlConflictError (409).
    4. Optimistic locking `WHERE id = :id AND version = :expected_version` -> 409 on race.
    5. Same ACID transaction writes anomaly update + AnomalyAuditLog + OutboxJob(s) + pg_notify.
    """
    clean_key = idempotency_key.strip()
    if len(clean_key) < 4 or len(clean_key) > 160:
        raise HitlBadRequestError("idempotency_key must be between 4 and 160 characters.")

    current_time = now or datetime.now(UTC)

    # Serialize concurrent identical double-clicks for the exact same (sandbox, idempotency_key)
    # without serializing distinct keys (which must race cleanly on optimistic version lock).
    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtext(f"hitl:{sandbox.id}:{clean_key}")))
    )

    # 1. Idempotency lookup (verify target/payload match; 409 Conflict on mismatch)
    existing_audit = await session.scalar(
        select(AnomalyAuditLog).where(
            AnomalyAuditLog.sandbox_id == sandbox.id,
            AnomalyAuditLog.idempotency_key == clean_key,
        )
    )
    if existing_audit is not None:
        existing_anomaly = await session.scalar(
            select(Anomaly).where(Anomaly.id == existing_audit.anomaly_id)
        )
        if existing_anomaly is None:
            raise HitlNotFoundError()
        meta = existing_audit.metadata_json or {}
        raw_jobs = meta.get("outbox_job_ids") or []
        job_ids = tuple(uuid.UUID(str(jid)) for jid in raw_jobs)
        cloned_raw = meta.get("cloned_from_base_id")
        cloned_id = uuid.UUID(str(cloned_raw)) if cloned_raw else None

        allowed_targets = {existing_audit.anomaly_id}
        if cloned_id is not None:
            allowed_targets.add(cloned_id)
        prev_ver = meta.get("previous_version")
        action_matches = (
            requested_action is None or existing_audit.action_enum == requested_action.value
        )
        if (
            anomaly_id not in allowed_targets
            or existing_audit.to_status != target_status.value
            or prev_ver != expected_version
            or not action_matches
        ):
            raise HitlConflictError(
                "Idempotency-Key уже использован для другого инцидента или параметров перехода.",
                code="idempotency_conflict",
            )

        return HitlActionResult(
            anomaly=existing_anomaly,
            audit_log=existing_audit,
            outbox_job_ids=job_ids,
            idempotent_replay=True,
            cloned_from_base_id=cloned_id,
        )

    # 2. Load target incident & enforce anti-IDOR boundary
    source = await session.scalar(select(Anomaly).where(Anomaly.id == anomaly_id))
    if source is None:
        raise HitlNotFoundError()
    if source.sandbox_id is not None and source.sandbox_id != sandbox.id:
        raise HitlNotFoundError()

    # 3. CoW clone if targeting an immutable base incident
    target, cloned_from_base_id = await _ensure_cow_sandbox_target(
        session,
        source=source,
        sandbox=sandbox,
        expected_version=expected_version,
        now=current_time,
    )

    # 4. Validate state machine & bounded blast-radius action enum
    current_status = AnomalyStatus(target.status)
    effective_action = validate_transition(
        current_status=current_status,
        target_status=target_status,
        is_abstention=target.is_abstention,
        incident_proposed_action=target.proposed_action,
        requested_action=requested_action,
    )

    # 5. Conditional optimistic-lock UPDATE (single atomic SQL statement)
    upd_stmt = (
        update(Anomaly)
        .where(Anomaly.id == target.id, Anomaly.version == expected_version)
        .values(
            status=target_status.value,
            version=Anomaly.version + 1,
            updated_at=current_time,
        )
        .returning(Anomaly)
    )
    updated = (
        await session.execute(upd_stmt, execution_options={"populate_existing": True})
    ).scalar_one_or_none()
    if updated is None:
        fresh_version = await session.scalar(select(Anomaly.version).where(Anomaly.id == target.id))
        raise HitlConflictError(
            f"Optimistic lock conflict: expected version {expected_version}, "
            f"actual version is {fresh_version}.",
            code="version_conflict",
        )

    # Expire ORM cache on target so subsequent reads see updated values cleanly
    await session.flush()

    # 6. Enqueue Transactional Outbox jobs in the same ACID transaction
    # Hash client idempotency_key so outbox_jobs.idempotency_key stays strictly <= 115 chars (<160)
    idem_hash = hashlib.sha256(clean_key.encode("utf-8")).hexdigest()
    outbox_ids: list[uuid.UUID] = []
    webhook_job_id = uuid.uuid4()
    webhook_idem = f"hitl:{sandbox.id}:{idem_hash}:webhook"
    webhook_payload: dict[str, Any] = {
        "event_type": f"anomaly.{target_status.value}",
        "target_mode": webhook_target_mode.value,
        "destination": webhook_destination,
        "anomaly_id": str(updated.id),
        "incident_key": updated.incident_key,
        "title_ru": updated.title_ru,
        "from_status": current_status.value,
        "to_status": target_status.value,
        "version": updated.version,
        "action_enum": effective_action.value if effective_action is not None else None,
        "actor": actor,
        "actor_channel": actor_channel.value,
        "reason": reason,
        "estimated_impact_rub": (
            str(updated.estimated_impact_rub) if updated.estimated_impact_rub is not None else None
        ),
        "sandbox_id": str(sandbox.id),
        "occurred_at": current_time.isoformat(),
    }
    wh_stmt = (
        pg_insert(OutboxJob)
        .values(
            id=webhook_job_id,
            sandbox_id=sandbox.id,
            job_type=OutboxJobType.WEBHOOK_DELIVER.value,
            idempotency_key=webhook_idem,
            payload_json=webhook_payload,
            status=OutboxStatus.PENDING.value,
            attempts=0,
            max_attempts=5,
            next_run_at=current_time,
            created_at=current_time,
            updated_at=current_time,
        )
        .on_conflict_do_nothing(index_elements=["idempotency_key"])
        .returning(OutboxJob.id)
    )
    inserted_wh_id = await session.scalar(wh_stmt)
    if inserted_wh_id is not None:
        outbox_ids.append(inserted_wh_id)

    # Enqueue Telegram notification/edit job only if this sandbox is linked to a personal chat
    tg_link = await session.scalar(
        select(SandboxTelegramLink).where(
            SandboxTelegramLink.sandbox_id == sandbox.id,
            SandboxTelegramLink.telegram_chat_id.is_not(None),
            SandboxTelegramLink.expires_at > current_time,
        )
    )
    if tg_link is not None and tg_link.telegram_chat_id is not None:
        tg_job_id = uuid.uuid4()
        tg_job_type = (
            OutboxJobType.TELEGRAM_EDIT_CARD.value
            if telegram_message_id is not None
            else OutboxJobType.TELEGRAM_SEND_CARD.value
        )
        tg_idem = f"hitl:{sandbox.id}:{idem_hash}:telegram"
        tg_stmt = (
            pg_insert(OutboxJob)
            .values(
                id=tg_job_id,
                sandbox_id=sandbox.id,
                job_type=tg_job_type,
                idempotency_key=tg_idem,
                payload_json={
                    "anomaly_id": str(updated.id),
                    "chat_id": tg_link.telegram_chat_id,
                    "message_id": telegram_message_id,
                    "to_status": target_status.value,
                    "version": updated.version,
                },
                status=OutboxStatus.PENDING.value,
                attempts=0,
                max_attempts=5,
                next_run_at=current_time,
                created_at=current_time,
                updated_at=current_time,
            )
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
            .returning(OutboxJob.id)
        )
        inserted_tg_id = await session.scalar(tg_stmt)
        if inserted_tg_id is not None:
            outbox_ids.append(inserted_tg_id)

    # 7. Append-only audit trail with DB-enforced idempotency_key
    audit_log = AnomalyAuditLog(
        anomaly_id=updated.id,
        sandbox_id=sandbox.id,
        idempotency_key=clean_key,
        from_status=current_status.value,
        to_status=target_status.value,
        action_enum=effective_action.value if effective_action is not None else None,
        actor=actor,
        actor_channel=actor_channel.value,
        reason=reason,
        metadata_json={
            "previous_version": expected_version,
            "new_version": updated.version,
            "cloned_from_base_id": str(cloned_from_base_id) if cloned_from_base_id else None,
            "outbox_job_ids": [str(jid) for jid in outbox_ids],
        },
        created_at=current_time,
    )
    session.add(audit_log)
    await session.flush()

    # 8. Transactional PostgreSQL NOTIFY (visible to SSE subscribers only after COMMIT)
    await emit_realtime_event(
        session,
        sandbox_id=sandbox.id,
        event_type="hitl.updated",
        payload={
            "anomaly_id": str(updated.id),
            "incident_key": updated.incident_key,
            "from_status": current_status.value,
            "to_status": target_status.value,
            "version": updated.version,
            "actor": actor,
            "actor_channel": actor_channel.value,
            "cloned_from_base_id": str(cloned_from_base_id) if cloned_from_base_id else None,
        },
    )

    return HitlActionResult(
        anomaly=updated,
        audit_log=audit_log,
        outbox_job_ids=tuple(outbox_ids),
        idempotent_replay=False,
        cloned_from_base_id=cloned_from_base_id,
    )
