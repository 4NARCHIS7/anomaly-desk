import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ApiError,
  downloadExportFile,
  fetchAnomalies,
  fetchOverview,
} from "../api/client";
import type {
  AnomalyListItem,
  AnomalyListResponse,
  ChannelCode,
  ExportFormat,
  OverviewPnlRow,
  OverviewResponse,
} from "../api/types";
import { ProfitTimeseriesChart } from "../components/charts/SvgCharts";
import { IncidentDrawer } from "../components/incidents/IncidentDrawer";
import {
  IconChevronDown,
  IconChevronRight,
  IconDownload,
  IconRefresh,
} from "../components/ui/Icons";
import {
  Badge,
  InlineAlert,
  SegmentedControl,
  SkeletonBlock,
} from "../components/ui/Primitives";
import {
  formatDateRangeRu,
  formatKopeksRub,
  formatRatioPct,
  formatRub,
  isNegativeDecimal,
  isPositiveDecimal,
  parseKopeks,
  pluralRu,
} from "../lib/format";
import {
  ACCOUNTING_BADGE_META,
  CHANNEL_DOT_COLORS,
  CHANNEL_MONO_LABELS,
  SEVERITY_META,
  STATUS_META,
  formatWarehouseRu,
  type ChannelFilter,
} from "../lib/labels";
import { useSandbox } from "../lib/sandbox";

const CHANNEL_OPTIONS: readonly { value: ChannelFilter; label: string }[] = [
  { value: "all", label: "Все" },
  { value: "wb", label: "WB" },
  { value: "ozon", label: "Ozon" },
  { value: "b2b_1c", label: "B2B-Опт 1С" },
];

const PERIOD_OPTIONS: readonly { value: "7" | "14" | "30" | "90"; label: string }[] = [
  { value: "7", label: "7 дн." },
  { value: "14", label: "14 дн." },
  { value: "30", label: "30 дн." },
  { value: "90", label: "90 дн." },
];

const EQUATION_OP: Record<string, string | null> = {
  net_sales: null,
  cogs: "−",
  channel_and_tax_costs: "−",
  net_profit: "=",
};

function deltaToneClass(row: OverviewPnlRow): string {
  const isCostRow = row.key === "cogs" || row.key === "channel_and_tax_costs";
  const neg = isNegativeDecimal(row.delta_rub);
  const pos = isPositiveDecimal(row.delta_rub);
  if (isCostRow ? neg : pos) return "text-[#1F6E43]";
  if (isCostRow ? pos : neg) return "text-[#B42318]";
  return "text-[#52504A]";
}

