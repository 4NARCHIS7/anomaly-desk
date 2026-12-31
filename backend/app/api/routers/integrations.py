"""Stage 4 REST endpoints: Webhook Inspector, DLQ replay, Telegram Preview/Bot, and SSE stream."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import (
    get_db_session,
    get_optional_sandbox,
    get_required_sandbox,
    get_settings,
)
from backend.app.api.schemas import (
    CircuitBreakerStatusSchema,
    DlqReplayResponse,
    OutboxJobSummarySchema,
    TelegramInlineButtonSchema,
    TelegramLinkResponse,
    TelegramPreviewResponse,
    TelegramStatusResponse,
    WebhookDeliveryItemSchema,
    WebhookInspectorModeRequest,
    WebhookInspectorResponse,
    WebhookTestPingRequest,
    WebhookTestPingResponse,
)
from backend.app.config import Settings
from backend.app.domain.enums import (
    OutboxJobType,
    OutboxStatus,
    WebhookInspectorMode,
    WebhookTargetMode,
)
from backend.app.integrations.sse import SseCapacityError, SseHub
from backend.app.integrations.telegram import (
    build_telegram_card,
    create_or_refresh_telegram_link,
    process_telegram_update,
    telegram_mode,
    verify_webhook_secret_token,
)
from backend.app.integrations.webhooks import (
    WebhookSecurityError,
    validate_allowlisted_url_async,
)
from backend.app.models import (
    Anomaly,
    Channel,
    OutboxJob,
    RuntimeCircuitBreaker,
    Sandbox,
    SandboxTelegramLink,
    Sku,
    WebhookDelivery,
)
from backend.app.sandbox.manager import (
    SandboxExpiredError,
    SandboxNotFoundError,
    get_active_sandbox_by_token,
)
from backend.app.worker.circuit_breaker import inspector_cb_key

router = APIRouter(prefix="/api/v1", tags=["integrations"])


def get_sse_hub(request: Request) -> SseHub:
    hub: SseHub = request.app.state.sse_hub
    return hub


async def _load_inspector_response(
    session: AsyncSession,
    *,
    sandbox: Sandbox,
) -> WebhookInspectorResponse:
    cb_key = inspector_cb_key(sandbox.id)
    cb_row = await session.scalar(
        select(RuntimeCircuitBreaker).where(RuntimeCircuitBreaker.target_key == cb_key)
    )
    cb_schema = (
        CircuitBreakerStatusSchema(
            target_key=cb_row.target_key,
            sandbox_id=cb_row.sandbox_id,
            state=cb_row.state,
            consecutive_failures=cb_row.consecutive_failures,
            opened_until=cb_row.opened_until,
            half_open_probe_in_flight=cb_row.half_open_probe_in_flight,
            last_error=cb_row.last_error,
            updated_at=cb_row.updated_at,
        )
        if cb_row is not None
        else None
    )

    deliveries = (
        (
            await session.execute(
                select(WebhookDelivery)
                .where(WebhookDelivery.sandbox_id == sandbox.id)
                .order_by(WebhookDelivery.created_at.desc())
                .limit(30)
            )
        )
        .scalars()
        .all()
    )
    dlq_jobs = (
        (
            await session.execute(
                select(OutboxJob)
                .where(
                    OutboxJob.sandbox_id == sandbox.id,
                    OutboxJob.status == OutboxStatus.DLQ.value,
                )
                .order_by(OutboxJob.updated_at.desc())
                .limit(20)
            )
        )
        .scalars()
        .all()
    )

    return WebhookInspectorResponse(
        sandbox_id=sandbox.id,
        mode=WebhookInspectorMode(sandbox.webhook_inspector_mode),
        circuit_breaker=cb_schema,
        deliveries=[
            WebhookDeliveryItemSchema(
                id=d.id,
                sandbox_id=d.sandbox_id,
                outbox_job_id=d.outbox_job_id,
                anomaly_id=d.anomaly_id,
                target_mode=d.target_mode,
                destination=d.destination,
                event_type=d.event_type,
                signature_hmac_sha256=d.signature_hmac_sha256,
                http_status=d.http_status,
                response_excerpt=d.response_excerpt,
                attempt_number=d.attempt_number,
                status=d.status,
                created_at=d.created_at,
            )
            for d in deliveries
        ],
        dlq_jobs=[
            OutboxJobSummarySchema(
                id=j.id,
                job_type=j.job_type,
                idempotency_key=j.idempotency_key,
                status=j.status,
                attempts=j.attempts,
                max_attempts=j.max_attempts,
                next_run_at=j.next_run_at,
                last_error=j.last_error,
                created_at=j.created_at,
                updated_at=j.updated_at,
            )
            for j in dlq_jobs
        ],
    )


@router.get("/webhooks/inspector", response_model=WebhookInspectorResponse)
async def get_webhook_inspector(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox, Depends(get_required_sandbox)],
) -> WebhookInspectorResponse:
    """Inspect sandbox-scoped HMAC webhook deliveries, failure simulation mode, CB, and DLQ."""
    return await _load_inspector_response(session, sandbox=sandbox)


@router.post("/webhooks/inspector/mode", response_model=WebhookInspectorResponse)
async def set_webhook_inspector_mode(
    payload: WebhookInspectorModeRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox, Depends(get_required_sandbox)],
) -> WebhookInspectorResponse:
    """Toggle sandbox-local Webhook Inspector failure simulation (`normal`/`fail_500`/`timeout`)."""
    sandbox.webhook_inspector_mode = payload.mode.value
    await session.commit()
    return await _load_inspector_response(session, sandbox=sandbox)


@router.post(
    "/webhooks/test-ping",
    response_model=WebhookTestPingResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def enqueue_webhook_test_ping(
    payload: WebhookTestPingRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox, Depends(get_required_sandbox)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> WebhookTestPingResponse:
    """Enqueue a signed webhook test ping (local inspector sink by default; SSRF-guarded if URL)."""
    now = datetime.now(UTC)
    target_mode = WebhookTargetMode.INSPECTOR_SINK
    destination = "inspector://local-sink"

    if payload.destination is not None and payload.destination.strip():
        candidate_dest = payload.destination.strip()
        if not candidate_dest.startswith("inspector://"):
            # Self-hosted allowlisted URL validation right at API boundary (anti-SSRF)
            try:
                validated, _ = await validate_allowlisted_url_async(
                    candidate_dest,
                    allowed_hosts=settings.allowed_webhook_host_list,
                    allow_http=settings.app_env == "test",
                )
            except WebhookSecurityError as exc:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=str(exc),
                ) from exc
            target_mode = WebhookTargetMode.ALLOWLISTED_HOST
            destination = validated
        else:
            destination = candidate_dest

    job_id = uuid.uuid4()
    idem_key = f"ping:{sandbox.id}:{job_id.hex}"
    job = OutboxJob(
        id=job_id,
        sandbox_id=sandbox.id,
        job_type=OutboxJobType.WEBHOOK_DELIVER.value,
        idempotency_key=idem_key,
        payload_json={
            "event_type": payload.event_type,
            "target_mode": target_mode.value,
            "destination": destination,
            "sandbox_id": str(sandbox.id),
            "message": "AnomalyDesk HMAC Webhook Inspector test ping",
            "occurred_at": now.isoformat(),
        },
        status=OutboxStatus.PENDING.value,
        attempts=0,
        max_attempts=5,
        next_run_at=now,
        created_at=now,
        updated_at=now,
    )
    session.add(job)
    await session.commit()

    return WebhookTestPingResponse(
        outbox_job_id=job.id,
        idempotency_key=idem_key,
        target_mode=target_mode.value,
        destination=destination,
        inspector_mode=WebhookInspectorMode(sandbox.webhook_inspector_mode),
    )


@router.post("/webhooks/dlq/{job_id}/replay", response_model=DlqReplayResponse)
async def replay_dlq_job(
    job_id: uuid.UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox, Depends(get_required_sandbox)],
) -> DlqReplayResponse:
    """Safely replay a dead-lettered Outbox job belonging strictly to the caller's sandbox."""
    job = await session.scalar(select(OutboxJob).where(OutboxJob.id == job_id).with_for_update())
    if job is None or job.sandbox_id != sandbox.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="DLQ job not found.")
    if job.status != OutboxStatus.DLQ.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Outbox job is in status '{job.status}', not 'dlq'.",
        )

    now = datetime.now(UTC)
    job.status = OutboxStatus.PENDING.value
    job.attempts = 0
    job.next_run_at = now
    job.locked_by = None
    job.locked_at = None
    job.last_error = None
    job.updated_at = now
    await session.commit()

    return DlqReplayResponse(
        outbox_job_id=job.id,
        status=job.status,
        attempts=job.attempts,
        next_run_at=job.next_run_at,
    )


