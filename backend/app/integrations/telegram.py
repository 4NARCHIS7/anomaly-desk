"""Two-mode Telegram HITL: In-App Preview + optional personal deep-link bot (0 write tokens)."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

import httpx
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import Settings
from backend.app.db import build_async_engine, build_session_factory
from backend.app.domain.enums import (
    ActorChannel,
    AnomalyStatus,
    OutboxJobType,
    ProposedAction,
    SandboxStatus,
)
from backend.app.hitl.service import apply_hitl_action, emit_realtime_event
from backend.app.hitl.state_machine import HitlConflictError, HitlNotFoundError
from backend.app.models import (
    Anomaly,
    Channel,
    OutboxJob,
    Sandbox,
    SandboxTelegramLink,
    Sku,
)
from backend.app.worker.runner import NonRetryableJobError, RetryableJobError

logger = logging.getLogger(__name__)

BLAST_RADIUS_NOTICE_RU = (
    "Ограниченный радиус действия: 0 write-токенов в WB/Ozon/1С — "
    "только утверждённое безопасное действие из enum (черновик спора, стоп-лист, карантин, пауза)."
)

_ACTION_LABELS_RU: dict[str, str] = {
    ProposedAction.QUARANTINE_IMPORT.value: "Оставить импорт в карантине",
    ProposedAction.PAUSE_ADS_OR_CAP_BID.value: "Ограничить ставку / пауза рекламы",
    ProposedAction.DRAFT_MP_DIMENSION_DISPUTE.value: "Черновик спора по габаритам",
    ProposedAction.DRAFT_PRICE_STOPLIST_AND_TASK.value: "Стоп-лист и задача в 1С/МП",
    ProposedAction.INSUFFICIENT_EVIDENCE.value: "Недостаточно данных (Abstention)",
}

_STATUS_TO_CODE: dict[AnomalyStatus, str] = {
    AnomalyStatus.NOTIFIED: "n",
    AnomalyStatus.APPROVED: "a",
    AnomalyStatus.DISMISSED: "d",
    AnomalyStatus.RESOLVED: "r",
}
_CODE_TO_STATUS: dict[str, AnomalyStatus] = {v: k for k, v in _STATUS_TO_CODE.items()}

_STATUS_LABELS_RU: dict[str, str] = {
    AnomalyStatus.NEW.value: "Новый",
    AnomalyStatus.NOTIFIED.value: "Уведомлён",
    AnomalyStatus.APPROVED.value: "Одобрен",
    AnomalyStatus.DISMISSED.value: "Отклонён",
    AnomalyStatus.RESOLVED.value: "Решён",
    AnomalyStatus.ABSTAINED.value: "Отказ от гипотезы (Abstention)",
}


@dataclass(frozen=True, slots=True)
class TelegramCardButton:
    """One inline keyboard action wired to the canonical HITL state machine."""

    label_ru: str
    callback_data: str
    target_status: Literal["notified", "approved", "dismissed", "resolved"]
    proposed_action: ProposedAction | None = None
    disabled: bool = False


@dataclass(frozen=True, slots=True)
class TelegramCard:
    """Rendered Telegram HITL card grounded strictly in verified FactLedger data."""

    card_text_ru: str
    blast_radius_notice_ru: str
    buttons: tuple[TelegramCardButton, ...]


def is_live_bot_enabled(settings: Settings) -> bool:
    """Return True when TELEGRAM_BOT_TOKEN is configured for live personal bot mode."""
    return bool(settings.telegram_bot_token.get_secret_value().strip())


def telegram_mode(settings: Settings) -> Literal["preview_only", "live_bot"]:
    """Return current Telegram integration mode."""
    return "live_bot" if is_live_bot_enabled(settings) else "preview_only"


def hash_link_token(raw_token: str) -> str:
    """Hash a personal deep-link token with SHA-256 before DB persistence."""
    return hashlib.sha256(raw_token.strip().encode("utf-8")).hexdigest()


def encode_callback_data(anomaly_id: uuid.UUID, version: int, target_status: AnomalyStatus) -> str:
    """Encode compact callback_data strictly within Telegram's 64-byte limit."""
    code = _STATUS_TO_CODE[target_status]
    data = f"hitl:{anomaly_id.hex}:{version}:{code}"
    if len(data.encode("utf-8")) > 64:
        raise ValueError("Encoded Telegram callback_data exceeds 64 bytes.")
    return data


