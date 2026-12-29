import { useCallback, useEffect, useRef, useState, type DragEvent } from "react";
import {
  ApiError,
  confirmSandboxBatch,
  fetchOverview,
  fetchSampleCsvBytes,
  rejectSandboxBatch,
  simulateSandboxAnomaly,
  uploadSandboxCsvRaw,
} from "../api/client";
import type {
  AnomalyListItem,
  ChannelCode,
  IngestBatchResponse,
  SampleCsvPreset,
  SimulateSandboxRequest,
  SimulateSandboxResponse,
} from "../api/types";
import {
  IconCheck,
  IconChevronRight,
  IconDownload,
  IconFlask,
  IconUpload,
  IconX,
} from "../components/ui/Icons";
import { Badge, Card, InlineAlert, SegmentedControl } from "../components/ui/Primitives";
import { formatCountdown, formatDateTimeRu, formatRub } from "../lib/format";
import {
  CHANNEL_BADGE_CLASSES,
  CHANNEL_LABELS,
  INGEST_STATUS_META,
  PROMO_LABELS,
  SAMPLE_CSV_PRESETS,
  SIMULATION_PRESETS,
} from "../lib/labels";
import { useSandbox } from "../lib/sandbox";

const UPLOAD_CHANNELS: readonly { value: ChannelCode; label: string }[] = [
  { value: "wb", label: "WB" },
  { value: "ozon", label: "Ozon" },
  { value: "b2b_1c", label: "B2B-Опт 1С" },
];

