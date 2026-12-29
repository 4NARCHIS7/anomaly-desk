import { useCallback, useEffect, useState } from "react";
import {
  ApiError,
  downloadExportFile,
  explainAnomaly,
  fetchAnomalyDetail,
} from "../../api/client";
import type {
  AnomalyDetailResponse,
  ExplainAnomalyResponse,
  ExportFormat,
  FactEntry,
  HitlActionResponse,
} from "../../api/types";
import {
  formatDateRangeRu,
  formatDateRu,
  formatDateTimeRu,
  formatRub,
  isNegativeDecimal,
} from "../../lib/format";
import {
  ACTOR_CHANNEL_LABELS,
  CHANNEL_BADGE_CLASSES,
  CHANNEL_LABELS,
  INVARIANT_LABELS,
  PROPOSED_ACTION_LABELS,
  SEVERITY_META,
  STATUS_META,
} from "../../lib/labels";
import { useSandbox } from "../../lib/sandbox";
import { ShapleyChart, WaterfallChart } from "../charts/SvgCharts";
import {
  IconCheck,
  IconChevronDown,
  IconDownload,
  IconShieldCheck,
  IconSparkles,
  IconX,
} from "../ui/Icons";
import { Badge, InlineAlert, SkeletonBlock } from "../ui/Primitives";
import { FactLineagePopover, FactSegments } from "./FactSegments";
import { TelegramPreviewCard } from "./TelegramPreviewCard";

const ROUTE_LABELS: Record<string, string> = {
  deterministic_skip: "Deterministic-First ($0 · 0 мс)",
  cache_hit: "Pre-warmed PG Cache ($0)",
  llm_verified: "LLM + 4-Gate Verifier PASS",
  deterministic_fallback: "Fail-Closed Fallback (ai_degraded)",
};

