"""CoW sandbox lifecycle, 1-click simulation, streaming CSV ingest, and sample downloads."""

from __future__ import annotations

import asyncio
import uuid
from typing import Annotated

from fastapi import (
    APIRouter,
    Body,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import ClientDisconnect

from backend.app.analytics.scanner import run_analytics_scan
from backend.app.api.deps import (
    extract_client_ip,
    get_db_session,
    get_required_sandbox,
    get_settings,
)
from backend.app.api.presenters import (
    load_channel_sku_maps,
    present_anomaly_item,
    present_ingest_batch,
)
from backend.app.api.sample_csv import build_sample_csv
from backend.app.api.schemas import (
    AnomalyListItem,
    BatchDecisionRequest,
    CreateSandboxResponse,
    IngestBatchResponse,
    SampleCsvPreset,
    SandboxBatchesResponse,
    SimulateSandboxRequest,
    SimulateSandboxResponse,
)
from backend.app.api.simulator import apply_sandbox_simulation
from backend.app.config import Settings
from backend.app.domain.enums import ChannelCode, IngestBatchStatus
from backend.app.ingest.parser import CsvQuotaError, format_csv_size_limit_ru
from backend.app.ingest.service import (
    IngestBatchStateError,
    confirm_quarantined_batch,
    ingest_sandbox_csv,
    reject_quarantined_batch,
)
from backend.app.models import Anomaly, IngestBatch, Sandbox
from backend.app.sandbox.manager import (
    SandboxExpiredError,
    SandboxNotFoundError,
    SandboxQuotaError,
    create_sandbox,
    get_active_sandbox_by_token,
)

router = APIRouter(prefix="/api/v1/sandboxes", tags=["sandboxes"])


async def _load_sandbox_anomaly_items(
    session: AsyncSession,
    *,
    sandbox_id: uuid.UUID,
) -> list[AnomalyListItem]:
    channels_by_id, skus_by_id = await load_channel_sku_maps(session)
    rows = (
        (
            await session.execute(
                select(Anomaly)
                .where(Anomaly.sandbox_id == sandbox_id)
                .order_by(
                    Anomaly.is_abstention.asc(),
                    Anomaly.created_at.desc(),
                    Anomaly.incident_key.asc(),
                )
            )
        )
        .scalars()
        .all()
    )
    return [
        present_anomaly_item(a, channels_by_id=channels_by_id, skus_by_id=skus_by_id) for a in rows
    ]


@router.post("", response_model=CreateSandboxResponse, status_code=status.HTTP_201_CREATED)
async def create_visitor_sandbox(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> CreateSandboxResponse:
    """Create an isolated Copy-on-Write sandbox session with TTL and IP quotas."""
    client_ip = extract_client_ip(request)
    try:
        created = await create_sandbox(session, client_ip=client_ip, settings=settings)
    except SandboxQuotaError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
        ) from exc

    await session.commit()
    return CreateSandboxResponse(
        sandbox_id=created.sandbox.id,
        sandbox_token=created.raw_token,
        expires_at=created.sandbox.expires_at,
        ttl_minutes=settings.sandbox_ttl_minutes,
        max_csv_bytes=settings.sandbox_max_csv_bytes,
        max_csv_rows=settings.sandbox_max_csv_rows,
    )


@router.delete("/current", status_code=status.HTTP_204_NO_CONTENT)
async def delete_current_sandbox(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox, Depends(get_required_sandbox)],
) -> Response:
    """Cascade-delete caller's CoW sandbox and close any active SSE queues for it."""
    sandbox_id = sandbox.id
    await session.execute(delete(Sandbox).where(Sandbox.id == sandbox_id))
    await session.commit()
    request.app.state.sse_hub.close_sandbox(sandbox_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/simulate", response_model=SimulateSandboxResponse)
async def simulate_sandbox_anomaly(
    payload: SimulateSandboxRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox, Depends(get_required_sandbox)],
) -> SimulateSandboxResponse:
    """Apply a 1-click anomaly preset into sandbox_overrides and re-run CoW detector."""
    try:
        outcome = await apply_sandbox_simulation(
            session,
            sandbox=sandbox,
            preset=payload.preset,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    await session.commit()
    anomalies = await _load_sandbox_anomaly_items(session, sandbox_id=sandbox.id)
    return SimulateSandboxResponse(
        sandbox_id=sandbox.id,
        preset=outcome.preset,
        description_ru=outcome.description_ru,
        override_row_count=outcome.override_row_count,
        detected_anomalies=anomalies,
    )


@router.post(
    "/csv",
    response_model=IngestBatchResponse,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "text/csv": {"schema": {"type": "string", "format": "binary"}},
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}},
            },
        }
    },
)
async def upload_sandbox_csv(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    channel_code: Annotated[ChannelCode, Query()],
    x_sandbox_token: Annotated[str | None, Header(alias="X-Sandbox-Token")] = None,
    filename: Annotated[str, Query(min_length=1, max_length=255)] = "upload.csv",
) -> IngestBatchResponse:
    """Stream raw CSV bytes outside DB transaction with hard cutoff (413) & stream timeout (408)."""
    raw_token = x_sandbox_token.strip() if x_sandbox_token and x_sandbox_token.strip() else ""
    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-Sandbox-Token header.",
        )

    max_bytes = settings.sandbox_max_csv_bytes
    size_limit_msg = (
        f"Файл слишком большой (413): превышен лимит размера CSV — "
        f"{format_csv_size_limit_ru(max_bytes)}. "
        "Сократите период выгрузки или оставьте только нужные колонки."
    )

    # Fast-fail when Content-Length header already exceeds VPS memory guard
    content_length_hdr = request.headers.get("content-length")
    if content_length_hdr is not None:
        try:
            declared_len = int(content_length_hdr)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Некорректный заголовок Content-Length.",
            ) from exc
        if declared_len > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=size_limit_msg,
            )

    # Validate sandbox token in a short-lived DB session closed BEFORE streaming body
    session_factory = request.app.state.session_factory
    async with session_factory() as auth_session:
        try:
            auth_sandbox = await get_active_sandbox_by_token(
                auth_session,
                raw_token=raw_token,
                touch=False,
            )
            sandbox_id = auth_sandbox.id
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

    # Incremental streaming read with strict hard abort at max_bytes + 1 and total timeout
    async def _read_body_bounded() -> bytes:
        chunks: list[bytes] = []
        total_bytes = 0
        async for chunk in request.stream():
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail=size_limit_msg,
                )
            chunks.append(chunk)
        return b"".join(chunks)

    try:
        raw_bytes = await asyncio.wait_for(_read_body_bounded(), timeout=15.0)
    except TimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_408_REQUEST_TIMEOUT,
            detail="Таймаут чтения тела CSV-запроса (15 сек).",
        ) from exc
    except ClientDisconnect as exc:
        raise HTTPException(
            status_code=499,
            detail="Соединение разорвано до завершения загрузки CSV.",
        ) from exc

    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Пустой CSV-файл: тело запроса не содержит данных.",
        )

    async with session_factory() as session:
        try:
            result = await ingest_sandbox_csv(
                session,
                sandbox_id=sandbox_id,
                channel_code=channel_code,
                filename=filename,
                raw_bytes=raw_bytes,
                settings=settings,
            )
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
        except CsvQuotaError as exc:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=str(exc),
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

        if result.batch.status == IngestBatchStatus.ACCEPTED.value and not result.is_duplicate:
            await run_analytics_scan(session, sandbox_id=sandbox_id, persist=True)

        await session.commit()
        anomalies = await _load_sandbox_anomaly_items(session, sandbox_id=sandbox_id)
        return present_ingest_batch(
            result.batch,
            is_duplicate=result.is_duplicate,
            detected_anomalies=anomalies,
        )


