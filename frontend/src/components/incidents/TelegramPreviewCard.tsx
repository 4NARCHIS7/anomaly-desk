import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError,
  createTelegramLink,
  executeHitlAction,
  fetchTelegramPreview,
  fetchTelegramStatus,
} from "../../api/client";
import type {
  HitlActionResponse,
  TelegramInlineButton,
  TelegramPreviewResponse,
  TelegramStatusResponse,
} from "../../api/types";
import { generateIdempotencyKey } from "../../lib/format";
import { useSandbox } from "../../lib/sandbox";
import { SkeletonBlock } from "../ui/Primitives";

/**
 * Authentic Telegram Night HITL Preview:
 * - Canvas #0E1621, header #17212B with circular AD avatar on #2B5278 and "бот" subtitle (#7F91A4).
 * - Incoming bot bubble #182533 with sharp top-left corner (rounded-xl rounded-tl-[4px]) and quiet HH:MM.
 * - Inline keyboard directly underneath (gap 4px), uniform #243447 buttons (hover #2D425A, #E8EEF4 text).
 */
export function TelegramPreviewCard({
  anomalyId,
  version,
  refreshTrigger,
  onActionSuccess,
  onConflictRefresh,
}: {
  anomalyId: string;
  version: number;
  refreshTrigger: number;
  onActionSuccess: (res: HitlActionResponse) => void;
  onConflictRefresh: () => void;
}) {
  const { session, ensureSandbox, clearSandbox } = useSandbox();
  const [preview, setPreview] = useState<TelegramPreviewResponse | null>(null);
  const [tgStatus, setTgStatus] = useState<TelegramStatusResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [busyBtn, setBusyBtn] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [feedbackMsg, setFeedbackMsg] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [deepLinkUrl, setDeepLinkUrl] = useState<string | null>(null);
  const [linking, setLinking] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const seqRef = useRef(0);

  const msgTime = useMemo(() => {
    const dt = new Date();
    return `${String(dt.getHours()).padStart(2, "0")}:${String(dt.getMinutes()).padStart(2, "0")}`;
  }, [anomalyId, version]);

  const loadData = useCallback(async () => {
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    const mySeq = ++seqRef.current;

    setLoading(true);
    setErrorMsg(null);
    try {
      const [prevRes, statusRes] = await Promise.all([
        fetchTelegramPreview(anomalyId, session?.token, ctrl.signal),
        fetchTelegramStatus(session?.token, ctrl.signal),
      ]);
      if (seqRef.current !== mySeq) return;
      setPreview(prevRes);
      setTgStatus(statusRes);
      setDeepLinkUrl(prevRes.deep_link_url ?? statusRes.deep_link_url ?? null);
    } catch (err) {
      if ((err as Error).name === "AbortError" || seqRef.current !== mySeq) return;
      if (err instanceof ApiError && err.isSandboxExpired) {
        void clearSandbox({ remote: false });
      }
      setErrorMsg(err instanceof Error ? err.message : "Не удалось загрузить Telegram Preview");
    } finally {
      if (seqRef.current === mySeq) {
        setLoading(false);
      }
    }
  }, [anomalyId, session?.token, clearSandbox]);

  useEffect(() => {
    void loadData();
    return () => {
      abortRef.current?.abort();
    };
  }, [loadData, version, refreshTrigger]);

  const handleClickButton = async (btn: TelegramInlineButton) => {
    if (btn.disabled || busyBtn !== null || !preview) return;
    setBusyBtn(btn.callback_data);
    setErrorMsg(null);
    setFeedbackMsg(null);
    try {
      const sbx = await ensureSandbox();
      const idemKey = generateIdempotencyKey(`tg_prev_${btn.target_status}`);
      const res = await executeHitlAction(
        preview.anomaly_id,
        {
          target_status: btn.target_status,
          expected_version: preview.version,
          idempotency_key: idemKey,
          actor: "sandbox_user",
          actor_channel: "telegram_preview",
          reason: reason.trim() || null,
          proposed_action: btn.proposed_action ?? null,
        },
        sbx.token,
        idemKey,
      );
      setReason("");
      setFeedbackMsg(
        res.cloned_from_base_id
          ? `CoW-клон обновлён (v${res.anomaly.version}) · Outbox: ${res.outbox_job_ids.length}`
          : `Статус обновлён (v${res.anomaly.version}) · Outbox: ${res.outbox_job_ids.length}`,
      );
      onActionSuccess(res);
    } catch (err) {
      if (err instanceof ApiError && err.isConflict) {
        setErrorMsg(`Конфликт версий (409): ${err.detail}. Карточка обновлена.`);
        onConflictRefresh();
      } else if (err instanceof ApiError && err.isSandboxExpired) {
        void clearSandbox({ remote: false });
        setErrorMsg("Сессия песочницы истекла — нажмите кнопку ещё раз.");
      } else {
        setErrorMsg(err instanceof Error ? err.message : "Ошибка выполнения HITL-действия");
      }
    } finally {
      setBusyBtn(null);
    }
  };

  const handleCreateDeepLink = async () => {
    setLinking(true);
    setErrorMsg(null);
    try {
      const sbx = await ensureSandbox();
      const res = await createTelegramLink(sbx.token);
      setDeepLinkUrl(res.deep_link_url);
      setFeedbackMsg(res.instructions_ru);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Не удалось создать Telegram deep-link");
    } finally {
      setLinking(false);
    }
  };

  // Deduplicate "0 write-токенов" notice if already present inside card_text_ru
  const showFooterNotice =
    preview?.blast_radius_notice_ru &&
    !preview.card_text_ru.toLowerCase().includes("write-токен");

  return (
    <div className="overflow-hidden rounded-xl bg-[#0E1621] text-[#E8EEF4]">
      {/* Authentic Telegram Night Header */}
      <div className="flex items-center justify-between gap-2 bg-[#17212B] px-3.5 py-2.5">
        <div className="flex items-center gap-2.5 min-w-0">
          <span
            aria-hidden="true"
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[#2B5278] text-[12px] font-bold text-[#E8EEF4] select-none"
          >
            AD
          </span>
          <div className="min-w-0 leading-tight">
            <div className="text-[13px] font-semibold text-[#E8EEF4] truncate">
              {tgStatus?.bot_username ? tgStatus.bot_username : "AnomalyDesk Bot"}
            </div>
            <div className="text-[11px] text-[#7F91A4]">бот</div>
          </div>
        </div>
        {tgStatus?.mode === "live_bot" && (
          <button
            type="button"
            disabled={linking}
            onClick={handleCreateDeepLink}
            className="ml-tg-btn !py-1 !px-2.5 !text-[11px] shrink-0"
          >
            {linking ? "…" : tgStatus.is_linked ? "Чат привязан" : "Открыть в TG ↗"}
          </button>
        )}
      </div>

      {/* Chat Canvas */}
      <div className="px-3 py-3 space-y-2">
        {loading && !preview ? (
          <div className="max-w-[92%] space-y-2 rounded-xl rounded-tl-[4px] bg-[#182533] p-3">
            <SkeletonBlock className="h-3.5 w-2/3 !bg-[#243447]" />
            <SkeletonBlock className="h-14 w-full !bg-[#243447]" />
          </div>
        ) : preview ? (
          <div className="max-w-[96%] sm:max-w-[90%]">
            {/* Incoming Bot Message Bubble */}
            <div className="rounded-xl rounded-tl-[4px] bg-[#182533] px-3.5 py-2.5 text-[12.5px] leading-[1.45] text-[#E8EEF4]">
              <div className="whitespace-pre-line">{preview.card_text_ru}</div>
              <div className="mt-1.5 flex items-center justify-end gap-2 text-[11px] text-[#6C7883] tabular-nums">
                {showFooterNotice && (
                  <span className="mr-auto text-[10.5px] text-[#7F91A4] leading-tight">
                    {preview.blast_radius_notice_ru}
                  </span>
                )}
                <span className="shrink-0">{msgTime}</span>
              </div>
            </div>

            {/* Authentic Inline Keyboard (4px gap below bubble) */}
            {preview.buttons.length > 0 ? (
              <div className="mt-1 grid grid-cols-1 gap-1 sm:grid-cols-2">
                {preview.buttons.map((btn) => {
                  const isBusy = busyBtn === btn.callback_data;
                  return (
                    <button
                      key={btn.callback_data}
                      type="button"
                      disabled={btn.disabled || busyBtn !== null}
                      onClick={() => void handleClickButton(btn)}
                      className="ml-tg-btn min-h-[40px] sm:min-h-[36px]"
                    >
                      <span>{isBusy ? "Выполняется…" : btn.label_ru}</span>
                    </button>
                  );
                })}
                {deepLinkUrl && deepLinkUrl.startsWith("https://t.me/") && (
                  <a
                    href={deepLinkUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="ml-tg-btn sm:col-span-2 min-h-[36px]"
                  >
                    <span>Открыть в Telegram</span>
                    <span aria-hidden="true" className="text-[#7F91A4]">↗</span>
                  </a>
                )}
              </div>
            ) : (
              <div className="mt-1 rounded-[8px] bg-[#182533] px-3 py-2 text-center text-[11px] text-[#7F91A4]">
                Статус: <span className="font-mono">{preview.status}</span> — переходы закрыты
              </div>
            )}
          </div>
        ) : null}

        {feedbackMsg && (
          <div className="rounded-[8px] bg-[#1C2D3D] px-3 py-1.5 text-[11px] text-[#C8DCEB]">
            {feedbackMsg}
          </div>
        )}
        {errorMsg && (
          <div className="rounded-[8px] bg-[#3A1E24] px-3 py-1.5 text-[11px] text-[#F5C2C7]">
            {errorMsg}
          </div>
        )}
      </div>

      {/* Slim Telegram-style Audit Comment Composer */}
      <div className="bg-[#17212B] px-3 py-2">
        <label htmlFor="hitl-reason-input" className="sr-only">
          Комментарий для журнала аудита (опционально)
        </label>
        <input
          id="hitl-reason-input"
          type="text"
          maxLength={240}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          placeholder="Комментарий к решению для аудита (необязательно)…"
          className="w-full rounded-lg bg-[#0E1621] px-3 py-2 text-[12px] text-[#E8EEF4] placeholder:text-[#6C7883] focus:outline-none focus:ring-1 focus:ring-[#2B5278]"
        />
      </div>
    </div>
  );
}