def parse_callback_data(data: str) -> tuple[uuid.UUID, int, AnomalyStatus] | None:
    """Parse `hitl:<uuid_hex>:<version>:<code>` callback payloads safely."""
    parts = data.strip().split(":")
    if len(parts) != 4 or parts[0] != "hitl":
        return None
    try:
        anomaly_id = uuid.UUID(hex=parts[1])
        expected_version = int(parts[2])
    except ValueError:
        return None
    if expected_version < 1:
        return None
    target_status = _CODE_TO_STATUS.get(parts[3])
    if target_status is None:
        return None
    return anomaly_id, expected_version, target_status


def verify_webhook_secret_token(
    *,
    provided_header: str | None,
    settings: Settings,
) -> bool:
    """Validate X-Telegram-Bot-Api-Secret-Token in constant time."""
    expected = settings.telegram_webhook_secret.get_secret_value().strip()
    if not expected:
        # In production, a missing secret rejects all incoming webhook traffic fail-closed
        return settings.app_env != "production"
    if not provided_header:
        return False
    return hmac.compare_digest(expected, provided_header.strip())


def build_telegram_card(
    anomaly: Anomaly,
    *,
    channel_code: str,
    sku_code: str | None = None,
) -> TelegramCard:
    """Render Russian Telegram HITL card + bounded inline buttons strictly from FactLedger."""
    facts_by_metric: dict[str, str] = {}
    if isinstance(anomaly.fact_ledger_json, dict):
        for entry in anomaly.fact_ledger_json.get("facts") or []:
            if isinstance(entry, dict) and entry.get("metric") and entry.get("formatted_ru"):
                facts_by_metric[str(entry["metric"])] = str(entry["formatted_ru"])

    impact_display = facts_by_metric.get("estimated_impact_rub")
    if impact_display is None and anomaly.estimated_impact_rub is not None:
        impact_display = f"{anomaly.estimated_impact_rub} ₽"
    elif impact_display is None:
        impact_display = "не подтверждено"

    status_ru = _STATUS_LABELS_RU.get(anomaly.status, anomaly.status)
    action_label = (
        _ACTION_LABELS_RU.get(anomaly.proposed_action, anomaly.proposed_action)
        if anomaly.proposed_action
        else "нет"
    )
    sku_line = f"SKU: {sku_code}" if sku_code else "SKU: срез канала"
    if anomaly.size_code:
        sku_line += f" (размер {anomaly.size_code})"
    wh_line = f"Склад: {anomaly.warehouse_code}" if anomaly.warehouse_code else "Склад: все"

    lines = [
        f"[{anomaly.severity.upper()}] {anomaly.title_ru}",
        f"Канал: {channel_code} | {sku_line} | {wh_line}",
        f"Период: {anomaly.period_start.isoformat()} — {anomaly.period_end.isoformat()}",
        f"Эффект (FactLedger): {impact_display}",
        f"Статус: {status_ru} (v{anomaly.version})",
        f"Предложенное действие: {action_label}",
    ]
    if anomaly.is_abstention or anomaly.status == AnomalyStatus.ABSTAINED.value:
        lines.append(
            "Внимание: сработала защита Abstention (незакрытая когорта / недостаточно данных). "
            "Финансовое одобрение заблокировано."
        )
    lines.append(BLAST_RADIUS_NOTICE_RU)

    cur_status = AnomalyStatus(anomaly.status)
    is_abstain = anomaly.is_abstention or cur_status == AnomalyStatus.ABSTAINED
    prop_action = ProposedAction(anomaly.proposed_action) if anomaly.proposed_action else None

    buttons: list[TelegramCardButton] = []
    if cur_status in (AnomalyStatus.NEW, AnomalyStatus.NOTIFIED):
        if is_abstain or prop_action == ProposedAction.INSUFFICIENT_EVIDENCE:
            buttons.append(
                TelegramCardButton(
                    label_ru="Одобрение недоступно (Abstention)",
                    callback_data=encode_callback_data(
                        anomaly.id, anomaly.version, AnomalyStatus.APPROVED
                    ),
                    target_status="approved",
                    proposed_action=prop_action,
                    disabled=True,
                )
            )
        else:
            buttons.append(
                TelegramCardButton(
                    label_ru=f"Одобрить: {action_label}",
                    callback_data=encode_callback_data(
                        anomaly.id, anomaly.version, AnomalyStatus.APPROVED
                    ),
                    target_status="approved",
                    proposed_action=prop_action,
                    disabled=False,
                )
            )
        if cur_status == AnomalyStatus.NEW:
            buttons.append(
                TelegramCardButton(
                    label_ru="Отметить уведомлённым",
                    callback_data=encode_callback_data(
                        anomaly.id, anomaly.version, AnomalyStatus.NOTIFIED
                    ),
                    target_status="notified",
                    proposed_action=prop_action,
                    disabled=False,
                )
            )
        buttons.append(
            TelegramCardButton(
                label_ru="Отклонить",
                callback_data=encode_callback_data(
                    anomaly.id, anomaly.version, AnomalyStatus.DISMISSED
                ),
                target_status="dismissed",
                proposed_action=None,
                disabled=False,
            )
        )
    elif cur_status == AnomalyStatus.ABSTAINED:
        buttons.append(
            TelegramCardButton(
                label_ru="Одобрение недоступно (Abstention)",
                callback_data=encode_callback_data(
                    anomaly.id, anomaly.version, AnomalyStatus.APPROVED
                ),
                target_status="approved",
                proposed_action=ProposedAction.INSUFFICIENT_EVIDENCE,
                disabled=True,
            )
        )
        buttons.append(
            TelegramCardButton(
                label_ru="Закрыть уведомление",
                callback_data=encode_callback_data(
                    anomaly.id, anomaly.version, AnomalyStatus.DISMISSED
                ),
                target_status="dismissed",
                proposed_action=None,
                disabled=False,
            )
        )
    elif cur_status == AnomalyStatus.APPROVED:
        buttons.append(
            TelegramCardButton(
                label_ru="Отметить решённым",
                callback_data=encode_callback_data(
                    anomaly.id, anomaly.version, AnomalyStatus.RESOLVED
                ),
                target_status="resolved",
                proposed_action=prop_action,
                disabled=False,
            )
        )

    return TelegramCard(
        card_text_ru="\n".join(lines),
        blast_radius_notice_ru=BLAST_RADIUS_NOTICE_RU,
        buttons=tuple(buttons),
    )


