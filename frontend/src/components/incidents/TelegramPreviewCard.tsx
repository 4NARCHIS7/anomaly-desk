import { useCallback, useEffect, useState } from "react";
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
import { IconExternalLink, IconSend, IconShieldCheck } from "../ui/Icons";
import { InlineAlert, SkeletonBlock } from "../ui/Primitives";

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

  const loadData = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const [prevRes, statusRes] = await Promise.all([
        fetchTelegramPreview(anomalyId, session?.token),
        fetchTelegramStatus(session?.token),
      ]);
      setPreview(prevRes);
      setTgStatus(statusRes);
      setDeepLinkUrl(prevRes.deep_link_url ?? statusRes.deep_link_url ?? null);
    } catch (err) {
      if (err instanceof ApiError && err.isSandboxExpired) {
        void clearSandbox({ remote: false });
      }
      setErrorMsg(err instanceof Error ? err.message : "Не удалось загрузить Telegram Preview");
    } finally {
      setLoading(false);
    }
  }, [anomalyId, session?.token, clearSandbox]);

  useEffect(() => {
    void loadData();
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
          ? `Применено в CoW-клоне песочницы (v${res.anomaly.version}), Outbox-задач: ${res.outbox_job_ids.length}.`
          : `Статус обновлён (v${res.anomaly.version}), Outbox-задач: ${res.outbox_job_ids.length}.`,
      );
      onActionSuccess(res);
    } catch (err) {
      if (err instanceof ApiError && err.isConflict) {
        setErrorMsg(`Конфликт версий (409): ${err.detail}. Карточка обновлена.`);
        onConflictRefresh();
      } else if (err instanceof ApiError && err.isSandboxExpired) {
        void clearSandbox({ remote: false });
        setErrorMsg("Сессия песочницы истекла — нажмите кнопку ещё раз для создания новой.");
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

  return (
    <div className="rounded-xl border border-slate-800/15 bg-[#0F172A] text-slate-100 shadow-sm overflow-hidden">
      {/* Telegram Bot Header */}
      <div className="flex items-center justify-between gap-2 border-b border-white/10 bg-[#172133] px-3.5 py-2.5">
        <div className="flex items-center gap-2 min-w-0">
          <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-sky-500/20 text-sky-300">
            <IconSend size={14} />
          </span>
          <div className="min-w-0">
            <div className="flex items-center gap-1.5">
              <span className="text-xs font-semibold text-white truncate">
                {tgStatus?.bot_username ? `@${tgStatus.bot_username}` : "AnomalyDesk HITL Bot"}
              </span>
              <span className="rounded bg-sky-500/20 px-1.5 py-0.2 text-[10px] font-medium text-sky-200">
                {tgStatus?.mode === "live_bot" ? "Live Bot + Preview" : "In-App Preview"}
              </span>
            </div>
            <div className="text-[10px] text-slate-400">
              Реальная ACID state machine PG 16 · Optimistic Lock · Outbox + SSE
            </div>
          </div>
        </div>
        {tgStatus?.mode === "live_bot" && (
          <button
            type="button"
            disabled={linking}
            onClick={handleCreateDeepLink}
            className="shrink-0 rounded-md border border-sky-400/30 bg-sky-500/15 px-2 py-1 text-[11px] font-medium text-sky-200 hover:bg-sky-500/25 disabled:opacity-50"
          >
            {linking ? "Создаю..." : tgStatus.is_linked ? "Чат привязан" : "Открыть в TG"}
          </button>
        )}
      </div>

      <div className="p-3.5 space-y-3">
        {loading && !preview ? (
          <div className="space-y-2">
            <SkeletonBlock className="h-4 w-2/3 bg-slate-700" />
            <SkeletonBlock className="h-16 w-full bg-slate-800" />
          </div>
        ) : preview ? (
          <>
            {/* Message Bubble */}
            <div className="rounded-lg border border-white/10 bg-[#1B263B] p-3 text-xs leading-5 text-slate-100 whitespace-pre-line font-sans">
              {preview.card_text_ru}
            </div>

            {/* Zero write-tokens safety notice */}
            <div className="flex items-start gap-2 rounded-lg border border-emerald-400/25 bg-emerald-500/10 px-2.5 py-2 text-[11px] text-emerald-200">
              <IconShieldCheck size={15} className="mt-0.5 shrink-0 text-emerald-300" />
              <span>{preview.blast_radius_notice_ru}</span>
            </div>

            {/* Optional audit reason */}
            <div>
              <label className="block text-[10px] font-medium text-slate-400 mb-1" htmlFor="hitl-reason-input">
                Комментарий для журнала аудита (опционально)
              </label>
              <input
                id="hitl-reason-input"
                type="text"
                maxLength={240}
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                placeholder="Например: Проверил габариты на складе, отправляем претензию"
                className="w-full rounded-lg border border-white/15 bg-slate-900/70 px-2.5 py-1.5 text-xs text-white placeholder:text-slate-500 focus:border-sky-400 focus:outline-none"
              />
            </div>

            {/* Real Inline Keyboard Buttons */}
            {preview.buttons.length > 0 ? (
              <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                {preview.buttons.map((btn) => {
                  const isBusy = busyBtn === btn.callback_data;
                  const isApprove = btn.target_status === "approved" || btn.target_status === "resolved";
                  return (
                    <button
                      key={btn.callback_data}
                      type="button"
                      disabled={btn.disabled || busyBtn !== null}
                      onClick={() => void handleClickButton(btn)}
                      className={`rounded-lg px-3 py-2 text-xs font-semibold transition-colors disabled:cursor-not-allowed disabled:opacity-45 ${
                        isApprove
                          ? "bg-emerald-500 text-slate-950 hover:bg-emerald-400"
                          : "border border-white/15 bg-white/10 text-slate-100 hover:bg-white/20"
                      }`}
                    >
                      {isBusy ? "Выполняется ACID-переход..." : btn.label_ru}
                    </button>
                  );
                })}
              </div>
            ) : (
              <div className="rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-center text-xs text-slate-300">
                Терминальный статус ({preview.status}) — дальнейшие переходы закрыты state machine.
              </div>
            )}

            {/* Optional Deep-Link URL */}
            {deepLinkUrl && deepLinkUrl.startsWith("https://t.me/") && (
              <a
                href={deepLinkUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="flex items-center justify-center gap-1.5 rounded-lg border border-sky-400/35 bg-sky-500/20 px-3 py-2 text-xs font-semibold text-sky-100 hover:bg-sky-500/30"
              >
                <span>Перейти в личный чат Telegram</span>
                <IconExternalLink size={13} />
              </a>
            )}
          </>
        ) : null}

        {feedbackMsg && (
          <div className="rounded-lg border border-emerald-400/30 bg-emerald-500/15 px-3 py-2 text-[11px] text-emerald-100">
            {feedbackMsg}
          </div>
        )}
        {errorMsg && <InlineAlert tone="crimson">{errorMsg}</InlineAlert>}
      </div>
    </div>
  );
}