@router.get("/batches", response_model=SandboxBatchesResponse)
async def list_sandbox_batches(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox, Depends(get_required_sandbox)],
) -> SandboxBatchesResponse:
    """Return owner's CSV ingest batches, current CoW anomalies, and override_row_count."""
    rows = (
        (
            await session.execute(
                select(IngestBatch)
                .where(IngestBatch.sandbox_id == sandbox.id)
                .order_by(IngestBatch.created_at.desc(), IngestBatch.id.desc())
                .limit(50)
            )
        )
        .scalars()
        .all()
    )
    anomalies = await _load_sandbox_anomaly_items(session, sandbox_id=sandbox.id)
    batches = [present_ingest_batch(b, is_duplicate=False, detected_anomalies=[]) for b in rows]
    return SandboxBatchesResponse(
        sandbox_id=sandbox.id,
        override_row_count=sandbox.override_row_count,
        batches=batches,
        detected_anomalies=anomalies,
    )


async def _require_owned_batch(
    session: AsyncSession,
    *,
    batch_id: uuid.UUID,
    sandbox_id: uuid.UUID,
) -> IngestBatch:
    batch = await session.scalar(select(IngestBatch).where(IngestBatch.id == batch_id))
    if batch is None or batch.sandbox_id != sandbox_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ingest batch not found.",
        )
    return batch