@router.get("/telegram/status", response_model=TelegramStatusResponse)
async def get_telegram_status(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox | None, Depends(get_optional_sandbox)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TelegramStatusResponse:
    """Return current Telegram HITL mode (`preview_only` vs `live_bot`) and sandbox link status."""
    mode = telegram_mode(settings)
    bot_user = settings.telegram_bot_username.strip().lstrip("@") or None

    if sandbox is None:
        return TelegramStatusResponse(
            mode=mode,
            bot_username=bot_user,
            is_linked=False,
        )

    now = datetime.now(UTC)
    link = await session.scalar(
        select(SandboxTelegramLink).where(
            SandboxTelegramLink.sandbox_id == sandbox.id,
            SandboxTelegramLink.expires_at > now,
        )
    )
    is_linked = link is not None and link.telegram_chat_id is not None
    return TelegramStatusResponse(
        mode=mode,
        bot_username=bot_user,
        is_linked=is_linked,
        telegram_username=link.telegram_username if link else None,
        linked_at=link.linked_at if link else None,
    )


@router.post("/telegram/link", response_model=TelegramLinkResponse)
async def create_telegram_link(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox, Depends(get_required_sandbox)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TelegramLinkResponse:
    """Create a personal deep-link (`t.me/<bot>?start=sbx_tg_<token>`) bound 1:1 to this sandbox."""
    link, deep_link = await create_or_refresh_telegram_link(
        session, sandbox=sandbox, settings=settings
    )
    await session.commit()
    mode = telegram_mode(settings)
    if deep_link is not None:
        instructions = (
            "Откройте ссылку в личном чате Telegram и нажмите Start — бот привяжется "
            "строго к вашей песочнице."
        )
    else:
        instructions = (
            "TELEGRAM_BOT_TOKEN не задан: активен режим In-App Telegram Preview "
            "(интерактивная карточка подключена к реальной HITL state machine)."
        )
    return TelegramLinkResponse(
        mode=mode,
        deep_link_url=deep_link,
        expires_at=link.expires_at,
        instructions_ru=instructions,
    )


@router.get("/telegram/preview/{anomaly_id}", response_model=TelegramPreviewResponse)
async def get_telegram_preview(
    anomaly_id: uuid.UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox | None, Depends(get_optional_sandbox)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TelegramPreviewResponse:
    """Render exact In-App Telegram Preview card & inline HITL buttons for an incident."""
    anomaly = await session.scalar(select(Anomaly).where(Anomaly.id == anomaly_id))
    if anomaly is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Anomaly not found.")
    if anomaly.sandbox_id is not None and (sandbox is None or sandbox.id != anomaly.sandbox_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Anomaly not found.")

    # If visitor has a sandbox clone for this base incident_key, preview the latest CoW state
    if anomaly.sandbox_id is None and sandbox is not None:
        clone = await session.scalar(
            select(Anomaly).where(
                Anomaly.sandbox_id == sandbox.id,
                Anomaly.incident_key == anomaly.incident_key,
            )
        )
        if clone is not None:
            anomaly = clone

    channel = await session.scalar(select(Channel).where(Channel.id == anomaly.channel_id))
    sku = (
        await session.scalar(select(Sku).where(Sku.id == anomaly.sku_id))
        if anomaly.sku_id is not None
        else None
    )
    card = build_telegram_card(
        anomaly,
        channel_code=channel.code if channel else "wb",
        sku_code=sku.sku_code if sku else None,
    )

    is_linked = False
    if sandbox is not None:
        link = await session.scalar(
            select(SandboxTelegramLink).where(
                SandboxTelegramLink.sandbox_id == sandbox.id,
                SandboxTelegramLink.telegram_chat_id.is_not(None),
                SandboxTelegramLink.expires_at > datetime.now(UTC),
            )
        )
        is_linked = link is not None

    return TelegramPreviewResponse(
        mode=telegram_mode(settings),
        anomaly_id=anomaly.id,
        incident_key=anomaly.incident_key,
        status=anomaly.status,
        version=anomaly.version,
        is_abstention=anomaly.is_abstention,
        card_text_ru=card.card_text_ru,
        blast_radius_notice_ru=card.blast_radius_notice_ru,
        buttons=[
            TelegramInlineButtonSchema(
                label_ru=b.label_ru,
                callback_data=b.callback_data,
                target_status=b.target_status,
                proposed_action=b.proposed_action,
                disabled=b.disabled,
            )
            for b in card.buttons
        ],
        is_linked=is_linked,
    )


@router.post("/integrations/telegram/webhook")
async def telegram_webhook_endpoint(
    payload: dict[str, Any],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    secret_token: Annotated[str | None, Header(alias="X-Telegram-Bot-Api-Secret-Token")] = None,
) -> dict[str, Any]:
    """Receive Telegram Bot API Updates authenticated via X-Telegram-Bot-Api-Secret-Token."""
    if not verify_webhook_secret_token(provided_header=secret_token, settings=settings):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or missing X-Telegram-Bot-Api-Secret-Token.",
        )
    return await process_telegram_update(session, update_payload=payload, settings=settings)


@router.get("/events/stream")
async def stream_sandbox_events(
    request: Request,
    sse_hub: Annotated[SseHub, Depends(get_sse_hub)],
    x_sandbox_token: Annotated[str | None, Header(alias="X-Sandbox-Token")] = None,
    sandbox_token: Annotated[str | None, Query()] = None,
) -> StreamingResponse:
    """Real-time per-sandbox SSE stream backed by one shared PG 16 LISTEN connection.

    Validates the sandbox token inside a short-lived DB session that closes strictly
    BEFORE StreamingResponse starts (zero held DB connections or PG row locks during SSE).
    """
    raw_token = (
        x_sandbox_token.strip()
        if x_sandbox_token and x_sandbox_token.strip()
        else (sandbox_token.strip() if sandbox_token else "")
    )
    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Provide X-Sandbox-Token header or sandbox_token query parameter.",
        )

    session_factory = request.app.state.session_factory
    async with session_factory() as session:
        try:
            sandbox = await get_active_sandbox_by_token(
                session,
                raw_token=raw_token,
                touch=False,
            )
            sandbox_id = sandbox.id
        except SandboxNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid sandbox token.",
            ) from exc
        except SandboxExpiredError as exc:
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail="Sandbox session has expired or is inactive.",
            ) from exc

    # Verify capacity eagerly before returning 200 StreamingResponse
    if not sse_hub.can_subscribe(sandbox_id):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="SSE connection capacity reached.",
        )

    async def _event_gen() -> Any:
        try:
            async for chunk in sse_hub.stream(sandbox_id):
                yield chunk
        except SseCapacityError:
            yield 'event: error\ndata: {"detail":"Per-sandbox SSE limit reached"}\n\n'

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
