import { useCallback, useEffect, useRef, useState } from "react";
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
  CHANNEL_DOT_COLORS,
  CHANNEL_MONO_LABELS,
  INVARIANT_LABELS,
  PROPOSED_ACTION_LABELS,
  SEVERITY_META,
  STATUS_META,
  formatWarehouseRu,
} from "../../lib/labels";
import { useSandbox } from "../../lib/sandbox";
import { ShapleyChart, WaterfallChart } from "../charts/SvgCharts";
import {
  IconCheck,
  IconChevronDown,
  IconDownload,
  IconLedger,
  IconShieldCheck,
  IconX,
} from "../ui/Icons";
import { Badge, InlineAlert, SkeletonBlock } from "../ui/Primitives";
import { FactLineagePopover, FactSegments } from "./FactSegments";
import { TelegramPreviewCard } from "./TelegramPreviewCard";

const ROUTE_LABELS: Record<string, string> = {
  deterministic_skip: "Без LLM · $0 · 0 мс",
  cache_hit: "PG Cache · $0",
  llm_verified: "LLM + 4-Gate PASS",
  deterministic_fallback: "Fallback · ai_degraded",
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
  const drawerRef = useRef<HTMLDivElement | null>(null);
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);
  const restoreFocusRef = useRef<HTMLElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const seqRef = useRef(0);

  const loadDetail = useCallback(
    async (idToLoad: string) => {
      abortRef.current?.abort();
      const ctrl = new AbortController();
      abortRef.current = ctrl;
      const mySeq = ++seqRef.current;

      setLoading(true);
      setErrorMsg(null);
      try {
        const res = await fetchAnomalyDetail(idToLoad, session?.token, ctrl.signal);
        if (seqRef.current !== mySeq) return;
        setDetail(res);
        setExplanation(res.cached_explanation ?? null);
      } catch (err) {
        if ((err as Error).name === "AbortError" || seqRef.current !== mySeq) return;
        if (err instanceof ApiError && err.isSandboxExpired) {
          void clearSandbox({ remote: false });
        }
        setErrorMsg(err instanceof Error ? err.message : "Не удалось загрузить инцидент");
      } finally {
        if (seqRef.current === mySeq) {
          setLoading(false);
        }
      }
    },
    [session?.token, clearSandbox],
  );

  useEffect(() => {
    setHighlightedQuoteId(null);
    setInspectedTableFact(null);
    void loadDetail(anomalyId);
    return () => {
      abortRef.current?.abort();
    };
  }, [anomalyId, loadDetail, refreshTrigger]);

  // Body scroll lock, initial focus, restore focus on close, Escape + Tab focus trap
  useEffect(() => {
    restoreFocusRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    window.setTimeout(() => {
      closeBtnRef.current?.focus();
    }, 0);

    const getFocusable = (): HTMLElement[] => {
      const root = drawerRef.current;
      if (!root) return [];
      const selector = [
        "button:not([disabled])",
        "a[href]",
        "input:not([disabled])",
        "select:not([disabled])",
        "textarea:not([disabled])",
        '[tabindex]:not([tabindex="-1"])',
      ].join(",");
      return Array.from(root.querySelectorAll<HTMLElement>(selector)).filter(
        (el) => el.offsetParent !== null,
      );
    };

    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") {
        onClose();
        return;
      }
      if (ev.key === "Tab") {
        const focusables = getFocusable();
        if (focusables.length === 0) {
          ev.preventDefault();
          return;
        }
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const active = document.activeElement;
        if (ev.shiftKey) {
          if (!active || active === first || !drawerRef.current?.contains(active)) {
            ev.preventDefault();
            last?.focus();
          }
        } else if (!active || active === last || !drawerRef.current?.contains(active)) {
          ev.preventDefault();
          first?.focus();
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = prevOverflow;
      restoreFocusRef.current?.focus();
    };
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
    // Parent updates selectedAnomalyId + increments refreshTick, triggering exactly one loadDetail
    onIncidentMutated(res.anomaly.id);
  };

  const sev = detail ? (SEVERITY_META[detail.severity] ?? SEVERITY_META.info) : null;
  const st = detail ? (STATUS_META[detail.status] ?? STATUS_META.new) : null;

  const step2Done = Boolean(detail?.has_fact_ledger && (explanation?.verifier.passed ?? true));
  const step3Done = Boolean(detail && ["approved", "dismissed", "resolved"].includes(detail.status));
  const step4Done = Boolean(
    detail &&
      (detail.status === "resolved" ||
        detail.audit_trail.some((a) => a.to_status === "approved" || a.to_status === "resolved")),
  );

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-end bg-[#141413]/35"
      onClick={onClose}
    >
      <div
        ref={drawerRef}
        role="dialog"
        aria-modal="true"
        aria-label={detail ? detail.title_ru : "Карточка инцидента"}
        onClick={(ev) => ev.stopPropagation()}
        className="flex h-[94vh] w-full flex-col border-t border-[#C9C6BC] bg-[#F4F3EF] lg:h-full lg:max-w-[680px] lg:border-t-0 lg:border-l overflow-hidden"
      >
        {/* Mobile Sheet Grabber */}
        <div className="flex justify-center bg-white pt-1.5 pb-0.5 lg:hidden">
          <span className="h-1 w-9 bg-[#C9C6BC]" />
        </div>

        {/* Sticky Flat Header (compact on 360px, spacious on desktop) */}
        <div className="border-b border-[#E2E0D8] bg-white px-3.5 py-2 sm:px-5 sm:py-3">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0 flex-1">
              {detail ? (
                <>
                  <div className="mb-0.5 sm:mb-1 flex flex-wrap items-center gap-1 sm:gap-1.5">
                    {sev && <Badge tone={sev.tone}>{sev.label}</Badge>}
                    {st && (
                      <Badge tone={st.tone}>
                        <span>{st.label}</span>
                        <span className="hidden sm:inline font-mono text-[10px] opacity-75">
                          · {st.token}
                        </span>
                      </Badge>
                    )}
                    <span className="ml-badge ml-badge-neutral font-mono">
                      <span
                        className="h-1.5 w-1.5 rounded-full shrink-0"
                        style={{ backgroundColor: CHANNEL_DOT_COLORS[detail.channel_code] ?? "#78756D" }}
                      />
                      {CHANNEL_MONO_LABELS[detail.channel_code] ?? detail.channel_code}
                    </span>
                    {detail.invariant_code && (
                      <span className="ml-mono-token">
                        {detail.invariant_code}
                        <span className="hidden sm:inline">
                          {" "}
                          · {INVARIANT_LABELS[detail.invariant_code] ?? ""}
                        </span>
                      </span>
                    )}
                    {detail.sandbox_id && <Badge tone="indigo">CoW</Badge>}
                  </div>
                  <h2 className="text-[14px] sm:text-[16px] font-bold leading-tight sm:leading-snug text-[#141413]">
                    {detail.title_ru}
                  </h2>
                  <div className="mt-0.5 sm:mt-1 flex flex-wrap items-center gap-x-2 sm:gap-x-3 gap-y-0.5 text-[11px] text-[#52504A]">
                    <span className="tabular-nums">
                      {formatDateRangeRu(detail.period_start, detail.period_end)}
                    </span>
                    {detail.sku_code && (
                      <span className="font-mono text-[#141413]">
                        {detail.sku_code}
                        {detail.size_code ? ` · ${detail.size_code}` : ""}
                      </span>
                    )}
                    {detail.warehouse_code && (
                      <span>Склад: {formatWarehouseRu(detail.warehouse_code)}</span>
                    )}
                    <span className="ml-mono-token">v{detail.version}</span>
                    {detail.estimated_impact_rub && (
                      <span
                        className={`font-semibold tabular-nums ${
                          isNegativeDecimal(detail.estimated_impact_rub)
                            ? "text-[#B42318]"
                            : "text-[#1F6E43]"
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
              ref={closeBtnRef}
              type="button"
              onClick={onClose}
              aria-label="Закрыть карточку"
              className="ml-touch -mr-1.5 -mt-1.5 sm:m-0 border border-[#C9C6BC] bg-white p-1.5 text-[#52504A] hover:bg-[#ECEAE3] hover:text-[#141413] cursor-pointer shrink-0"
            >
              <IconX size={18} />
            </button>
          </div>

          {detail && (
            <div className="mt-1.5 sm:mt-2.5 flex flex-wrap items-center justify-between gap-1.5 sm:gap-2 border-t border-[#E2E0D8] pt-1.5 sm:pt-2">
              <span className="ml-mono-token">
                <span className="hidden sm:inline">FactLedger SHA-256: </span>
                <span className="sm:hidden">SHA: </span>
                <span className="hidden sm:inline">
                  {detail.fact_ledger.evidence_hash.slice(0, 12)}…
                </span>
                <span className="sm:hidden">
                  {detail.fact_ledger.evidence_hash.slice(0, 8)}…
                </span>
              </span>
              <div className="flex items-center gap-1">
                <span className="hidden sm:inline text-[11px] text-[#78756D] mr-0.5">Экспорт:</span>
                {(["csv", "xlsx", "md"] as const).map((fmt) => (
                  <button
                    key={fmt}
                    type="button"
                    disabled={exporting !== null}
                    onClick={() => void handleExport(fmt)}
                    className="ml-btn ml-btn-ghost ml-btn-sm font-mono uppercase"
                  >
                    <IconDownload size={11} />
                    <span>{exporting === fmt ? "…" : fmt}</span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        {/* Scrollable Body */}
        <div className="flex-1 overflow-y-auto px-3 py-3 sm:px-5 sm:py-4 space-y-3">
          {errorMsg && <InlineAlert tone="crimson">{errorMsg}</InlineAlert>}

          {loading && !detail ? (
            <div className="space-y-3">
              <SkeletonBlock className="h-32 w-full" />
              <SkeletonBlock className="h-44 w-full" />
              <SkeletonBlock className="h-40 w-full" />
            </div>
          ) : detail ? (
            <>
              {(detail.is_abstention || detail.status === "abstained") && (
                <InlineAlert
                  tone="slate"
                  title="Данных недостаточно · abstention"
                >
                  Когорта выкупа открыта (лаг 14–21 дн.) либо в отзывах и{" "}
                  <code className="font-mono">ops_events</code> нет подтверждённой первопричины.
                  Одобрение заблокировано (на сервере <code className="font-mono">409 Conflict</code>)
                  до закрытия отчёта.
                </InlineAlert>
              )}

              {/* 1. Grounded AI & FactLedger Editorial Column */}
              <section className="ml-sheet p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <IconLedger size={16} className="text-[#0D4F55]" />
                    <h3 className="text-[13px] font-bold text-[#141413]">
                      Grounded AI и FactLedger
                    </h3>
                  </div>
                  {explanation ? (
                    <Badge tone={explanation.ai_degraded ? "amber" : "emerald"}>
                      <span className="font-mono">{ROUTE_LABELS[explanation.route] ?? explanation.route}</span>
                    </Badge>
                  ) : (
                    <button
                      type="button"
                      disabled={explaining}
                      onClick={() => void handleRunExplain(true)}
                      className="ml-btn ml-btn-primary"
                    >
                      <IconShieldCheck size={13} />
                      <span>{explaining ? "Проверяю…" : "Сформировать разбор"}</span>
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

                    <div className="border-l-2 border-[#0D4F55] bg-[#F8F7F3] px-3.5 py-2.5">
                      <div className="mb-1 text-[11px] text-[#78756D]">
                        Нажмите на подчёркнутое число (<span className="font-mono text-[#0D4F55]">F1..Fn</span>),
                        чтобы открыть формулу и SQL-фильтр:
                      </div>
                      <FactSegments
                        segments={explanation.rendered_segments}
                        onSelectQuote={handleSelectQuote}
                      />
                    </div>

                    {explanation.root_causes.length > 0 && (
                      <div className="divide-y divide-[#E2E0D8] border-y border-[#E2E0D8]">
                        {explanation.root_causes.map((rc, i) => (
                          <div key={i} className="py-2.5 space-y-1">
                            <div className="flex flex-wrap items-center justify-between gap-1.5">
                              <span className="text-[12px] font-semibold text-[#141413]">
                                {rc.title_ru}
                              </span>
                              <div className="flex flex-wrap gap-1">
                                {rc.event_ids.map((eid) => (
                                  <span key={eid} className="ml-badge ml-badge-neutral font-mono">
                                    {eid}
                                  </span>
                                ))}
                              </div>
                            </div>
                            <FactSegments
                              segments={rc.rendered_segments}
                              onSelectQuote={handleSelectQuote}
                              className="text-[12px] leading-5 text-[#52504A]"
                            />
                          </div>
                        ))}
                      </div>
                    )}

                    <div className="bg-[#F8F7F3] border border-[#E2E0D8] px-3 py-2.5 space-y-1">
                      <div className="flex flex-wrap items-baseline justify-between gap-1.5">
                        <span className="ml-kicker">Рекомендуемое bounded-действие</span>
                        <span className="ml-mono-token">{explanation.proposed_action}</span>
                      </div>
                      <div className="text-[12px] font-semibold text-[#141413]">
                        {PROPOSED_ACTION_LABELS[explanation.proposed_action] ??
                          explanation.proposed_action}
                      </div>
                      <FactSegments
                        segments={explanation.action_draft_segments}
                        onSelectQuote={handleSelectQuote}
                        className="text-[12px] leading-5 text-[#52504A]"
                      />
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                      <span className="inline-flex items-center gap-1 font-medium text-[#52504A]">
                        <IconShieldCheck size={13} className="text-[#1F6E43]" />
                        Verifier:
                      </span>
                      {(
                        [
                          ["no_raw_numbers", "0 сырых чисел"],
                          ["exact_quotes", "Точные цитаты"],
                          ["action_enum_and_draft", "Action enum"],
                          ["lineage_render", "Lineage"],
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
                  <p className="text-xs text-[#78756D]">
                    Для нового инцидента песочницы разбор ещё не сформирован.
                  </p>
                )}

                {/* Expandable FactLedger strip */}
                <div className="border-t border-[#E2E0D8] pt-2">
                  <button
                    type="button"
                    onClick={() => setShowAllFacts((v) => !v)}
                    className="flex w-full items-center justify-between text-[12px] font-medium text-[#52504A] hover:text-[#141413] cursor-pointer"
                  >
                    <span>Все факты FactLedger ({detail.fact_ledger.facts.length})</span>
                    <IconChevronDown
                      size={14}
                      className={`transition-transform ${showAllFacts ? "rotate-180" : ""}`}
                    />
                  </button>
                  {showAllFacts && (
                    <div className="mt-2 space-y-2">
                      <div className="flex flex-wrap gap-1.5">
                        {detail.fact_ledger.facts.map((f) => {
                          const active = inspectedTableFact?.id === f.id;
                          const neg = isNegativeDecimal(f.raw_value);
                          return (
                            <button
                              key={f.id}
                              type="button"
                              onClick={() =>
                                setInspectedTableFact((prev) => (prev?.id === f.id ? null : f))
                              }
                              className={`inline-flex items-center gap-1 border px-2 py-1 text-[11px] tabular-nums cursor-pointer ${
                                active
                                  ? "border-[#0D4F55] bg-[#0D4F55] text-white"
                                  : "border-[#C9C6BC] bg-white text-[#141413] hover:bg-[#ECEAE3]"
                              }`}
                            >
                              <span className="font-mono text-[10px] font-semibold">{f.id}</span>
                              <span className={!active && neg ? "text-[#B42318]" : ""}>
                                {f.formatted_ru}
                              </span>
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

              {/* 2. Stepped P&L Waterfall */}
              <section className="ml-sheet p-4 space-y-2.5">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <h3 className="text-[13px] font-bold text-[#141413]">
                    Аддитивный P&amp;L Waterfall
                  </h3>
                  <span className="ml-mono-token">
                    {formatDateRangeRu(
                      detail.fact_ledger.baseline_start,
                      detail.fact_ledger.baseline_end,
                    )}{" "}
                    → {formatDateRangeRu(detail.period_start, detail.period_end)}
                  </span>
                </div>
                <WaterfallChart waterfall={detail.waterfall} />
              </section>

              {/* 3. 3-Factor Shapley */}
              <section className="ml-sheet p-4 space-y-2">
                <h3 className="text-[13px] font-bold text-[#141413]">
                  3-факторный Shapley (выручка)
                </h3>
                <ShapleyChart shapley={detail.shapley} />
              </section>

              {/* 4. Primary Evidence (Q_id & E_id) */}
              {(detail.reviews.length > 0 || detail.ops_events.length > 0) && (
                <section className="ml-sheet p-4 space-y-3">
                  <h3 className="text-[13px] font-bold text-[#141413]">
                    Первичные доказательства (отзывы и события)
                  </h3>

                  {detail.ops_events.length > 0 && (
                    <div className="space-y-1.5">
                      <div className="ml-kicker">Операционный журнал · ops_events</div>
                      <div className="divide-y divide-[#E2E0D8] border-y border-[#E2E0D8]">
                        {detail.ops_events.map((ev) => (
                          <div key={ev.id} className="flex items-start gap-2.5 py-2 text-[12px]">
                            <span className="mt-0.5 shrink-0 bg-[#141413] px-1.5 py-0.5 font-mono text-[10px] font-bold text-white">
                              {ev.id}
                            </span>
                            <div className="min-w-0 flex-1">
                              <div className="text-[#141413]">{ev.summary_ru}</div>
                              <div className="mt-0.5 flex flex-wrap gap-2 ml-mono-token">
                                <span>{formatDateRu(ev.event_date, true)}</span>
                                <span>{ev.event_type}</span>
                                <span>actor: {ev.actor}</span>
                              </div>
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {detail.reviews.length > 0 && (
                    <div className="space-y-1.5">
                      <div className="ml-kicker">Отзывы и возвраты ПВЗ (дословные строки БД)</div>
                      {detail.reviews.map((rev) => {
                        const isHi = highlightedQuoteId === rev.id;
                        return (
                          <div
                            key={rev.id}
                            id={`quote-card-${rev.id}`}
                            className={`border px-3 py-2 text-[12px] transition-colors ${
                              isHi
                                ? "border-[#9A5B13] border-l-2 bg-[#F6EFE2]"
                                : "border-[#E2E0D8] bg-[#F8F7F3]"
                            }`}
                          >
                            <div className="mb-1 flex flex-wrap items-center justify-between gap-1 text-[11px]">
                              <div className="flex items-center gap-1.5">
                                <span className="ml-badge ml-badge-warn font-mono font-semibold">
                                  {rev.id}
                                </span>
                                <span className="ml-mono-token">{rev.external_ref}</span>
                                {rev.size_code && (
                                  <span className="ml-badge ml-badge-neutral">разм. {rev.size_code}</span>
                                )}
                              </div>
                              <span className="text-[#52504A] tabular-nums">
                                ★ {rev.rating}/5 · {formatDateRu(rev.review_date)}
                              </span>
                            </div>
                            <p className="text-[#141413] leading-5">«{rev.exact_text_ru}»</p>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </section>
              )}

              {/* 5. Authentic Dark Telegram Night HITL Preview */}
              <section className="space-y-2">
                <div className="flex items-baseline justify-between gap-2">
                  <h3 className="text-[13px] font-bold text-[#141413]">
                    HITL-подтверждение · Telegram Preview
                  </h3>
                  <span className="ml-mono-token">ACID · version lock · Outbox</span>
                </div>
                <TelegramPreviewCard
                  anomalyId={detail.id}
                  version={detail.version}
                  refreshTrigger={refreshTrigger}
                  onActionSuccess={handleHitlSuccess}
                  onConflictRefresh={() => void loadDetail(detail.id)}
                />
              </section>

              {/* 6. 4-Step Execution & Immutable Audit Trail (zero truncation) */}
              <section className="ml-sheet p-4 space-y-3">
                <h3 className="text-[13px] font-bold text-[#141413]">
                  4-шаговый Execution &amp; Audit Trail
                </h3>

                <ol className="ml-hairline-grid grid-cols-2 sm:grid-cols-4">
                  {[
                    { num: "1", title: "SQL Детект", done: true },
                    { num: "2", title: "FactLedger & Verifier", done: step2Done },
                    { num: "3", title: "HITL Решение", done: step3Done },
                    { num: "4", title: "Outbox & Webhook", done: step4Done },
                  ].map((s) => (
                    <li
                      key={s.num}
                      className={`px-2.5 py-2 text-[11px] leading-snug ${
                        s.done ? "bg-[#E8F2EC] text-[#164F30]" : "bg-[#F8F7F3] text-[#78756D]"
                      }`}
                    >
                      <div className="flex items-start gap-1.5 font-semibold">
                        <span
                          className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-[10px] ${
                            s.done ? "bg-[#1F6E43] text-white" : "bg-[#C9C6BC] text-[#141413]"
                          }`}
                        >
                          {s.done ? <IconCheck size={10} /> : s.num}
                        </span>
                        <span>{s.title}</span>
                      </div>
                    </li>
                  ))}
                </ol>

                {detail.audit_trail.length > 0 ? (
                  <div className="divide-y divide-[#E2E0D8] border-y border-[#E2E0D8]">
                    {detail.audit_trail.map((entry) => {
                      const fromLabel = entry.from_status
                        ? (STATUS_META[entry.from_status]?.label ?? entry.from_status)
                        : "Регистрация";
                      const toLabel = STATUS_META[entry.to_status]?.label ?? entry.to_status;
                      return (
                        <div key={entry.id} className="py-2 text-[12px] space-y-0.5">
                          <div className="flex flex-wrap items-center justify-between gap-1.5">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-medium text-[#141413]">
                                {fromLabel} → {toLabel}
                              </span>
                              <Badge tone="indigo">
                                {ACTOR_CHANNEL_LABELS[entry.actor_channel] ?? entry.actor_channel}
                              </Badge>
                            </div>
                            <span className="ml-mono-token tabular-nums">
                              {formatDateTimeRu(entry.created_at)}
                            </span>
                          </div>
                          {entry.reason && (
                            <p className="text-[#52504A]">{entry.reason}</p>
                          )}
                          {entry.idempotency_key && (
                            <div className="ml-mono-token truncate">
                              idempotency_key: {entry.idempotency_key}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <p className="text-xs text-[#78756D]">
                    Записей HITL-переходов пока нет.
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