export function SandboxScreen({
  onOpenAnomaly,
  onSandboxMutated,
}: {
  onOpenAnomaly: (anomalyId: string) => void;
  onSandboxMutated: () => void;
}) {
  const { session, remainingSeconds, isCreating, ensureSandbox, clearSandbox } = useSandbox();
  const [overrideCount, setOverrideCount] = useState<number>(0);
  const [busySim, setBusySim] = useState<SimulateSandboxRequest["preset"] | null>(null);
  const [simResult, setSimResult] = useState<SimulateSandboxResponse | null>(null);

  const [busySample, setBusySample] = useState<SampleCsvPreset | null>(null);
  const [uploadChannel, setUploadChannel] = useState<ChannelCode>("wb");
  const [uploadingFile, setUploadingFile] = useState(false);
  const [dragActive, setDragActive] = useState(false);
  const [batches, setBatches] = useState<IngestBatchResponse[]>([]);
  const [busyBatchId, setBusyBatchId] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // Only read CoW override count when a sandbox ALREADY exists (preserves 0 DB writes on read-only view)
  const syncOverrideCount = useCallback(async () => {
    if (!session) {
      setOverrideCount(0);
      return;
    }
    try {
      const ov = await fetchOverview({ days: 7, sandboxToken: session.token });
      setOverrideCount(ov.sandbox_override_count);
    } catch (err) {
      if (err instanceof ApiError && err.isSandboxExpired) {
        void clearSandbox({ remote: false });
      }
    }
  }, [session, clearSandbox]);

  useEffect(() => {
    void syncOverrideCount();
  }, [syncOverrideCount]);

  const upsertBatch = (next: IngestBatchResponse) => {
    setBatches((prev) => {
      const idx = prev.findIndex((b) => b.batch_id === next.batch_id);
      if (idx === -1) return [next, ...prev].slice(0, 8);
      const copy = [...prev];
      copy[idx] = next;
      return copy;
    });
  };

  const handleSimulate = async (preset: SimulateSandboxRequest["preset"]) => {
    setBusySim(preset);
    setErrorMsg(null);
    try {
      const sbx = await ensureSandbox();
      const res = await simulateSandboxAnomaly(preset, sbx.token);
      setSimResult(res);
      setOverrideCount(res.override_row_count);
      onSandboxMutated();
    } catch (err) {
      if (err instanceof ApiError && err.isSandboxExpired) {
        void clearSandbox({ remote: false });
      }
      setErrorMsg(err instanceof Error ? err.message : "Ошибка симуляции аномалии");
    } finally {
      setBusySim(null);
    }
  };

  const handleRunSampleCsv = async (preset: SampleCsvPreset) => {
    setBusySample(preset);
    setErrorMsg(null);
    try {
      const sample = await fetchSampleCsvBytes(preset);
      const sbx = await ensureSandbox();
      const batch = await uploadSandboxCsvRaw({
        rawBody: sample.bytes,
        channelCode: sample.channelCode,
        filename: sample.filename,
        sandboxToken: sbx.token,
      });
      upsertBatch(batch);
      await syncOverrideCount();
      onSandboxMutated();
    } catch (err) {
      if (err instanceof ApiError && err.isSandboxExpired) {
        void clearSandbox({ remote: false });
      }
      setErrorMsg(err instanceof Error ? err.message : "Ошибка загрузки CSV-примера");
    } finally {
      setBusySample(null);
    }
  };

  const handleUploadRawFile = async (file: File) => {
    setUploadingFile(true);
    setErrorMsg(null);
    try {
      const sbx = await ensureSandbox();
      const batch = await uploadSandboxCsvRaw({
        rawBody: file,
        channelCode: uploadChannel,
        filename: file.name || "upload.csv",
        sandboxToken: sbx.token,
      });
      upsertBatch(batch);
      await syncOverrideCount();
      onSandboxMutated();
    } catch (err) {
      if (err instanceof ApiError && err.isSandboxExpired) {
        void clearSandbox({ remote: false });
      }
      setErrorMsg(err instanceof Error ? err.message : "Не удалось обработать CSV файл");
    } finally {
      setUploadingFile(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const handleBatchDecision = async (batchId: string, decision: "confirm" | "reject") => {
    if (!session) return;
    setBusyBatchId(batchId);
    setErrorMsg(null);
    try {
      const updated =
        decision === "confirm"
          ? await confirmSandboxBatch(batchId, session.token)
          : await rejectSandboxBatch(batchId, session.token);
      upsertBatch(updated);
      await syncOverrideCount();
      onSandboxMutated();
    } catch (err) {
      if (err instanceof ApiError && err.isSandboxExpired) {
        void clearSandbox({ remote: false });
      }
      setErrorMsg(err instanceof Error ? err.message : "Ошибка обновления статуса батча");
    } finally {
      setBusyBatchId(null);
    }
  };

  const handleDrop = (ev: DragEvent<HTMLDivElement>) => {
    ev.preventDefault();
    setDragActive(false);
    const file = ev.dataTransfer.files[0];
    if (file) {
      void handleUploadRawFile(file);
    }
  };

  const detectedSandboxAnomalies: readonly AnomalyListItem[] =
    simResult?.detected_anomalies ?? [];

  return (
    <div className="space-y-4">
      {/* Lazy Copy-on-Write Sandbox Status Header */}
      <Card className="p-4">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-start gap-3">
            <span
              className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border ${
                session
                  ? "border-indigo-200 bg-indigo-50 text-indigo-700"
                  : "border-emerald-200 bg-emerald-50 text-emerald-700"
              }`}
            >
              <IconFlask size={18} />
            </span>
            <div className="space-y-0.5">
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-sm sm:text-base font-bold text-slate-900">
                  Copy-on-Write Песочница и CSV-инжест
                </h1>
                {session ? (
                  <Badge tone="indigo">Активна · TTL {formatCountdown(remainingSeconds)}</Badge>
                ) : (
                  <Badge tone="emerald">Ленивый режим · 0 записей в БД</Badge>
                )}
              </div>
              <p className="text-xs text-slate-500">
                Базовые 90 дней read-only. Все симуляции и CSV пишутся только как дельты в{" "}
                <code className="font-mono text-slate-700">sandbox_overrides</code> и
                объединяются SQL CTE; TTL 60 мин, лимиты ≤ 2 МБ / 10 000 строк.
              </p>
            </div>
          </div>

          {session && (
            <div className="flex flex-wrap items-center gap-2 shrink-0">
              <Badge tone="slate" className="font-mono tabular-nums">
                CoW дельт: {overrideCount}
              </Badge>
              <button
                type="button"
                onClick={() => {
                  void clearSandbox().then(() => {
                    setSimResult(null);
                    setBatches([]);
                    setOverrideCount(0);
                    onSandboxMutated();
                  });
                }}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                <IconX size={13} />
                <span>Сбросить песочницу</span>
              </button>
            </div>
          )}
        </div>
      </Card>

      {errorMsg && <InlineAlert tone="crimson">{errorMsg}</InlineAlert>}

      {/* 1. Four 1-Click Anomaly Simulations */}
      <Card className="p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-bold text-slate-900">
              1-клик симуляция аномалий (CoW-инъекция + пересчёт детектора)
            </h2>
            <p className="text-xs text-slate-500">
              Меняет только контрольный срез в вашей песочнице; базовый датасет для других гостей
              остаётся нетронутым
            </p>
          </div>
          {isCreating && <Badge tone="indigo">Создаю песочницу…</Badge>}
        </div>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          {SIMULATION_PRESETS.map((preset) => {
            const isBusy = busySim === preset.id;
            return (
              <div
                key={preset.id}
                className="flex flex-col justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50/50 p-3.5"
              >
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span
                      className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-medium ${
                        CHANNEL_BADGE_CLASSES[preset.channel] ??
                        "bg-slate-100 text-slate-700 border-slate-200"
                      }`}
                    >
                      {CHANNEL_LABELS[preset.channel] ?? preset.channel}
                    </span>
                    <Badge tone="slate">{preset.invariant}</Badge>
                  </div>
                  <h3 className="text-[13px] font-bold text-slate-900">{preset.title}</h3>
                  <p className="text-xs text-slate-600 leading-5">{preset.summary}</p>
                </div>

                <button
                  type="button"
                  disabled={busySim !== null}
                  onClick={() => void handleSimulate(preset.id)}
                  className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-slate-900 px-3 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
                >
                  <IconFlask size={13} />
                  <span>{isBusy ? "Инъекция и SQL-скан…" : "Запустить симуляцию"}</span>
                </button>
              </div>
            );
          })}
        </div>

        {/* Simulation Outcome Banner + Quick Jump to Incident Drawer */}
        {simResult && (
          <div className="rounded-xl border border-indigo-200 bg-indigo-50/60 p-3.5 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs font-semibold text-indigo-950">
                {simResult.description_ru}
              </div>
              <Badge tone="indigo" className="font-mono tabular-nums">
                sandbox_overrides: {simResult.override_row_count} строк
              </Badge>
            </div>

            {detectedSandboxAnomalies.length > 0 && (
              <div className="space-y-1.5">
                <div className="text-[11px] font-medium text-indigo-900">
                  Обнаруженные инциденты песочницы (нажмите, чтобы открыть карточку и Telegram HITL):
                </div>
                <div className="grid grid-cols-1 gap-1.5">
                  {detectedSandboxAnomalies.map((an) => (
                    <button
                      key={an.id}
                      type="button"
                      onClick={() => onOpenAnomaly(an.id)}
                      className="flex items-center justify-between gap-2 rounded-lg border border-indigo-200 bg-white px-3 py-2 text-left text-xs hover:bg-indigo-50"
                    >
                      <div className="min-w-0">
                        <div className="font-semibold text-slate-900 truncate">{an.title_ru}</div>
                        <div className="text-[11px] text-slate-500">
                          {CHANNEL_LABELS[an.channel_code] ?? an.channel_code} ·{" "}
                          {an.invariant_code ?? an.anomaly_kind} ·{" "}
                          <span className="font-mono font-semibold text-rose-700 tabular-nums">
                            {formatRub(an.estimated_impact_rub, { showSign: true })}
                          </span>
                        </div>
                      </div>
                      <span className="inline-flex items-center gap-0.5 font-semibold text-indigo-700 shrink-0">
                        <span>Открыть</span>
                        <IconChevronRight size={14} />
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </Card>

      {/* 2. One-Click Sample CSV Presets + Custom Raw-Byte Uploader */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        {/* Sample CSV Presets */}
        <Card className="p-4 space-y-3 xl:col-span-7">
          <div>
            <h2 className="text-sm font-bold text-slate-900">
              Готовые RF CSV-примеры (2-tier Circuit Breaker + UTF-8 / cp1251)
            </h2>
            <p className="text-xs text-slate-500">
              Проверьте <code className="font-mono">hard_blocked</code> на битом прайсе B2B и{" "}
              <code className="font-mono">soft_quarantine</code> на промо-пике 11.11 в 1 клик
            </p>
          </div>

          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            {SAMPLE_CSV_PRESETS.map((sample) => {
              const isBusy = busySample === sample.id;
              return (
                <div
                  key={sample.id}
                  className="flex flex-col justify-between gap-2.5 rounded-xl border border-slate-200 bg-white p-3"
                >
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center justify-between gap-1">
                      <span
                        className={`inline-flex items-center rounded-md border px-1.5 py-0.5 text-[10px] font-medium ${
                          CHANNEL_BADGE_CLASSES[sample.channel] ??
                          "bg-slate-100 text-slate-700 border-slate-200"
                        }`}
                      >
                        {CHANNEL_LABELS[sample.channel] ?? sample.channel}
                      </span>
                      <Badge tone={sample.tone}>{sample.expectedOutcome}</Badge>
                    </div>
                    <div className="text-xs font-bold text-slate-900">{sample.title}</div>
                    <div className="font-mono text-[10px] text-slate-500">{sample.encoding}</div>
                  </div>

                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      disabled={busySample !== null}
                      onClick={() => void handleRunSampleCsv(sample.id)}
                      className="flex-1 rounded-lg bg-indigo-600 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
                    >
                      {isBusy ? "Загружаю…" : "Загрузить в песочницу"}
                    </button>
                    <a
                      href={`/api/v1/sandboxes/sample-csv/${sample.id}`}
                      download
                      title="Скачать пример CSV на диск"
                      className="inline-flex items-center justify-center rounded-lg border border-slate-200 bg-slate-50 p-1.5 text-slate-700 hover:bg-slate-100"
                    >
                      <IconDownload size={14} />
                    </a>
                  </div>
                </div>
              );
            })}
          </div>
        </Card>

        {/* Custom Raw-Byte CSV Upload */}
        <Card className="p-4 space-y-3 xl:col-span-5">
          <div>
            <h2 className="text-sm font-bold text-slate-900">
              Загрузить свой CSV (сырые байты, UTF-8 / cp1251)
            </h2>
            <p className="text-xs text-slate-500">
              Потоковая отправка <code className="font-mono">Content-Type: text/csv</code> без
              multipart · жёсткий лимит 2 МБ / 10 000 строк
            </p>
          </div>

          <div className="space-y-2">
            <div className="text-[11px] font-medium text-slate-600">Целевой канал:</div>
            <SegmentedControl
              ariaLabel="Канал для загрузки CSV"
              options={UPLOAD_CHANNELS}
              value={uploadChannel}
              onChange={setUploadChannel}
            />
          </div>

          <div
            onDragOver={(ev) => {
              ev.preventDefault();
              setDragActive(true);
            }}
            onDragLeave={() => setDragActive(false)}
            onDrop={handleDrop}
            className={`flex flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed p-6 text-center transition-colors ${
              dragActive
                ? "border-indigo-500 bg-indigo-50/70"
                : "border-slate-300 bg-slate-50/60 hover:border-slate-400"
            }`}
          >
            <span className="flex h-10 w-10 items-center justify-center rounded-full bg-white border border-slate-200 text-indigo-600 shadow-xs">
              <IconUpload size={18} />
            </span>
            <div className="text-xs font-semibold text-slate-800">
              Перетащите CSV сюда или выберите файл
            </div>
            <p className="text-[11px] text-slate-500">
              Поддерживаются UTF-8, UTF-8 BOM, Windows-1251 (1С / Excel РФ), разделители{" "}
              <code className="font-mono">,</code> и <code className="font-mono">;</code>
            </p>
            <input
              ref={fileInputRef}
              type="file"
              accept=".csv,text/csv"
              disabled={uploadingFile}
              onChange={(ev) => {
                const file = ev.target.files?.[0];
                if (file) void handleUploadRawFile(file);
              }}
              className="sr-only"
              id="raw-csv-file-input"
            />
            <label
              htmlFor="raw-csv-file-input"
              className="mt-1 cursor-pointer rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-semibold text-slate-800 hover:bg-slate-50"
            >
              {uploadingFile ? "Загрузка и валидация…" : "Выбрать .csv файл"}
            </label>
          </div>
        </Card>
      </div>

      {/* 3. Ingest Batches & 2-Tier Circuit Breaker Decision Panel */}
      {batches.length > 0 && (
        <Card className="p-4 space-y-3">
          <h2 className="text-sm font-bold text-slate-900">
            Результаты инжеста и 2-уровневый Circuit Breaker
          </h2>

          <div className="space-y-3">
            {batches.map((b) => {
              const stMeta = INGEST_STATUS_META[b.status] ?? {
                label: b.status,
                tone: "slate" as const,
              };
              const isSoft = b.status === "soft_quarantine";
              const isBusy = busyBatchId === b.batch_id;
              return (
                <div
                  key={b.batch_id}
                  className="rounded-xl border border-slate-200 bg-slate-50/50 p-3.5 space-y-2.5"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Badge tone={stMeta.tone}>{stMeta.label}</Badge>
                        <span
                          className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-medium ${
                            CHANNEL_BADGE_CLASSES[b.channel_code] ??
                            "bg-slate-100 text-slate-700 border-slate-200"
                          }`}
                        >
                          {CHANNEL_LABELS[b.channel_code] ?? b.channel_code}
                        </span>
                        <span className="font-mono text-xs font-semibold text-slate-900">
                          {b.filename}
                        </span>
                        <Badge tone="slate">{b.detected_encoding}</Badge>
                        {b.promo_context && (
                          <Badge tone="amber">
                            Промо РФ: {PROMO_LABELS[b.promo_context] ?? b.promo_context}
                          </Badge>
                        )}
                        {b.is_duplicate && <Badge tone="slate">Идемпотентный дубль SHA-256</Badge>}
                      </div>
                      <div className="text-[11px] text-slate-500 tabular-nums">
                        Строк: {b.row_count} (принято {b.accepted_rows}, отклонено {b.rejected_rows}
                        ) · {formatDateTimeRu(b.created_at)}
                      </div>
                    </div>

                    {isSoft && (
                      <div className="flex items-center gap-2 shrink-0">
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => void handleBatchDecision(b.batch_id, "confirm")}
                          className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
                        >
                          <IconCheck size={13} />
                          <span>{isBusy ? "…" : "Подтвердить"}</span>
                        </button>
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => void handleBatchDecision(b.batch_id, "reject")}
                          className="inline-flex items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-semibold text-rose-800 hover:bg-rose-100 disabled:opacity-50"
                        >
                          <IconX size={13} />
                          <span>Отклонить</span>
                        </button>
                      </div>
                    )}
                  </div>

                  {/* Breaker Violations */}
                  {b.breaker_reasons.length > 0 && (
                    <div className="space-y-1">
                      {b.breaker_reasons.map((v, idx) => (
                        <div
                          key={idx}
                          className={`rounded-lg border px-3 py-2 text-xs ${
                            v.tier === "hard_blocked"
                              ? "border-rose-200 bg-rose-50/80 text-rose-950"
                              : "border-amber-200 bg-amber-50/80 text-amber-950"
                          }`}
                        >
                          <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] font-semibold">
                            <span>{v.rule_code}</span>
                            {v.row_number != null && <span>строка #{v.row_number}</span>}
                            {v.field && <span>поле: {v.field}</span>}
                          </div>
                          <div className="mt-0.5 leading-5">{v.detail}</div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </Card>
      )}
    </div>
  );
}