def build_telegram_inline_keyboard(card: TelegramCard) -> dict[str, Any]:
    """Build Telegram Bot API `reply_markup` omitting disabled buttons."""
    rows: list[list[dict[str, str]]] = []
    for btn in card.buttons:
        if btn.disabled:
            continue
        rows.append([{"text": btn.label_ru, "callback_data": btn.callback_data}])
    return {"inline_keyboard": rows}


async def create_or_refresh_telegram_link(
    session: AsyncSession,
    *,
    sandbox: Sandbox,
    settings: Settings,
) -> tuple[SandboxTelegramLink, str | None]:
    """Generate a personal deep-link token mapped 1:1 to this sandbox (only hash persisted)."""
    raw_token = f"sbx_tg_{secrets.token_urlsafe(18)}"
    token_hash = hash_link_token(raw_token)

    existing = await session.scalar(
        select(SandboxTelegramLink).where(SandboxTelegramLink.sandbox_id == sandbox.id)
    )
    if existing is None:
        link = SandboxTelegramLink(
            sandbox_id=sandbox.id,
            link_token_hash=token_hash,
            telegram_chat_id=None,
            telegram_username=None,
            linked_at=None,
            expires_at=sandbox.expires_at,
        )
        session.add(link)
    else:
        existing.link_token_hash = token_hash
        existing.expires_at = sandbox.expires_at
        link = existing

    await session.flush()

    bot_user = settings.telegram_bot_username.strip().lstrip("@")
    deep_link = (
        f"https://t.me/{bot_user}?start={raw_token}"
        if is_live_bot_enabled(settings) and bot_user
        else None
    )
    return link, deep_link