export function IncidentsScreen({
  refreshTick,
  selectedAnomalyId,
  onSelectAnomaly,
  onActiveCountChange,
}: {
  refreshTick: number;
  selectedAnomalyId: string | null;
  onSelectAnomaly: (id: string | null) => void;
  onActiveCountChange: (count: number) => void;
}) {
  const { session, clearSandbox } = useSandbox();
  const [channel, setChannel] = useState<ChannelFilter>("all");
  const [days, setDays] = useState<"7" | "14" | "30" | "90">("30");
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [anomaliesRes, setAnomaliesRes] = useState<AnomalyListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [showCostBreakdown, setShowCostBreakdown] = useState(false);
  const [exportingFmt, setExportingFmt] = useState<ExportFormat | null>(null);
  const [localRefresh, setLocalRefresh] = useState(0);
  const [cursorIdx, setCursorIdx] = useState<number>(0);

  const channelParam: ChannelCode | null = channel === "all" ? null : channel;

  const loadAll = useCallback(
    async (signal?: AbortSignal) => {
      setErrorMsg(null);
      try {
        const [ov, an] = await Promise.all([
          fetchOverview({
            days: Number(days),
            channel: channelParam,
            sandboxToken: session?.token,
            signal,
          }),
          fetchAnomalies({
            channel: channelParam,
            includeAbstentions: true,
            sandboxToken: session?.token,
            signal,
          }),
        ]);
        setOverview(ov);
        setAnomaliesRes(an);
        onActiveCountChange(ov.active_anomalies_count);
      } catch (err) {
        if ((err as Error).name === "AbortError") return;
        if (err instanceof ApiError && err.isSandboxExpired) {
          void clearSandbox({ remote: false });
          return;
        }
        setErrorMsg(err instanceof Error ? err.message : "Ошибка загрузки данных");
      } finally {
        setLoading(false);
      }
    },
    [days, channelParam, session?.token, clearSandbox, onActiveCountChange],
  );

  useEffect(() => {
    const ctrl = new AbortController();
    void loadAll(ctrl.signal);
    return () => ctrl.abort();
  }, [loadAll, refreshTick, localRefresh]);

  const items: readonly AnomalyListItem[] = anomaliesRes?.items ?? [];

  useEffect(() => {
    if (cursorIdx >= items.length && items.length > 0) setCursorIdx(items.length - 1);
  }, [items.length, cursorIdx]);

  // Keyboard navigation: j / k move cursor, Enter opens incident drawer
  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      if (selectedAnomalyId || items.length === 0) return;
      if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
      const t = ev.target;
      if (
        t instanceof HTMLElement &&
        (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)
      ) {
        return;
      }
      if (ev.key === "j") {
        ev.preventDefault();
        setCursorIdx((i) => Math.min(items.length - 1, i + 1));
      } else if (ev.key === "k") {
        ev.preventDefault();
        setCursorIdx((i) => Math.max(0, i - 1));
      } else if (ev.key === "Enter" && !(t instanceof HTMLButtonElement) && !(t instanceof HTMLAnchorElement)) {
        const picked = items[cursorIdx];
        if (picked) {
          ev.preventDefault();
          onSelectAnomaly(picked.id);
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [items, cursorIdx, selectedAnomalyId, onSelectAnomaly]);

  // Exact BigInt total "Под риском сейчас" (zero JS float math!)
  const riskSummary = useMemo(() => {
    let totalKopeks = 0n;
    let activeCount = 0;
    for (const item of items) {
      if (item.is_abstention) continue;
      if (["dismissed", "resolved", "abstained"].includes(item.status)) continue;
      if (item.estimated_impact_rub) {
        const k = parseKopeks(item.estimated_impact_rub);
        if (k < 0n) {
          totalKopeks += k;
          activeCount += 1;
        }
      }
    }
    return { totalKopeks, activeCount };
  }, [items]);

  const handleListExport = async (fmt: ExportFormat) => {
    setExportingFmt(fmt);
    try {
      await downloadExportFile({
        format: fmt,
        channel: channelParam,
        sandboxToken: session?.token,
      });
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Ошибка экспорта списка");
    } finally {
      setExportingFmt(null);
    }
  };

  const accMeta = overview
    ? (ACCOUNTING_BADGE_META[overview.accounting_badge] ?? ACCOUNTING_BADGE_META.mixed)
    : null;
  const costRow = overview?.pnl_summary.rows.find((r) => r.key === "channel_and_tax_costs");
  const hasBaselineComparison = useMemo(() => {
    if (!overview) return true;
    return overview.pnl_summary.rows.some((r) => parseKopeks(r.previous_rub) !== 0n);
  }, [overview]);

  return (
    <div className="space-y-3">
      {/* Compact single-row filter & accounting contour bar */}
      <div className="flex flex-col gap-2 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex flex-wrap items-center gap-2">
          <SegmentedControl
            ariaLabel="Фильтр каналов"
            options={CHANNEL_OPTIONS}
            value={channel}
            onChange={setChannel}
            size="xs"
          />
          <SegmentedControl
            ariaLabel="Период анализа"
            options={PERIOD_OPTIONS}
            value={days}
            onChange={setDays}
            size="xs"
          />
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {overview && accMeta && (
            <Badge tone={accMeta.tone} title={accMeta.hint}>
              <span>{accMeta.label}</span>
              <span className="font-mono text-[10px] opacity-80">
                · {accMeta.token} ({formatRatioPct(overview.open_cohort_share_pct, { decimals: 0 })})
              </span>
            </Badge>
          )}
          {overview && (
            <span className="text-[11px] text-[#52504A] tabular-nums whitespace-nowrap">
              {formatDateRangeRu(overview.period_start, overview.period_end)}
            </span>
          )}
          <button
            type="button"
            onClick={() => setLocalRefresh((n) => n + 1)}
            aria-label="Обновить данные"
            className="ml-btn ml-btn-ghost ml-btn-sm ml-touch"
          >
            <IconRefresh size={13} />
            <span className="hidden sm:inline">Обновить</span>
          </button>
        </div>
      </div>

      {errorMsg && <InlineAlert tone="crimson">{errorMsg}</InlineAlert>}

      {/* Unified 4-cell P&L Equation Strip (aligned baselines, zero shadows) + Risk Anchor bar */}
      <section aria-label="Сводка P&L и сумма под риском" className="ml-sheet">
        <div className="ml-hairline-grid !border-0 grid-cols-1 sm:grid-cols-2 lg:grid-cols-4">
          {loading && !overview
            ? Array.from({ length: 4 }).map((_, i) => (
                <div key={i} className="bg-white px-4 py-3 space-y-1.5">
                  <SkeletonBlock className="h-3 w-24" />
                  <SkeletonBlock className="h-6 w-36" />
                  <SkeletonBlock className="h-3.5 w-28" />
                </div>
              ))
            : overview?.pnl_summary.rows.map((row) => {
                const isNetProfit = row.key === "net_profit";
                const op = EQUATION_OP[row.key] ?? null;
                return (
                  <div
                    key={row.key}
                    className={`relative flex flex-col justify-between px-4 py-2.5 min-h-[82px] ${
                      isNetProfit ? "bg-[#F8F7F3]" : "bg-white"
                    }`}
                  >
                    {op && (
                      <span
                        aria-hidden="true"
                        className="hidden lg:flex absolute -left-[9px] top-1/2 -translate-y-1/2 h-[18px] w-[18px] items-center justify-center rounded-full border border-[#C9C6BC] bg-[#F4F3EF] font-mono text-[11px] font-bold text-[#52504A] z-10"
                      >
                        {op}
                      </span>
                    )}
                    <div className="flex items-center justify-between gap-2">
                      <span className="ml-kicker truncate">{row.label_ru}</span>
                      {isNetProfit && row.margin_pct && (
                        <span
                          className={`font-mono text-[10px] font-semibold tabular-nums whitespace-nowrap ${
                            isNegativeDecimal(row.margin_pct)
                              ? "text-[#B42318]"
                              : "text-[#1F6E43]"
                          }`}
                        >
                          маржа {formatRatioPct(row.margin_pct)}
                        </span>
                      )}
                    </div>

                    <div
                      className={`text-[21px] font-bold leading-tight tracking-[-0.02em] tabular-nums ${
                        isNetProfit && isNegativeDecimal(row.current_rub)
                          ? "text-[#B42318]"
                          : "text-[#141413]"
                      }`}
                    >
                      {formatRub(row.current_rub)}
                    </div>

                    {hasBaselineComparison ? (
                      <div className="flex items-baseline justify-between gap-2 text-[11px] tabular-nums">
                        <span className={`font-semibold whitespace-nowrap ${deltaToneClass(row)}`}>
                          {formatRub(row.delta_rub, { showSign: true })}
                          {row.delta_pct && (
                            <span className="ml-1 font-medium opacity-85">
                              ({formatRatioPct(row.delta_pct, { showSign: true })})
                            </span>
                          )}
                        </span>
                        <span className="text-[#78756D] whitespace-nowrap truncate">
                          пред. {formatRub(row.previous_rub)}
                        </span>
                      </div>
                    ) : (
                      <div className="text-[11px] text-[#78756D] truncate">
                        {days === "90"
                          ? "Вся база 90 дн. · без сравнения"
                          : "Нет пред. базы · без сравнения"}
                      </div>
                    )}
                  </div>
                );
              })}
        </div>

        {/* Dedicated aligned footer bar: Risk Anchor (BigInt) + Cost Breakdown toggle */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#E2E0D8] bg-[#F8F7F3] px-4 py-1.5 text-[11px]">
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 tabular-nums">
            <span className="ml-kicker">Под риском сейчас</span>
            <span
              className={`text-[13px] font-bold ${
                riskSummary.totalKopeks < 0n ? "text-[#B42318]" : "text-[#1F6E43]"
              }`}
            >
              {riskSummary.totalKopeks < 0n
                ? formatKopeksRub(riskSummary.totalKopeks)
                : "0 ₽"}
            </span>
            <span className="ml-mono-token">
              {riskSummary.activeCount} активн. инц. · BigInt
            </span>
          </div>

          {costRow?.cost_breakdown && (
            <button
              type="button"
              onClick={() => setShowCostBreakdown((v) => !v)}
              aria-expanded={showCostBreakdown}
              className="inline-flex items-center gap-1 font-medium text-[#0D4F55] hover:underline cursor-pointer"
            >
              <span>Детализация расходов (без COGS)</span>
              <IconChevronDown
                size={13}
                className={`transition-transform ${showCostBreakdown ? "rotate-180" : ""}`}
              />
            </button>
          )}
        </div>

        {showCostBreakdown && costRow?.cost_breakdown && (
          <dl className="ml-hairline-grid !border-x-0 !border-b-0 grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 text-[11px] tabular-nums">
            {(
              [
                ["Логистика", costRow.cost_breakdown.logistics_rub],
                ["Хранение", costRow.cost_breakdown.storage_rub],
                ["Комиссия", costRow.cost_breakdown.commission_rub],
                ["Штрафы", costRow.cost_breakdown.fines_rub],
                ["Реклама (DRR)", costRow.cost_breakdown.ad_spend_rub],
                ["Налоги (УСН+НДС)", costRow.cost_breakdown.tax_est_rub],
              ] as const
            ).map(([lbl, val]) => (
              <div key={lbl} className="bg-white px-3 py-2 flex items-baseline justify-between gap-2">
                <dt className="text-[#52504A] truncate">{lbl}</dt>
                <dd className="font-semibold text-[#141413] whitespace-nowrap">{formatRub(val)}</dd>
              </div>
            ))}
          </dl>
        )}
      </section>

      {/* ResizeObserver Profit Timeseries Chart with Incident Swimlanes */}
      <section className="ml-sheet px-4 py-2.5">
        <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-baseline gap-2">
            <h1 className="text-[13px] font-bold text-[#141413]">
              Дневная прибыль, выручка и дорожки инцидентов
            </h1>
            <span className="ml-mono-token">MAD/DOW · OOS · Decimal</span>
          </div>
          {overview && overview.is_sandbox && (
            <Badge tone="indigo">
              CoW:{" "}
              <span className="font-mono">
                +{overview.sandbox_override_count}{" "}
                {pluralRu(overview.sandbox_override_count, "строка", "строки", "строк")}
              </span>
            </Badge>
          )}
        </div>

        {loading && !overview ? (
          <SkeletonBlock className="h-[180px] w-full" />
        ) : overview ? (
          <ProfitTimeseriesChart
            points={overview.timeseries}
            selectedAnomalyId={selectedAnomalyId}
            onSelectAnomaly={(id) => onSelectAnomaly(id)}
          />
        ) : null}
      </section>

      {/* Flat Mineral Ledger Incident Feed (6–8 rows visible above 1440×900 fold) */}
      <section className="ml-sheet overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#E2E0D8] px-4 py-2">
          <div className="flex flex-wrap items-baseline gap-2">
            <h2 className="text-[13px] font-bold text-[#141413]">Реестр инцидентов</h2>
            <span className="ml-mono-token tabular-nums">
              {items.length} {pluralRu(items.length, "запись", "записи", "записей")}
            </span>
            <span className="hidden lg:inline ml-mono-token">· j/k навигация · Enter открыть</span>
          </div>

          <div className="flex items-center gap-1">
            <span className="hidden sm:inline text-[11px] text-[#78756D] mr-1">Экспорт:</span>
            {(["csv", "xlsx", "md"] as const).map((fmt) => (
              <button
                key={fmt}
                type="button"
                disabled={exportingFmt !== null}
                onClick={() => void handleListExport(fmt)}
                className="ml-btn ml-btn-ghost ml-btn-sm font-mono uppercase"
              >
                <IconDownload size={11} />
                <span>{exportingFmt === fmt ? "…" : fmt}</span>
              </button>
            ))}
          </div>
        </div>

        {/* Column Header (Desktop — responsive columns prevent title collapse at 768–1024px) */}
        <div className="hidden md:grid md:grid-cols-[108px_68px_minmax(0,1fr)_116px_18px] lg:grid-cols-[108px_68px_minmax(0,1fr)_92px_118px_18px] xl:grid-cols-[120px_72px_minmax(0,1fr)_96px_176px_124px_20px] items-center gap-3 border-b border-[#E2E0D8] bg-[#F8F7F3] px-4 py-1.5 ml-kicker">
          <span>Статус</span>
          <span>Канал</span>
          <span>Инцидент / инвариант</span>
          <span className="hidden lg:inline">Период</span>
          <span className="hidden xl:inline">SKU / склад</span>
          <span className="text-right">Потери / эффект</span>
          <span aria-hidden="true" />
        </div>

        {loading && items.length === 0 ? (
          <div className="divide-y divide-[#E2E0D8]">
            {Array.from({ length: 6 }).map((_, i) => (
              <div key={i} className="px-4 py-3">
                <SkeletonBlock className="h-4 w-full" />
              </div>
            ))}
          </div>
        ) : items.length === 0 ? (
          <div className="px-4 py-8 text-center text-xs text-[#78756D]">
            Для выбранного канала активных инцидентов нет.
          </div>
        ) : (
          <div className="divide-y divide-[#E2E0D8]">
            {items.map((item, idx) => {
              const sev = SEVERITY_META[item.severity] ?? {
                label: item.severity,
                tone: "slate" as const,
                dot: "#78756D",
              };
              const st = STATUS_META[item.status] ?? {
                label: item.status,
                token: item.status,
                tone: "slate" as const,
              };
              const isSelected = selectedAnomalyId === item.id;
              const isCursor = !selectedAnomalyId && idx === cursorIdx;
              const rowBg = isSelected
                ? "bg-[#E6EFEF]/80 shadow-[inset_2px_0_0_#0D4F55]"
                : isCursor
                  ? "bg-[#F8F7F3] md:shadow-[inset_2px_0_0_#0D4F55]"
                  : item.is_abstention
                    ? "bg-[#F4F3EF]/45 hover:bg-[#ECEAE3]/60"
                    : "bg-white hover:bg-[#F8F7F3]";

              return (
                <button
                  key={item.id}
                  type="button"
                  onMouseEnter={() => setCursorIdx(idx)}
                  onClick={() => onSelectAnomaly(item.id)}
                  className={`w-full text-left px-4 py-2 md:py-0 md:min-h-[42px] transition-colors cursor-pointer ${rowBg}`}
                >
                  {/* Desktop responsive ledger row (keeps >=376px title column at 768–1440px) */}
                  <div className="hidden md:grid md:grid-cols-[108px_68px_minmax(0,1fr)_116px_18px] lg:grid-cols-[108px_68px_minmax(0,1fr)_92px_118px_18px] xl:grid-cols-[120px_72px_minmax(0,1fr)_96px_176px_124px_20px] items-center gap-3">
                    <div className="flex items-center gap-1.5 min-w-0">
                      <span
                        className="h-2 w-2 rounded-full shrink-0"
                        style={{ backgroundColor: item.is_abstention ? "#78756D" : sev.dot }}
                        title={sev.label}
                      />
                      <span className="text-[12px] font-medium text-[#141413] truncate">
                        {item.is_abstention ? "Недостаточно" : st.label}
                      </span>
                    </div>

                    <div className="flex items-center gap-1.5 font-mono text-[11px] font-medium text-[#52504A] whitespace-nowrap">
                      <span
                        className="h-1.5 w-1.5 rounded-full shrink-0"
                        style={{ backgroundColor: CHANNEL_DOT_COLORS[item.channel_code] ?? "#78756D" }}
                      />
                      <span>{CHANNEL_MONO_LABELS[item.channel_code] ?? item.channel_code}</span>
                    </div>

                    <div className="flex items-baseline gap-2 min-w-0">
                      <span className="text-[13px] font-medium text-[#141413] truncate">
                        {item.title_ru}
                      </span>
                      <span className="ml-mono-token shrink-0">
                        {item.is_abstention ? "abstention" : (item.invariant_code ?? item.anomaly_kind)}
                      </span>
                      {item.sandbox_id && (
                        <span className="ml-badge ml-badge-accent !py-0 font-mono shrink-0">CoW</span>
                      )}
                    </div>

                    <span className="hidden lg:inline text-[11px] text-[#52504A] tabular-nums whitespace-nowrap">
                      {formatDateRangeRu(item.period_start, item.period_end)}
                    </span>

                    <span
                      className="hidden xl:inline text-[11px] text-[#52504A] truncate"
                      title={
                        item.warehouse_code
                          ? `${item.sku_code ?? "—"} · ${formatWarehouseRu(item.warehouse_code)}`
                          : (item.sku_code ?? "—")
                      }
                    >
                      <span className="font-mono text-[#141413]">{item.sku_code ?? "—"}</span>
                      {item.warehouse_code ? ` · ${formatWarehouseRu(item.warehouse_code)}` : ""}
                    </span>

                    <div className="text-right tabular-nums whitespace-nowrap">
                      {item.is_abstention ? (
                        <span className="ml-mono-token">abstention</span>
                      ) : (
                        <span
                          className={`text-[13px] font-semibold ${
                            isNegativeDecimal(item.estimated_impact_rub)
                              ? "text-[#B42318]"
                              : "text-[#1F6E43]"
                          }`}
                        >
                          {formatRub(item.estimated_impact_rub, { showSign: true })}
                        </span>
                      )}
                    </div>

                    <IconChevronRight size={14} className="text-[#78756D] justify-self-end" />
                  </div>

                  {/* Mobile compact 2-line ledger card (360px safe, >=44px target) */}
                  <div className="flex flex-col gap-1 py-1 md:hidden min-h-[44px] justify-center">
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex items-center gap-1.5 min-w-0">
                        <span
                          className="h-2 w-2 rounded-full shrink-0"
                          style={{ backgroundColor: item.is_abstention ? "#78756D" : sev.dot }}
                        />
                        <span className="text-[13px] font-semibold text-[#141413] leading-snug truncate">
                          {item.title_ru}
                        </span>
                      </div>
                      <span
                        className={`text-[13px] font-semibold tabular-nums whitespace-nowrap shrink-0 ${
                          item.is_abstention
                            ? "text-[#78756D]"
                            : isNegativeDecimal(item.estimated_impact_rub)
                              ? "text-[#B42318]"
                              : "text-[#1F6E43]"
                        }`}
                      >
                        {item.is_abstention
                          ? "—"
                          : formatRub(item.estimated_impact_rub, { showSign: true })}
                      </span>
                    </div>
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-[#52504A]">
                      <span className="inline-flex items-center gap-1 font-mono">
                        <span
                          className="h-1.5 w-1.5 rounded-full"
                          style={{ backgroundColor: CHANNEL_DOT_COLORS[item.channel_code] ?? "#78756D" }}
                        />
                        {CHANNEL_MONO_LABELS[item.channel_code] ?? item.channel_code}
                      </span>
                      <span className="ml-mono-token">
                        {item.is_abstention ? "abstention" : (item.invariant_code ?? item.anomaly_kind)}
                      </span>
                      <span className="tabular-nums">
                        {formatDateRangeRu(item.period_start, item.period_end)}
                      </span>
                      {item.sku_code && <span className="ml-mono-token">{item.sku_code}</span>}
                      {item.warehouse_code && (
                        <span className="truncate">{formatWarehouseRu(item.warehouse_code)}</span>
                      )}
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
        )}
      </section>

      {/* Investigation Drawer / Mobile Bottom Sheet */}
      {selectedAnomalyId && (
        <IncidentDrawer
          anomalyId={selectedAnomalyId}
          refreshTrigger={refreshTick + localRefresh}
          onClose={() => onSelectAnomaly(null)}
          onIncidentMutated={(nextId) => {
            onSelectAnomaly(nextId);
            setLocalRefresh((n) => n + 1);
          }}
        />
      )}
    </div>
  );
}
