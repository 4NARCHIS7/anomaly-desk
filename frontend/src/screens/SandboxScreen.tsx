import { useCallback, useEffect, useRef, useState, type DragEvent } from "react";
import {
  ApiError,
  confirmSandboxBatch,
  fetchSampleCsvBytes,
  fetchSandboxBatches,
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
} from "../api/types";
import {
  IconCheck,
  IconChevronRight,
  IconDownload,
  IconFlask,
  IconUpload,
  IconX,
} from "../components/ui/Icons";
import { Badge, InlineAlert, SegmentedControl } from "../components/ui/Primitives";
import { formatCountdown, formatDateTimeRu, formatRub, pluralRu } from "../lib/format";
import {
  CHANNEL_DOT_COLORS,
  CHANNEL_LABELS,
  CHANNEL_MONO_LABELS,
  INGEST_STATUS_META,
  PROMO_LABELS,
  SAMPLE_CSV_PRESETS,
  SIMULATION_PRESETS,
  formatWarehouseRu,
} from "../lib/labels";
import { useSandbox } from "../lib/sandbox";

const UPLOAD_CHANNELS: readonly { value: ChannelCode; label: string }[] = [
  { value: "wb", label: "WB" },
  { value: "ozon", label: "Ozon" },
  { value: "b2b_1c", label: "B2B-Опт 1С" },
];