@router.post("/batches/{batch_id}/confirm", response_model=IngestBatchResponse)
async def confirm_sandbox_batch(
    batch_id: uuid.UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox, Depends(get_required_sandbox)],
    payload: Annotated[BatchDecisionRequest | None, Body()] = None,
) -> IngestBatchResponse:
    """Confirm a soft_quarantine CSV batch, merge overrides, clear staged_rows, and re-scan."""
    await _require_owned_batch(session, batch_id=batch_id, sandbox_id=sandbox.id)
    actor = payload.actor if payload is not None else "sandbox_user"
    try:
        batch = await confirm_quarantined_batch(session, batch_id=batch_id, actor=actor)
    except SandboxNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except SandboxExpiredError as exc:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc)) from exc
    except IngestBatchStateError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    await run_analytics_scan(session, sandbox_id=sandbox.id, persist=True)
    await session.commit()
    anomalies = await _load_sandbox_anomaly_items(session, sandbox_id=sandbox.id)
    return present_ingest_batch(batch, is_duplicate=False, detected_anomalies=anomalies)


@router.post("/batches/{batch_id}/reject", response_model=IngestBatchResponse)
async def reject_sandbox_batch(
    batch_id: uuid.UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    sandbox: Annotated[Sandbox, Depends(get_required_sandbox)],
    payload: Annotated[BatchDecisionRequest | None, Body()] = None,
) -> IngestBatchResponse:
    """Reject a soft_quarantine CSV batch and clear staged_rows without mutating overrides."""
    await _require_owned_batch(session, batch_id=batch_id, sandbox_id=sandbox.id)
    actor = payload.actor if payload is not None else "sandbox_user"
    try:
        batch = await reject_quarantined_batch(session, batch_id=batch_id, actor=actor)
    except SandboxNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except IngestBatchStateError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    await session.commit()
    anomalies = await _load_sandbox_anomaly_items(session, sandbox_id=sandbox.id)
    return present_ingest_batch(batch, is_duplicate=False, detected_anomalies=anomalies)


@router.get("/sample-csv/{preset}")
async def download_sample_csv(preset: SampleCsvPreset) -> Response:
    """Download a ready-to-upload RF CSV sample preset (UTF-8 BOM or Windows-1251)."""
    sample = build_sample_csv(preset)
    return Response(
        content=sample.content,
        media_type=sample.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{sample.filename}"',
            "X-Sample-Channel": sample.channel_code,
        },
    )