async def _call_telegram_api(
    settings: Settings,
    method: str,
    payload: dict[str, Any],
    *,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    token = settings.telegram_bot_token.get_secret_value().strip()
    if not token:
        raise NonRetryableJobError("TELEGRAM_BOT_TOKEN is not configured.")
    url = f"https://api.telegram.org/bot{token}/{method}"
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=5.0)
    try:
        resp = await client.post(url, json=payload)
    except (httpx.TimeoutException, httpx.HTTPError) as exc:
        raise RetryableJobError(f"Telegram Bot API transport error ({method}): {exc}") from exc
    finally:
        if owns_client:
            await client.aclose()

    if resp.status_code >= 500 or resp.status_code == 429:
        raise RetryableJobError(f"Telegram Bot API transient HTTP {resp.status_code} ({method}).")
    if resp.status_code >= 400:
        raise NonRetryableJobError(
            f"Telegram Bot API rejected {method} (HTTP {resp.status_code}): {resp.text[:300]}"
        )
    data = resp.json()
    if not isinstance(data, dict) or not data.get("ok"):
        raise RetryableJobError(f"Telegram Bot API returned error payload: {str(data)[:300]}")
    return data


async def process_telegram_update(
    session: AsyncSession,
    *,
    update_payload: dict[str, Any],
    settings: Settings,
    http_client: httpx.AsyncClient | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Process an incoming Telegram Bot API Update (`/start` personal bind or `callback_query`)."""
    current_time = now or datetime.now(UTC)

    # 1. Handle `/start <token>` personal deep-link binding
    message = update_payload.get("message")
    if isinstance(message, dict) and isinstance(message.get("text"), str):
        text_msg = message["text"].strip()
        chat = message.get("chat") or {}
        chat_type = str(chat.get("type") or "")
        chat_id = chat.get("id")
        if text_msg.startswith("/start"):
            # Never bind or broadcast into shared/group chats
            if chat_type != "private" or not isinstance(chat_id, int):
                return {"ok": True, "handled": "ignored", "reason": "group_chat_forbidden"}

            parts = text_msg.split(maxsplit=1)
            if len(parts) < 2 or not parts[1].strip():
                return {"ok": True, "handled": "ignored", "reason": "missing_start_token"}

            token_hash = hash_link_token(parts[1].strip())
            link = await session.scalar(
                select(SandboxTelegramLink).where(
                    SandboxTelegramLink.link_token_hash == token_hash,
                    SandboxTelegramLink.expires_at > current_time,
                )
            )
            if link is None:
                return {"ok": True, "handled": "rejected", "reason": "invalid_or_expired_token"}

            sandbox = await session.scalar(
                select(Sandbox).where(
                    Sandbox.id == link.sandbox_id,
                    Sandbox.status == SandboxStatus.ACTIVE.value,
                    Sandbox.expires_at > current_time,
                )
            )
            if sandbox is None:
                return {"ok": True, "handled": "rejected", "reason": "sandbox_inactive"}

            # Ensure 1:1 chat_id uniqueness if user re-links to a fresh sandbox
            await session.execute(
                delete(SandboxTelegramLink).where(
                    SandboxTelegramLink.telegram_chat_id == chat_id,
                    SandboxTelegramLink.sandbox_id != sandbox.id,
                )
            )
            sender = message.get("from") or {}
            username = sender.get("username")
            link.telegram_chat_id = chat_id
            link.telegram_username = str(username)[:64] if username else None
            link.linked_at = current_time
            # Strictly one-time deep-link token: rotate hash on bind so leaked link cannot replay
            link.link_token_hash = hash_link_token(f"used:{secrets.token_urlsafe(24)}")
            await session.flush()

            await emit_realtime_event(
                session,
                sandbox_id=sandbox.id,
                event_type="telegram.linked",
                payload={
                    "sandbox_id": str(sandbox.id),
                    "telegram_username": link.telegram_username,
                    "linked_at": current_time.isoformat(),
                },
            )
            await session.commit()

            if is_live_bot_enabled(settings):
                try:
                    await _call_telegram_api(
                        settings,
                        "sendMessage",
                        {
                            "chat_id": chat_id,
                            "text": (
                                "Песочница AnomalyDesk привязана к этому личному чату. "
                                "Решения HITL будут синхронизироваться с браузером в реальном "
                                "времени. " + BLAST_RADIUS_NOTICE_RU
                            ),
                        },
                        http_client=http_client,
                    )
                except Exception:
                    logger.warning("Failed to send Telegram /start welcome message", exc_info=True)

            return {"ok": True, "handled": "linked", "sandbox_id": str(sandbox.id)}

    # 2. Handle inline button callback_query -> canonical ACID HITL state machine
    cb = update_payload.get("callback_query")
    if isinstance(cb, dict):
        cb_id = str(cb.get("id") or "").strip()
        cb_data = str(cb.get("data") or "").strip()
        cb_msg = cb.get("message") or {}
        chat = cb_msg.get("chat") or {}
        chat_type = str(chat.get("type") or "")
        chat_id = chat.get("id")
        message_id = cb_msg.get("message_id")
        sender = cb.get("from") or {}
        actor = str(sender.get("username") or sender.get("id") or "telegram_user")[:64]

        if chat_type != "private" or not isinstance(chat_id, int) or not cb_id:
            return {"ok": True, "handled": "ignored", "reason": "non_private_callback"}

        parsed = parse_callback_data(cb_data)
        if parsed is None:
            return {"ok": True, "handled": "ignored", "reason": "malformed_callback_data"}
        anomaly_id, expected_version, target_status = parsed

        link = await session.scalar(
            select(SandboxTelegramLink).where(
                SandboxTelegramLink.telegram_chat_id == chat_id,
                SandboxTelegramLink.expires_at > current_time,
            )
        )
        if link is None:
            return {"ok": True, "handled": "rejected", "reason": "chat_not_linked"}

        sandbox = await session.scalar(
            select(Sandbox).where(
                Sandbox.id == link.sandbox_id,
                Sandbox.status == SandboxStatus.ACTIVE.value,
                Sandbox.expires_at > current_time,
            )
        )
        if sandbox is None:
            return {"ok": True, "handled": "rejected", "reason": "sandbox_inactive"}

        answer_text = "Статус обновлён."
        try:
            result = await apply_hitl_action(
                session,
                anomaly_id=anomaly_id,
                sandbox=sandbox,
                target_status=target_status,
                expected_version=expected_version,
                idempotency_key=f"tg_cb:{cb_id}",
                actor=actor,
                actor_channel=ActorChannel.TELEGRAM_BOT,
                reason="Telegram inline callback action",
                telegram_message_id=int(message_id) if isinstance(message_id, int) else None,
                now=current_time,
            )
            await session.commit()
            if result.idempotent_replay:
                answer_text = "Действие уже применено ранее (идемпотентный повтор)."
            else:
                st_label = _STATUS_LABELS_RU.get(result.anomaly.status, result.anomaly.status)
                answer_text = f"Готово: {st_label} (v{result.anomaly.version})."
            outcome: dict[str, Any] = {
                "ok": True,
                "handled": "callback_applied",
                "anomaly_id": str(result.anomaly.id),
                "status": result.anomaly.status,
                "version": result.anomaly.version,
                "idempotent_replay": result.idempotent_replay,
            }
        except HitlConflictError as exc:
            await session.rollback()
            answer_text = f"Конфликт: {exc.detail[:140]}"
            outcome = {"ok": True, "handled": "callback_conflict", "code": exc.code}
        except HitlNotFoundError:
            await session.rollback()
            answer_text = "Инцидент не найден в вашей песочнице."
            outcome = {"ok": True, "handled": "callback_not_found"}

        if is_live_bot_enabled(settings):
            try:
                await _call_telegram_api(
                    settings,
                    "answerCallbackQuery",
                    {"callback_query_id": cb_id, "text": answer_text[:200]},
                    http_client=http_client,
                )
            except Exception:
                logger.warning("Failed to answer Telegram callback_query", exc_info=True)
        return outcome

    return {"ok": True, "handled": "ignored", "reason": "unsupported_update"}


async def deliver_telegram_job(
    session: AsyncSession,
    job: OutboxJob,
    settings: Settings,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> None:
    """Outbox handler for `telegram.send_card` and `telegram.edit_card`."""
    if not is_live_bot_enabled(settings):
        # Preview-only mode: treat cleanly as no-op if a job was enqueued without bot token
        logger.info("Skipping Telegram outbox job %s because TELEGRAM_BOT_TOKEN is unset.", job.id)
        return

    payload = job.payload_json or {}
    chat_id = payload.get("chat_id")
    anomaly_id_raw = payload.get("anomaly_id")
    if not isinstance(chat_id, int) or not anomaly_id_raw:
        raise NonRetryableJobError("Malformed Telegram outbox payload: missing chat_id/anomaly_id.")

    anomaly = await session.scalar(
        select(Anomaly).where(Anomaly.id == uuid.UUID(str(anomaly_id_raw)))
    )
    if anomaly is None:
        raise NonRetryableJobError("Target anomaly no longer exists for Telegram notification.")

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
    reply_markup = build_telegram_inline_keyboard(card)

    if job.job_type == OutboxJobType.TELEGRAM_EDIT_CARD.value and payload.get("message_id"):
        await _call_telegram_api(
            settings,
            "editMessageText",
            {
                "chat_id": chat_id,
                "message_id": int(payload["message_id"]),
                "text": card.card_text_ru,
                "reply_markup": reply_markup,
            },
            http_client=http_client,
        )
    else:
        await _call_telegram_api(
            settings,
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": card.card_text_ru,
                "reply_markup": reply_markup,
            },
            http_client=http_client,
        )


async def _run_dev_long_polling() -> None:
    cfg = Settings()
    if cfg.app_env == "production":
        raise SystemExit("Long-polling is local dev only; use Telegram webhook in production.")
    if not is_live_bot_enabled(cfg):
        raise SystemExit("Set TELEGRAM_BOT_TOKEN before running Telegram long-polling.")

    engine = build_async_engine(cfg)
    factory = build_session_factory(engine)
    offset = 0
    try:
        async with httpx.AsyncClient(timeout=35.0) as client:
            while True:
                data = await _call_telegram_api(
                    cfg,
                    "getUpdates",
                    {"offset": offset, "timeout": 25},
                    http_client=client,
                )
                for upd in data.get("result") or []:
                    if isinstance(upd, dict) and isinstance(upd.get("update_id"), int):
                        offset = max(offset, upd["update_id"] + 1)
                        async with factory() as session:
                            await process_telegram_update(
                                session,
                                update_payload=upd,
                                settings=cfg,
                                http_client=client,
                            )
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="AnomalyDesk Telegram HITL helper (dev polling)")
    parser.add_argument("--poll", action="store_true", help="Run local dev long-polling loop")
    args = parser.parse_args()
    if args.poll:
        asyncio.run(_run_dev_long_polling())


if __name__ == "__main__":
    main()