const PIPELINE_STEPS = [
  "Сценарий",
  "CoW-дифф",
  "₽-эффект",
  "TG HITL",
  "Аудит",
] as const;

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
  const [simHeadline, setSimHeadline] = useState<string | null>(null);
  const [detectedAnomalies, setDetectedAnomalies] = useState<AnomalyListItem[]>([]);

  const [busySample, setBusySample] = useState<SampleCsvPreset | null>(null);
  const [uploadChannel, setUploadChannel] = useState<ChannelCode>("wb");
  const [uploadingFile, setUploadingFile] = useState(false);
  const [dragActive, setDragActive] = useState(false);
  const [batches, setBatches] = useState<IngestBatchResponse[]>([]);
  const [busyBatchId, setBusyBatchId] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [uploadErrorMsg, setUploadErrorMsg] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const syncSeqRef = useRef(0);

  const syncSandboxState = useCallback(
    async (
      tokenOverride?: string | null,
      opts?: { duplicateBatchId?: string | null; signal?: AbortSignal },
    ) => {
      const seq = ++syncSeqRef.current;
      const effectiveToken = tokenOverride !== undefined ? tokenOverride : (session?.token ?? null);
      if (!effectiveToken) {
        setOverrideCount(0);
        setBatches([]);
        setDetectedAnomalies([]);
        setSimHeadline(null);
        return;
      }
      try {
        const state = await fetchSandboxBatches(effectiveToken, opts?.signal);
        if (seq !== syncSeqRef.current) return;
        setOverrideCount(state.override_row_count);
        setDetectedAnomalies(state.detected_anomalies);
        const dupId = opts?.duplicateBatchId ?? null;
        setBatches(
          state.batches.map((b) => (dupId && b.batch_id === dupId ? { ...b, is_duplicate: true } : b)),
        );
      } catch (err) {
        if ((err as Error).name === "AbortError") return;
        if (err instanceof ApiError && err.isSandboxExpired) {
          void clearSandbox({ remote: false });
        }
      }
    },
    [session?.token, clearSandbox],
  );

  useEffect(() => {
    const ctrl = new AbortController();
    void syncSandboxState(session?.token ?? null, { signal: ctrl.signal });
    return () => ctrl.abort();
  }, [session?.token, syncSandboxState]);

  const upsertBatch = (next: IngestBatchResponse) => {
    setBatches((prev) => {
      const idx = prev.findIndex((b) => b.batch_id === next.batch_id);
      if (idx === -1) return [next, ...prev];
      const copy = [...prev];
      copy[idx] = next;
      return copy;
    });
  };

  const handleSimulate = async (preset: SimulateSandboxRequest["preset"]) => {
    setBusySim(preset);
    setErrorMsg(null);
    setUploadErrorMsg(null);
    try {
      const sbx = await ensureSandbox();
      const res = await simulateSandboxAnomaly(preset, sbx.token);
      syncSeqRef.current += 1;
      setSimHeadline(res.description_ru);
      setOverrideCount(res.override_row_count);
      setDetectedAnomalies(res.detected_anomalies);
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
    setUploadErrorMsg(null);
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
      setSimHeadline(null);
      setDetectedAnomalies(batch.detected_anomalies);
      await syncSandboxState(sbx.token, {
        duplicateBatchId: batch.is_duplicate ? batch.batch_id : null,
      });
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
    setUploadErrorMsg(null);
    try {
      const sbx = await ensureSandbox();
      const batch = await uploadSandboxCsvRaw({
        rawBody: file,
        channelCode: uploadChannel,
        filename: file.name || "upload.csv",
        sandboxToken: sbx.token,
      });
      upsertBatch(batch);
      setSimHeadline(null);
      setDetectedAnomalies(batch.detected_anomalies);
      await syncSandboxState(sbx.token, {
        duplicateBatchId: batch.is_duplicate ? batch.batch_id : null,
      });
      onSandboxMutated();
    } catch (err) {
      if (err instanceof ApiError && err.isSandboxExpired) {
        void clearSandbox({ remote: false });
      }
      setUploadErrorMsg(err instanceof Error ? err.message : "Не удалось обработать CSV файл");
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
      setDetectedAnomalies(updated.detected_anomalies);
      await syncSandboxState(session.token);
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
    if (file) void handleUploadRawFile(file);
  };

  const detected: readonly AnomalyListItem[] = detectedAnomalies;
  const activeStep =
    detected.length > 0 ? 2 : overrideCount > 0 || batches.length > 0 ? 1 : 0;

  return (
    <div className="space-y-3">
      {/* Header Strip */}
      <section className="ml-sheet px-4 py-3 flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-start gap-2.5 min-w-0">
          <IconFlask size={17} className="mt-0.5 text-[#0D4F55]" />
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-[15px] font-bold text-[#141413]">
                Песочница и CSV-инжест
              </h1>
              {session ? (
                <Badge tone="indigo">
                  Активна · TTL <span className="font-mono">{formatCountdown(remainingSeconds)}</span>
                </Badge>
              ) : (
                <Badge tone="emerald">
                  Ленивый режим · <span className="font-mono">0 записей</span>
                </Badge>
              )}
              {isCreating && <Badge tone="indigo">Создаю…</Badge>}
            </div>
            <p className="text-[12px] text-[#52504A] mt-0.5">
              Базовые 90 дней read-only. Изменения пишутся как дельты в{" "}
              <code className="font-mono text-[#141413]">sandbox_overrides</code> и объединяются SQL CTE (TTL 60 мин, ≤ 2 МБ / 10 000 строк).
            </p>
          </div>
        </div>

        {session && (
          <button
            type="button"
            onClick={() => {
              void clearSandbox().then(() => {
                setSimHeadline(null);
                setDetectedAnomalies([]);
                setBatches([]);
                setOverrideCount(0);
                setUploadErrorMsg(null);
                onSandboxMutated();
              });
            }}
            className="ml-btn ml-btn-ghost ml-touch self-start sm:self-center shrink-0"
          >
            <IconX size={13} />
            <span>Сбросить песочницу</span>
          </button>
        )}
      </section>

      {errorMsg && <InlineAlert tone="crimson">{errorMsg}</InlineAlert>}

      {/* Linear flow indicator */}
      <div className="ml-sheet px-4 py-2 flex flex-wrap items-center gap-2 text-[11px]">
        {PIPELINE_STEPS.map((label, idx) => (
          <div key={label} className="inline-flex items-center gap-2">
            <span
              className={`font-medium ${
                idx <= activeStep ? "text-[#0D4F55] font-semibold" : "text-[#78756D]"
              }`}
            >
              <span className="font-mono mr-1">{idx + 1}.</span>
              {label}
            </span>
            {idx < PIPELINE_STEPS.length - 1 && (
              <span aria-hidden="true" className="text-[#C9C6BC]">→</span>
            )}
          </div>
        ))}
      </div>

      {/* 2-Column 5 / 7 Split */}
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
        {/* LEFT (5): 1-click Scenarios + Sample CSV + Slim Dropzone */}
        <div className="space-y-3 xl:col-span-5">
          {/* 1-click anomaly scenarios (compact table list) */}
          <section className="ml-sheet overflow-hidden">
            <div className="ml-sheet-head !py-2.5">
              <div className="flex items-baseline justify-between gap-2">
                <h2 className="text-[13px] font-bold text-[#141413]">
                  1-клик сценарии аномалий
                </h2>
                <span className="ml-mono-token">CoW · SQL-скан</span>
              </div>
            </div>
            <div className="divide-y divide-[#E2E0D8]">
              {SIMULATION_PRESETS.map((preset) => {
                const isBusy = busySim === preset.id;
                return (
                  <div
                    key={preset.id}
                    className="flex items-center justify-between gap-3 px-4 py-2.5 hover:bg-[#F8F7F3] transition-colors"
                  >
                    <div className="min-w-0 space-y-0.5">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="inline-flex items-center gap-1 font-mono text-[10px] font-semibold text-[#52504A]">
                          <span
                            className="h-1.5 w-1.5 rounded-full"
                            style={{ backgroundColor: CHANNEL_DOT_COLORS[preset.channel] ?? "#78756D" }}
                          />
                          {CHANNEL_MONO_LABELS[preset.channel] ?? preset.channel}
                        </span>
                        <span className="ml-mono-token">{preset.invariant}</span>
                      </div>
                      <div className="text-[12.5px] font-semibold text-[#141413] leading-tight">
                        {preset.title}
                      </div>
                      <p className="text-[11px] text-[#52504A] leading-snug">{preset.summary}</p>
                    </div>
                    <button
                      type="button"
                      disabled={busySim !== null}
                      onClick={() => void handleSimulate(preset.id)}
                      className="ml-btn ml-btn-primary ml-btn-sm shrink-0 min-h-[36px] md:min-h-0"
                    >
                      {isBusy ? "Скан…" : "Запустить"}
                    </button>
                  </div>
                );
              })}
            </div>
          </section>

          {/* 1-click Sample CSV presets (compact table list) */}
          <section className="ml-sheet overflow-hidden">
            <div className="ml-sheet-head !py-2.5">
              <div className="flex items-baseline justify-between gap-2">
                <h2 className="text-[13px] font-bold text-[#141413]">
                  Эталонные CSV-примеры РФ
                </h2>
                <span className="ml-mono-token">UTF-8 / cp1251</span>
              </div>
            </div>
            <div className="divide-y divide-[#E2E0D8]">
              {SAMPLE_CSV_PRESETS.map((sample) => {
                const isBusy = busySample === sample.id;
                return (
                  <div
                    key={sample.id}
                    className="flex items-center justify-between gap-2 px-4 py-2.5 hover:bg-[#F8F7F3] transition-colors"
                  >
                    <div className="min-w-0 space-y-0.5">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="inline-flex items-center gap-1 font-mono text-[10px] font-semibold text-[#52504A]">
                          <span
                            className="h-1.5 w-1.5 rounded-full"
                            style={{ backgroundColor: CHANNEL_DOT_COLORS[sample.channel] ?? "#78756D" }}
                          />
                          {CHANNEL_MONO_LABELS[sample.channel] ?? sample.channel}
                        </span>
                        <Badge tone={sample.tone}>
                          <span>{sample.expectedOutcome}</span>
                          <span className="font-mono text-[10px] opacity-80">· {sample.token}</span>
                        </Badge>
                      </div>
                      <div className="text-[12.5px] font-medium text-[#141413] leading-tight">
                        {sample.title}
                      </div>
                      <div className="ml-mono-token">{sample.encoding}</div>
                    </div>
                    <div className="flex items-center gap-1 shrink-0">
                      <button
                        type="button"
                        disabled={busySample !== null}
                        onClick={() => void handleRunSampleCsv(sample.id)}
                        className="ml-btn ml-btn-ghost ml-btn-sm min-h-[36px] md:min-h-0"
                      >
                        {isBusy ? "…" : "Загрузить"}
                      </button>
                      <a
                        href={`/api/v1/sandboxes/sample-csv/${sample.id}`}
                        download
                        title="Скачать пример CSV"
                        aria-label={`Скачать ${sample.title}`}
                        className="ml-btn ml-btn-ghost ml-btn-sm ml-touch !px-1.5"
                      >
                        <IconDownload size={13} />
                      </a>
                    </div>
                  </div>
                );
              })}
            </div>
          </section>

          {/* Slim Raw-Byte Dropzone */}
          <section className="ml-sheet p-4 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-[13px] font-bold text-[#141413]">Свой CSV (raw bytes)</h2>
              <SegmentedControl
                ariaLabel="Канал для загрузки CSV"
                options={UPLOAD_CHANNELS}
                value={uploadChannel}
                onChange={setUploadChannel}
                size="xs"
              />
            </div>

            <div
              onDragOver={(ev) => {
                ev.preventDefault();
                setDragActive(true);
              }}
              onDragLeave={() => setDragActive(false)}
              onDrop={handleDrop}
              className={`flex flex-col sm:flex-row items-center justify-between gap-3 border border-dashed px-3.5 py-3 transition-colors ${
                dragActive
                  ? "border-[#0D4F55] bg-[#E6EFEF]"
                  : "border-[#C9C6BC] bg-[#F8F7F3] hover:border-[#0D4F55]"
              }`}
            >
              <div className="flex items-center gap-2.5 min-w-0">
                <IconUpload size={16} className="text-[#0D4F55]" />
                <div className="text-[11px] text-[#52504A] leading-snug">
                  <div className="font-semibold text-[#141413]">Перетащите .csv или выберите</div>
                  <div>UTF-8 / BOM / cp1251 · разделители <code className="font-mono">,</code> и <code className="font-mono">;</code> · ≤ 2 МБ</div>
                </div>
              </div>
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
                className="ml-btn ml-btn-ghost ml-btn-sm shrink-0 cursor-pointer min-h-[36px] md:min-h-0"
              >
                {uploadingFile ? "Загрузка…" : "Выбрать файл"}
              </label>
            </div>

            {uploadErrorMsg && <InlineAlert tone="crimson">{uploadErrorMsg}</InlineAlert>}
          </section>
        </div>

        {/* RIGHT (7): Visual CoW Diff + 2-tier Circuit Breaker Results */}
        <div className="space-y-3 xl:col-span-7">
          {/* Visual CoW Diff: База 90д ↔ Дельта песочницы */}
          <section className="ml-sheet overflow-hidden">
            <div className="ml-sheet-head !py-2.5">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h2 className="text-[13px] font-bold text-[#141413]">
                  CoW-дифф: База 90 дн. ↔ Дельта песочницы
                </h2>
                <span className="ml-mono-token">
                  {session ? `session ${session.sandboxId.slice(0, 8)}…` : "read-only view"}
                </span>
              </div>
            </div>

            <div className="ml-hairline-grid !border-x-0 !border-t-0 grid-cols-1 sm:grid-cols-2">
              <div className="bg-white p-3.5 space-y-1">
                <div className="ml-kicker">База 90 дн. · Immutable</div>
                <div className="text-[20px] font-bold text-[#141413] tabular-nums">
                  read-only
                </div>
                <p className="text-[11px] text-[#52504A] leading-snug">
                  WB · Ozon · B2B-Опт 1С. Общий эталонный срез остаётся нетронутым для всех остальных сессий.
                </p>
              </div>
              <div className="bg-[#F8F7F3] p-3.5 space-y-1">
                <div className="ml-kicker">sandbox_overrides · Дельта</div>
                <div className="flex items-baseline gap-2">
                  <span
                    className={`text-[20px] font-bold tabular-nums ${
                      overrideCount > 0 ? "text-[#0D4F55]" : "text-[#78756D]"
                    }`}
                  >
                    {overrideCount > 0 ? `+${overrideCount}` : "0"}{" "}
                    {pluralRu(overrideCount, "строка", "строки", "строк")}
                  </span>
                  <span className="ml-mono-token">
                    {overrideCount > 0 ? "SQL CTE merged" : "не изменено"}
                  </span>
                </div>
                <p className="text-[11px] text-[#52504A] leading-snug">
                  {session
                    ? "Аналитика объединяет базу и ваши дельты через CTE без копирования таблицы фактов."
                    : "Нажмите любой сценарий или загрузите CSV слева — дельта появится здесь."}
                </p>
              </div>
            </div>

            {/* Detected CoW Anomalies (from CSV ingest, 1-click simulation, or persisted sandbox) */}
            {detected.length > 0 || simHeadline || overrideCount > 0 ? (
              <div className="p-4 space-y-2.5">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <div className="text-[12.5px] font-semibold text-[#141413]">
                    {simHeadline ??
                      (detected.length > 0
                        ? `Найдено в песочнице CoW: ${detected.length} ${pluralRu(detected.length, "инцидент", "инцидента", "инцидентов")}`
                        : "Дельта песочницы применена к базовым 90 дням")}
                  </div>
                  <span className="ml-mono-token tabular-nums">
                    {overrideCount} {pluralRu(overrideCount, "строка", "строки", "строк")}
                  </span>
                </div>

                {detected.length > 0 ? (
                  <div className="divide-y divide-[#E2E0D8] border-y border-[#E2E0D8]">
                    {detected.map((an) => (
                      <button
                        key={an.id}
                        type="button"
                        onClick={() => onOpenAnomaly(an.id)}
                        className="flex w-full items-center justify-between gap-2 py-2.5 text-left hover:bg-[#F8F7F3] transition-colors cursor-pointer"
                      >
                        <div className="min-w-0">
                          <div className="text-[12.5px] font-semibold text-[#141413]">
                            {an.title_ru}
                          </div>
                          <div className="flex flex-wrap items-center gap-2 text-[11px] text-[#52504A]">
                            <span className="font-mono">
                              {CHANNEL_MONO_LABELS[an.channel_code] ?? an.channel_code}
                            </span>
                            {an.warehouse_code && (
                              <span>{formatWarehouseRu(an.warehouse_code)}</span>
                            )}
                            <span className="ml-mono-token">
                              {an.is_abstention ? "abstention" : (an.invariant_code ?? an.anomaly_kind)}
                            </span>
                            {an.is_abstention ? (
                              <span className="text-[#78756D]">данных недостаточно</span>
                            ) : (
                              <span className="font-semibold text-[#B42318] tabular-nums">
                                {formatRub(an.estimated_impact_rub, { showSign: true })}
                              </span>
                            )}
                          </div>
                        </div>
                        <span className="inline-flex items-center gap-0.5 text-[12px] font-semibold text-[#0D4F55] shrink-0">
                          Открыть
                          <IconChevronRight size={14} />
                        </span>
                      </button>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-[#52504A]">
                    Новых инцидентов поверх базовых дельтой не сформировано.
                  </p>
                )}
              </div>
            ) : (
              <div className="p-4 text-[12px] text-[#78756D]">
                Запустите сценарий или загрузите CSV слева, чтобы увидеть diff дельт, найденные аномалии и перейти к карточке расследования.
              </div>
            )}
          </section>

          {/* 2-Tier Circuit Breaker Batch Log */}
          <section className="ml-sheet overflow-hidden">
            <div className="ml-sheet-head !py-2.5">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h2 className="text-[13px] font-bold text-[#141413]">
                  Журнал инжеста · 2-уровневый Circuit Breaker
                </h2>
                <span className="ml-mono-token tabular-nums">
                  {batches.length} {pluralRu(batches.length, "батч", "батча", "батчей")}
                </span>
              </div>
            </div>

            {batches.length === 0 ? (
              <div className="px-4 py-6 text-[12px] text-[#78756D]">
                Загрузите один из эталонных CSV слева (например, битый прайс B2B 1С или промо 11.11), чтобы проверить блокировку{" "}
                <code className="font-mono text-[#141413]">hard_blocked</code> и мягкий карантин{" "}
                <code className="font-mono text-[#141413]">soft_quarantine</code>.
              </div>
            ) : (
              <div className="divide-y divide-[#E2E0D8]">
                {batches.map((b) => {
                  const stMeta = INGEST_STATUS_META[b.status] ?? {
                    label: b.status,
                    token: b.status,
                    tone: "slate" as const,
                  };
                  const isSoft = b.status === "soft_quarantine";
                  const isBusy = busyBatchId === b.batch_id;
                  return (
                    <div key={b.batch_id} className="p-4 space-y-2.5">
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="space-y-1 min-w-0">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <Badge tone={stMeta.tone}>
                              <span>{stMeta.label}</span>
                              <span className="font-mono text-[10px] opacity-80">· {stMeta.token}</span>
                            </Badge>
                            <span className="ml-badge ml-badge-neutral font-mono">
                              <span
                                className="h-1.5 w-1.5 rounded-full"
                                style={{ backgroundColor: CHANNEL_DOT_COLORS[b.channel_code] ?? "#78756D" }}
                              />
                              {CHANNEL_LABELS[b.channel_code] ?? b.channel_code}
                            </span>
                            <span className="font-mono text-[11px] font-semibold text-[#141413]">
                              {b.filename}
                            </span>
                            <span className="ml-mono-token">{b.detected_encoding}</span>
                            {b.promo_context && (
                              <Badge tone="amber">
                                Промо {PROMO_LABELS[b.promo_context] ?? b.promo_context}
                              </Badge>
                            )}
                            {b.is_duplicate && <Badge tone="slate">дубль SHA-256</Badge>}
                          </div>
                          <div className="text-[11px] text-[#52504A] tabular-nums">
                            Строк: {b.row_count} (принято {b.accepted_rows}, отклонено {b.rejected_rows}) ·{" "}
                            {formatDateTimeRu(b.created_at)}
                          </div>
                        </div>

                        {isSoft && (
                          <div className="flex items-center gap-1.5 shrink-0">
                            <button
                              type="button"
                              disabled={isBusy}
                              onClick={() => void handleBatchDecision(b.batch_id, "confirm")}
                              className="ml-btn ml-btn-primary ml-btn-sm min-h-[38px] md:min-h-0"
                            >
                              <IconCheck size={12} />
                              <span>{isBusy ? "…" : "Подтвердить"}</span>
                            </button>
                            <button
                              type="button"
                              disabled={isBusy}
                              onClick={() => void handleBatchDecision(b.batch_id, "reject")}
                              className="ml-btn ml-btn-danger ml-btn-sm min-h-[38px] md:min-h-0"
                            >
                              <IconX size={12} />
                              <span>Отклонить</span>
                            </button>
                          </div>
                        )}
                      </div>

                      {b.breaker_reasons.length > 0 && (
                        <div className="space-y-1.5">
                          {b.breaker_reasons.map((v, idx) => (
                            <div
                              key={idx}
                              className={`ml-alert ${
                                v.tier === "hard_blocked" ? "ml-alert-loss" : "ml-alert-warn"
                              }`}
                            >
                              <div className="flex flex-wrap items-center gap-2 font-mono text-[10.5px] font-semibold">
                                <span>{v.rule_code}</span>
                                {v.row_number != null && <span>строка #{v.row_number}</span>}
                                {v.field && <span>поле: {v.field}</span>}
                              </div>
                              <div className="mt-0.5 text-[12px] leading-snug">{v.detail}</div>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