export function IncidentDrawer({
  anomalyId,
  refreshTrigger,
  onClose,
  onIncidentMutated,
}: {
  anomalyId: string;
  refreshTrigger: number;
  onClose: () => void;
  onIncidentMutated: (nextAnomalyId: string) => void;
}) {
  const { session, clearSandbox } = useSandbox();
  const [detail, setDetail] = useState<AnomalyDetailResponse | null>(null);
  const [explanation, setExplanation] = useState<ExplainAnomalyResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [explaining, setExplaining] = useState(false);
  const [exporting, setExporting] = useState<ExportFormat | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [highlightedQuoteId, setHighlightedQuoteId] = useState<string | null>(null);
  const [showAllFacts, setShowAllFacts] = useState(false);
  const [inspectedTableFact, setInspectedTableFact] = useState<FactEntry | null>(null);

  const loadDetail = useCallback(
    async (idToLoad: string) => {
      setLoading(true);
      setErrorMsg(null);
      try {
        const res = await fetchAnomalyDetail(idToLoad, session?.token);
        setDetail(res);
        setExplanation(res.cached_explanation ?? null);
      } catch (err) {
        if (err instanceof ApiError && err.isSandboxExpired) {
          void clearSandbox({ remote: false });
        }
        setErrorMsg(err instanceof Error ? err.message : "Не удалось загрузить инцидент");
      } finally {
        setLoading(false);
      }
    },
    [session?.token, clearSandbox],
  );

  useEffect(() => {
    setHighlightedQuoteId(null);
    setInspectedTableFact(null);
    void loadDetail(anomalyId);
  }, [anomalyId, loadDetail, refreshTrigger]);

  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const handleRunExplain = async (useLlm: boolean) => {
    if (!detail) return;
    setExplaining(true);
    setErrorMsg(null);
    try {
      const res = await explainAnomaly(
        detail.id,
        { use_llm: useLlm, force_refresh: false },
        session?.token,
      );
      setExplanation(res);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Ошибка Grounded AI разбора");
    } finally {
      setExplaining(false);
    }
  };

  const handleExport = async (fmt: ExportFormat) => {
    if (!detail) return;
    setExporting(fmt);
    try {
      await downloadExportFile({
        anomalyId: detail.id,
        format: fmt,
        sandboxToken: session?.token,
      });
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Не удалось скачать файл");
    } finally {
      setExporting(null);
    }
  };

  const handleSelectQuote = (quoteId: string) => {
    setHighlightedQuoteId(quoteId);
    const el = document.getElementById(`quote-card-${quoteId}`);
    el?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  };

  const handleHitlSuccess = (res: HitlActionResponse) => {
    const targetId = res.anomaly.id;
    onIncidentMutated(targetId);
    void loadDetail(targetId);
  };

  const sev = detail ? (SEVERITY_META[detail.severity] ?? SEVERITY_META.info) : null;
  const st = detail ? (STATUS_META[detail.status] ?? STATUS_META.new) : null;

  // 4-step Execution Trail state
  const step2Done = Boolean(detail?.has_fact_ledger && (explanation?.verifier.passed ?? true));
  const step3Done = Boolean(
    detail && ["approved", "dismissed", "resolved"].includes(detail.status),
  );
  const step4Done = Boolean(
    detail &&
      (detail.status === "resolved" ||
        detail.audit_trail.some((a) => a.to_status === "approved" || a.to_status === "resolved")),
  );

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-end bg-slate-950/45 backdrop-blur-[1px]"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={detail ? detail.title_ru : "Карточка инцидента"}
        onClick={(ev) => ev.stopPropagation()}
        className="flex h-[92vh] w-full flex-col rounded-t-2xl bg-[#F7F8FA] shadow-2xl lg:h-full lg:max-w-[740px] lg:rounded-t-none lg:rounded-l-2xl overflow-hidden"
      >
        {/* Mobile Sheet Handle */}
        <div className="flex justify-center bg-white pt-2 pb-1 lg:hidden">
          <span className="h-1 w-10 rounded-full bg-slate-300" />
        </div>

        {/* Sticky Drawer Header */}
        <div className="border-b border-[#E2E6EC] bg-white px-4 py-3 sm:px-5">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0 flex-1">
              {detail ? (
                <>
                  <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
                    {sev && <Badge tone={sev.tone}>{sev.label}</Badge>}
                    {st && <Badge tone={st.tone}>{st.label}</Badge>}
                    <span
                      className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-medium ${
                        CHANNEL_BADGE_CLASSES[detail.channel_code] ??
                        "bg-slate-100 text-slate-700 border-slate-200"
                      }`}
                    >
                      {CHANNEL_LABELS[detail.channel_code] ?? detail.channel_code}
                    </span>
                    {detail.invariant_code && (
                      <Badge tone="slate">
                        {INVARIANT_LABELS[detail.invariant_code] ?? detail.invariant_code}
                      </Badge>
                    )}
                    {detail.sandbox_id && <Badge tone="indigo">CoW песочница</Badge>}
                    <span className="font-mono text-[11px] text-slate-400">v{detail.version}</span>
                  </div>
                  <h2 className="text-[15px] sm:text-base font-bold leading-snug text-slate-900">
                    {detail.title_ru}
                  </h2>
                  <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-slate-500">
                    <span>{formatDateRangeRu(detail.period_start, detail.period_end)}</span>
                    {detail.sku_code && (
                      <span className="font-mono text-slate-700">
                        {detail.sku_code}
                        {detail.size_code ? ` · ${detail.size_code}` : ""}
                      </span>
                    )}
                    {detail.warehouse_code && <span>Склад: {detail.warehouse_code}</span>}
                    {detail.estimated_impact_rub && (
                      <span
                        className={`font-mono font-bold tabular-nums ${
                          isNegativeDecimal(detail.estimated_impact_rub)
                            ? "text-rose-700"
                            : "text-emerald-700"
                        }`}
                      >
                        Эффект: {formatRub(detail.estimated_impact_rub, { showSign: true })}
                      </span>
                    )}
                  </div>
                </>
              ) : (
                <div className="space-y-2 py-1">
                  <SkeletonBlock className="h-4 w-40" />
                  <SkeletonBlock className="h-5 w-3/4" />
                </div>
              )}
            </div>

            <button
              type="button"
              onClick={onClose}
              aria-label="Закрыть карточку"
              className="rounded-lg border border-slate-200 p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-900"
            >
              <IconX size={18} />
            </button>
          </div>

          {/* Export row */}
          {detail && (
            <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-2">
              <span className="font-mono text-[10px] text-slate-400">
                FactLedger SHA-256: {detail.fact_ledger.evidence_hash.slice(0, 12)}…
              </span>
              <div className="flex items-center gap-1.5">
                <span className="text-[11px] text-slate-500 hidden sm:inline">Экспорт:</span>
                {(["csv", "xlsx", "md"] as const).map((fmt) => (
                  <button
                    key={fmt}
                    type="button"
                    disabled={exporting !== null}
                    onClick={() => void handleExport(fmt)}
                    className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-slate-50 px-2 py-1 font-mono text-[11px] font-medium uppercase text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                  >
                    <IconDownload size={12} />
                    <span>{exporting === fmt ? "…" : fmt}</span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        {/* Scrollable Drawer Body */}
        <div className="flex-1 overflow-y-auto px-4 py-4 sm:px-5 space-y-4">
          {errorMsg && <InlineAlert tone="crimson">{errorMsg}</InlineAlert>}

          {loading && !detail ? (
            <div className="space-y-3">
              <SkeletonBlock className="h-32 w-full rounded-xl" />
              <SkeletonBlock className="h-44 w-full rounded-xl" />
              <SkeletonBlock className="h-40 w-full rounded-xl" />
            </div>
          ) : detail ? (
            <>
              {/* Honest Abstention Notice */}
              {(detail.is_abstention || detail.status === "abstained") && (
                <InlineAlert
                  tone="slate"
                  title="Честный Abstention — причина не подтверждена данными"
                >
                  Когорта выкупа ещё открыта (лаг 14–21 дн.) либо в отзывах и{" "}
                  <code className="font-mono">ops_events</code> нет статистически подтверждённой
                  первопричины. Кнопка подтверждения действия заблокирована (на бэкенде{" "}
                  <code className="font-mono">409 Conflict</code>) до закрытия расчётного отчёта.
                </InlineAlert>
              )}

              {/* 1. Grounded AI & Clickable {{F_id}} FactLedger Block */}
              <section className="rounded-xl border border-[#E2E6EC] bg-white p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <IconSparkles size={16} className="text-indigo-600" />
                    <h3 className="text-sm font-bold text-slate-900">
                      Grounded AI &amp; FactLedger
                    </h3>
                  </div>
                  {explanation ? (
                    <Badge tone={explanation.ai_degraded ? "amber" : "emerald"}>
                      {ROUTE_LABELS[explanation.route] ?? explanation.route}
                    </Badge>
                  ) : (
                    <button
                      type="button"
                      disabled={explaining}
                      onClick={() => void handleRunExplain(true)}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
                    >
                      <IconSparkles size={13} />
                      <span>{explaining ? "Проверяю FactLedger..." : "Сформировать разбор"}</span>
                    </button>
                  )}
                </div>

                {explanation ? (
                  <div className="space-y-3">
                    {explanation.ai_degraded && (
                      <InlineAlert tone="amber" title="Сработал Fail-Closed Fallback">
                        {explanation.degraded_reason ??
                          "Вывод модели не прошёл 4-gate Verifier; показан детерминированный шаблон из FactLedger."}
                      </InlineAlert>
                    )}

                    {/* Main grounded summary with clickable {{F_id}} & {{Q_id}} chips */}
                    <div className="rounded-lg border border-slate-200/80 bg-slate-50/70 p-3">
                      <div className="mb-1 text-[11px] font-medium text-slate-500">
                        Нажмите на любой чип <span className="font-mono text-indigo-700">F1..Fn</span>,
                        чтобы проверить формулу, SQL-фильтр и row_count:
                      </div>
                      <FactSegments
                        segments={explanation.rendered_segments}
                        onSelectQuote={handleSelectQuote}
                      />
                    </div>

                    {/* Root causes */}
                    {explanation.root_causes.length > 0 && (
                      <div className="space-y-2">
                        <div className="text-xs font-semibold text-slate-700">
                          Подтверждённые факторы
                        </div>
                        {explanation.root_causes.map((rc, i) => (
                          <div
                            key={i}
                            className="rounded-lg border border-slate-200/80 bg-white p-3 space-y-1.5"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-1.5">
                              <span className="text-xs font-semibold text-slate-900">
                                {rc.title_ru}
                              </span>
                              <div className="flex flex-wrap items-center gap-1">
                                {rc.event_ids.map((eid) => (
                                  <span
                                    key={eid}
                                    className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-slate-700"
                                  >
                                    {eid}
                                  </span>
                                ))}
                              </div>
                            </div>
                            <FactSegments
                              segments={rc.rendered_segments}
                              onSelectQuote={handleSelectQuote}
                              className="text-xs leading-5 text-slate-700"
                            />
                          </div>
                        ))}
                      </div>
                    )}

                    {/* Proposed bounded action draft */}
                    <div className="rounded-lg border border-indigo-100 bg-indigo-50/40 p-3 space-y-1">
                      <div className="flex flex-wrap items-center justify-between gap-1.5">
                        <span className="text-[11px] font-semibold text-indigo-950">
                          Рекомендуемое bounded-действие:
                        </span>
                        <span className="font-mono text-[10px] text-indigo-700">
                          {explanation.proposed_action}
                        </span>
                      </div>
                      <div className="text-xs font-medium text-slate-800">
                        {PROPOSED_ACTION_LABELS[explanation.proposed_action] ??
                          explanation.proposed_action}
                      </div>
                      <FactSegments
                        segments={explanation.action_draft_segments}
                        onSelectQuote={handleSelectQuote}
                        className="text-xs leading-5 text-slate-700"
                      />
                    </div>

                    {/* Verifier 4-gate summary bar */}
                    <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                      <span className="inline-flex items-center gap-1 font-medium text-slate-600">
                        <IconShieldCheck size={14} className="text-emerald-600" />
                        Verifier:
                      </span>
                      {(
                        [
                          ["no_raw_numbers", "0 сырых чисел"],
                          ["exact_quotes", "Точные цитаты"],
                          ["action_enum_and_draft", "Action enum & draft"],
                          ["lineage_render", "FactLedger lineage"],
                        ] as const
                      ).map(([k, lbl]) => {
                        const ok = explanation.verifier.gates[k];
                        return (
                          <Badge key={k} tone={ok ? "emerald" : "crimson"}>
                            {ok ? "✓" : "✕"} {lbl}
                          </Badge>
                        );
                      })}
                    </div>
                  </div>
                ) : (
                  <p className="text-xs text-slate-500">
                    Для свежего инцидента песочницы разбор ещё не сгенерирован. Нажмите кнопку выше
                    для детерминированной / LLM-верификации через FactLedger.
                  </p>
                )}

                {/* Full FactLedger chips expandable strip */}
                <div className="border-t border-slate-100 pt-2.5">
                  <button
                    type="button"
                    onClick={() => setShowAllFacts((v) => !v)}
                    className="flex w-full items-center justify-between text-xs font-medium text-slate-600 hover:text-slate-900"
                  >
                    <span>
                      Все факты FactLedger ({detail.fact_ledger.facts.length} шт.)
                    </span>
                    <IconChevronDown
                      size={15}
                      className={`transition-transform ${showAllFacts ? "rotate-180" : ""}`}
                    />
                  </button>
                  {showAllFacts && (
                    <div className="mt-2 space-y-2">
                      <div className="flex flex-wrap gap-1.5">
                        {detail.fact_ledger.facts.map((f) => {
                          const active = inspectedTableFact?.id === f.id;
                          return (
                            <button
                              key={f.id}
                              type="button"
                              onClick={() =>
                                setInspectedTableFact((prev) => (prev?.id === f.id ? null : f))
                              }
                              className={`inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs tabular-nums ${
                                active
                                  ? "border-indigo-500 bg-indigo-600 text-white"
                                  : "border-slate-200 bg-slate-50 text-slate-800 hover:border-indigo-300"
                              }`}
                            >
                              <span className="font-mono text-[10px] font-bold">{f.id}</span>
                              <span>{f.formatted_ru}</span>
                            </button>
                          );
                        })}
                      </div>
                      {inspectedTableFact && (
                        <FactLineagePopover
                          fact={inspectedTableFact}
                          onClose={() => setInspectedTableFact(null)}
                        />
                      )}
                    </div>
                  )}
                </div>
              </section>

              {/* 2. P&L Waterfall & 3-Factor Shapley */}
              <div className="grid grid-cols-1 gap-4">
                <section className="rounded-xl border border-[#E2E6EC] bg-white p-4 space-y-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-sm font-bold text-slate-900">
                      Аддитивный P&amp;L Waterfall
                    </h3>
                    <span className="font-mono text-[11px] text-slate-500">
                      {formatDateRangeRu(
                        detail.fact_ledger.baseline_start,
                        detail.fact_ledger.baseline_end,
                      )}{" "}
                      → {formatDateRangeRu(detail.period_start, detail.period_end)}
                    </span>
                  </div>
                  <WaterfallChart waterfall={detail.waterfall} />
                </section>

                <section className="rounded-xl border border-[#E2E6EC] bg-white p-4 space-y-2.5">
                  <h3 className="text-sm font-bold text-slate-900">
                    3-факторный Shapley (выручка)
                  </h3>
                  <ShapleyChart shapley={detail.shapley} />
                </section>
              </div>

              {/* 3. Quotes (Q_id) & Ops Events (E_id) */}
              {(detail.reviews.length > 0 || detail.ops_events.length > 0) && (
                <section className="rounded-xl border border-[#E2E6EC] bg-white p-4 space-y-3">
                  <h3 className="text-sm font-bold text-slate-900">
                    Первичные доказательства (отзывы Q_id и события E_id)
                  </h3>

                  {detail.ops_events.length > 0 && (
                    <div className="space-y-1.5">
                      <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                        Операционный журнал (ops_events)
                      </div>
                      {detail.ops_events.map((ev) => (
                        <div
                          key={ev.id}
                          className="flex items-start gap-2 rounded-lg border border-slate-200/80 bg-slate-50/70 px-3 py-2 text-xs"
                        >
                          <span className="mt-0.5 shrink-0 rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] font-bold text-white">
                            {ev.id}
                          </span>
                          <div className="min-w-0 flex-1">
                            <div className="text-slate-900">{ev.summary_ru}</div>
                            <div className="mt-0.5 flex flex-wrap gap-2 text-[11px] text-slate-500">
                              <span>{formatDateRu(ev.event_date, true)}</span>
                              <span className="font-mono">{ev.event_type}</span>
                              <span>actor: {ev.actor}</span>
                            </div>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}

                  {detail.reviews.length > 0 && (
                    <div className="space-y-1.5">
                      <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                        Отзывы и возвраты ПВЗ (дословные строки БД)
                      </div>
                      {detail.reviews.map((rev) => {
                        const isHi = highlightedQuoteId === rev.id;
                        return (
                          <div
                            key={rev.id}
                            id={`quote-card-${rev.id}`}
                            className={`rounded-lg border px-3 py-2 text-xs transition-all ${
                              isHi
                                ? "border-amber-400 bg-amber-50 ring-2 ring-amber-200"
                                : "border-slate-200/80 bg-white"
                            }`}
                          >
                            <div className="mb-1 flex flex-wrap items-center justify-between gap-1 text-[11px]">
                              <div className="flex items-center gap-1.5">
                                <span className="rounded bg-amber-100 px-1.5 py-0.5 font-mono text-[10px] font-bold text-amber-900">
                                  {rev.id}
                                </span>
                                <span className="font-mono text-slate-600">{rev.external_ref}</span>
                                {rev.size_code && (
                                  <span className="rounded bg-slate-100 px-1 text-[10px] text-slate-700">
                                    разм. {rev.size_code}
                                  </span>
                                )}
                              </div>
                              <span className="text-slate-500 tabular-nums">
                                ★ {rev.rating}/5 · {formatDateRu(rev.review_date)}
                              </span>
                            </div>
                            <p className="text-slate-800 leading-5">«{rev.exact_text_ru}»</p>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </section>
              )}

              {/* 4. In-App Telegram Preview (Wired to Real PG HITL State Machine) */}
              <section className="space-y-2">
                <h3 className="text-sm font-bold text-slate-900">
                  HITL-подтверждение (In-App Telegram Preview)
                </h3>
                <TelegramPreviewCard
                  anomalyId={detail.id}
                  version={detail.version}
                  refreshTrigger={refreshTrigger}
                  onActionSuccess={handleHitlSuccess}
                  onConflictRefresh={() => void loadDetail(detail.id)}
                />
              </section>

              {/* 5. 4-Step Execution & Immutable Audit Trail */}
              <section className="rounded-xl border border-[#E2E6EC] bg-white p-4 space-y-3">
                <h3 className="text-sm font-bold text-slate-900">
                  4-шаговый Execution &amp; Audit Trail
                </h3>

                <ol className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                  {[
                    { num: "1", title: "SQL Детект", done: true },
                    { num: "2", title: "FactLedger & Verifier", done: step2Done },
                    { num: "3", title: "HITL Решение", done: step3Done },
                    { num: "4", title: "Outbox & Webhook", done: step4Done },
                  ].map((s) => (
                    <li
                      key={s.num}
                      className={`rounded-lg border px-2.5 py-2 text-xs ${
                        s.done
                          ? "border-emerald-200 bg-emerald-50/70 text-emerald-950"
                          : "border-slate-200 bg-slate-50 text-slate-500"
                      }`}
                    >
                      <div className="flex items-center gap-1.5 font-semibold">
                        <span
                          className={`flex h-4 w-4 items-center justify-center rounded-full text-[10px] ${
                            s.done ? "bg-emerald-600 text-white" : "bg-slate-200 text-slate-600"
                          }`}
                        >
                          {s.done ? <IconCheck size={10} /> : s.num}
                        </span>
                        <span className="truncate">{s.title}</span>
                      </div>
                    </li>
                  ))}
                </ol>

                {detail.audit_trail.length > 0 ? (
                  <div className="space-y-1.5">
                    {detail.audit_trail.map((entry) => (
                      <div
                        key={entry.id}
                        className="rounded-lg border border-slate-200/80 bg-slate-50/60 px-3 py-2 text-xs"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-1">
                          <div className="flex flex-wrap items-center gap-1.5 font-medium text-slate-900">
                            <span className="font-mono text-[11px] text-slate-500">
                              {entry.from_status ?? "init"} → {entry.to_status}
                            </span>
                            <Badge tone="indigo">
                              {ACTOR_CHANNEL_LABELS[entry.actor_channel] ?? entry.actor_channel}
                            </Badge>
                          </div>
                          <span className="font-mono text-[10px] text-slate-500 tabular-nums">
                            {formatDateTimeRu(entry.created_at)}
                          </span>
                        </div>
                        {entry.reason && (
                          <p className="mt-1 text-slate-700">Комментарий: {entry.reason}</p>
                        )}
                        {entry.idempotency_key && (
                          <div className="mt-0.5 font-mono text-[10px] text-slate-400 truncate">
                            Idempotency-Key: {entry.idempotency_key}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-slate-500">
                    Записей HITL-переходов пока нет — нажмите кнопку в Telegram Preview выше, чтобы
                    зафиксировать идемпотентный аудит и поставить задачу в Transactional Outbox.
                  </p>
                )}
              </section>
            </>
          ) : null}
        </div>
      </div>
    </div>
  );
}
