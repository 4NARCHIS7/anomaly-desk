import { useCallback, useEffect, useState } from "react";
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
  Card,
  InlineAlert,
  SegmentedControl,
  SkeletonBlock,
} from "../components/ui/Primitives";
import {
  formatDateRangeRu,
  formatRatioPct,
  formatRub,
  isNegativeDecimal,
  isPositiveDecimal,
} from "../lib/format";
import {
  ACCOUNTING_BADGE_META,
  CHANNEL_BADGE_CLASSES,
  CHANNEL_LABELS,
  INVARIANT_LABELS,
  PROPOSED_ACTION_LABELS,
  SEVERITY_META,
  STATUS_META,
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

function PnlDeltaBadge({ row }: { row: OverviewPnlRow }) {
  // For costs/COGS, lower delta (negative) is favorable; for sales/profit, positive delta is favorable
  const isCostRow = row.key === "cogs" || row.key === "channel_and_tax_costs";
  const neg = isNegativeDecimal(row.delta_rub);
  const pos = isPositiveDecimal(row.delta_rub);
  const favorable = isCostRow ? neg : pos;
  const unfavorable = isCostRow ? pos : neg;
  const color = favorable
    ? "text-emerald-700 bg-emerald-50 border-emerald-200"
    : unfavorable
      ? "text-rose-700 bg-rose-50 border-rose-200"
      : "text-slate-600 bg-slate-100 border-slate-200";

  return (
    <span
      className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 font-mono text-[11px] font-semibold tabular-nums ${color}`}
    >
      <span>{formatRub(row.delta_rub, { showSign: true })}</span>
      {row.delta_pct && <span>({formatRatioPct(row.delta_pct, { showSign: true })})</span>}
    </span>
  );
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
  const items: readonly AnomalyListItem[] = anomaliesRes?.items ?? [];

  return (
    <div className="space-y-4">
      {/* Control Strip: Channel + Period + Accounting Contour Badge */}
      <div className="flex flex-col gap-2.5 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex flex-wrap items-center gap-2">
          <SegmentedControl
            ariaLabel="Фильтр каналов"
            options={CHANNEL_OPTIONS}
            value={channel}
            onChange={setChannel}
          />
          <SegmentedControl
            ariaLabel="Период анализа"
            options={PERIOD_OPTIONS}
            value={days}
            onChange={setDays}
          />
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {overview && accMeta && (
            <Badge tone={accMeta.tone} title={accMeta.hint} className="py-1">
              <span>Контур: {accMeta.label}</span>
              <span className="font-mono text-[10px] opacity-80">
                (откр. когорты {formatRatioPct(overview.open_cohort_share_pct, { decimals: 0 })})
              </span>
            </Badge>
          )}
          {overview && (
            <span className="text-xs text-slate-500 tabular-nums">
              {formatDateRangeRu(overview.period_start, overview.period_end)}
            </span>
          )}
          <button
            type="button"
            onClick={() => setLocalRefresh((n) => n + 1)}
            aria-label="Обновить данные"
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <IconRefresh size={13} />
            <span className="hidden sm:inline">Обновить</span>
          </button>
        </div>
      </div>

      {errorMsg && <InlineAlert tone="crimson">{errorMsg}</InlineAlert>}

      {/* 4 Classic P&L Facade Rows */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {loading && !overview
          ? Array.from({ length: 4 }).map((_, i) => (
              <Card key={i} className="p-4 space-y-2">
                <SkeletonBlock className="h-3.5 w-28" />
                <SkeletonBlock className="h-7 w-40" />
                <SkeletonBlock className="h-4 w-32" />
              </Card>
            ))
          : overview?.pnl_summary.rows.map((row) => {
              const isNetProfit = row.key === "net_profit";
              const isChannelCosts = row.key === "channel_and_tax_costs";
              return (
                <Card
                  key={row.key}
                  className={`p-4 flex flex-col justify-between gap-2 ${
                    isNetProfit ? "ring-1 ring-indigo-200/80 bg-gradient-to-b from-white to-indigo-50/25" : ""
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <span className="text-xs font-medium text-slate-600">{row.label_ru}</span>
                    {isNetProfit && row.margin_pct && (
                      <Badge
                        tone={isNegativeDecimal(row.margin_pct) ? "crimson" : "emerald"}
                        className="font-mono tabular-nums"
                      >
                        маржа {formatRatioPct(row.margin_pct)}
                      </Badge>
                    )}
                  </div>

                  <div
                    className={`text-xl sm:text-[22px] font-bold tracking-tight tabular-nums ${
                      isNetProfit && isNegativeDecimal(row.current_rub)
                        ? "text-rose-700"
                        : "text-slate-950"
                    }`}
                  >
                    {formatRub(row.current_rub)}
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-1.5">
                    <PnlDeltaBadge row={row} />
                    <span className="text-[11px] text-slate-400 tabular-nums">
                      было {formatRub(row.previous_rub)}
                    </span>
                  </div>

                  {isChannelCosts && row.cost_breakdown && (
                    <div className="border-t border-slate-100 pt-2">
                      <button
                        type="button"
                        onClick={() => setShowCostBreakdown((v) => !v)}
                        className="flex w-full items-center justify-between text-[11px] font-medium text-indigo-700 hover:text-indigo-900"
                      >
                        <span>Детализация расходов (без COGS)</span>
                        <IconChevronDown
                          size={14}
                          className={`transition-transform ${showCostBreakdown ? "rotate-180" : ""}`}
                        />
                      </button>
                      {showCostBreakdown && (
                        <dl className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-[11px] tabular-nums">
                          {(
                            [
                              ["Логистика", row.cost_breakdown.logistics_rub],
                              ["Хранение", row.cost_breakdown.storage_rub],
                              ["Комиссия", row.cost_breakdown.commission_rub],
                              ["Штрафы", row.cost_breakdown.fines_rub],
                              ["Реклама (DRR)", row.cost_breakdown.ad_spend_rub],
                              ["Налоги (УСН+НДС)", row.cost_breakdown.tax_est_rub],
                            ] as const
                          ).map(([lbl, val]) => (
                            <div key={lbl} className="flex items-center justify-between gap-1">
                              <dt className="text-slate-500">{lbl}</dt>
                              <dd className="font-mono font-medium text-slate-800">
                                {formatRub(val)}
                              </dd>
                            </div>
                          ))}
                        </dl>
                      )}
                    </div>
                  )}
                </Card>
              );
            })}
      </div>

      {/* Profit Timeseries SVG Chart */}
      <Card className="p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-bold text-slate-900">
              Динамика чистой прибыли, промо-окна и инциденты
            </h2>
            <p className="text-xs text-slate-500">
              100% SQL + Decimal · OOS и промо-пики РФ учитываются детектором MAD/DOW
            </p>
          </div>
          {overview && overview.is_sandbox && (
            <Badge tone="indigo">
              CoW дельт в песочнице: {overview.sandbox_override_count}
            </Badge>
          )}
        </div>

        {loading && !overview ? (
          <SkeletonBlock className="h-56 w-full rounded-lg" />
        ) : overview ? (
          <ProfitTimeseriesChart
            points={overview.timeseries}
            onSelectAnomaly={(id) => onSelectAnomaly(id)}
          />
        ) : null}
      </Card>

      {/* Incident Feed */}
      <Card className="overflow-hidden">
        <div className="flex flex-col gap-2.5 border-b border-[#E2E6EC] px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-sm font-bold text-slate-900">
                Лента инцидентов и честный Abstention
              </h2>
              <Badge tone="slate" className="font-mono tabular-nums">
                {items.length}
              </Badge>
            </div>
            <p className="text-xs text-slate-500">
              Отсортировано по финансовым потерям в ₽ · клик открывает Waterfall, Shapley,{" "}
              <code className="font-mono text-indigo-700">{`{{F_id}}`}</code> и Telegram HITL
            </p>
          </div>

          <div className="flex items-center gap-1.5">
            <span className="text-[11px] text-slate-500">Экспорт списка:</span>
            {(["csv", "xlsx", "md"] as const).map((fmt) => (
              <button
                key={fmt}
                type="button"
                disabled={exportingFmt !== null}
                onClick={() => void handleListExport(fmt)}
                className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-slate-50 px-2 py-1 font-mono text-[11px] font-medium uppercase text-slate-700 hover:bg-slate-100 disabled:opacity-50"
              >
                <IconDownload size={12} />
                <span>{exportingFmt === fmt ? "…" : fmt}</span>
              </button>
            ))}
          </div>
        </div>

        {loading && items.length === 0 ? (
          <div className="p-4 space-y-2.5">
            {Array.from({ length: 4 }).map((_, i) => (
              <SkeletonBlock key={i} className="h-16 w-full rounded-lg" />
            ))}
          </div>
        ) : items.length === 0 ? (
          <div className="p-8 text-center text-xs text-slate-500">
            Для выбранного канала активных инцидентов нет.
          </div>
        ) : (
          <div className="divide-y divide-slate-100">
            {items.map((item) => {
              const sev = SEVERITY_META[item.severity] ?? {
                label: item.severity,
                tone: "slate" as const,
                dot: "#64748B",
              };
              const st = STATUS_META[item.status] ?? {
                label: item.status,
                tone: "slate" as const,
              };
              const isSelected = selectedAnomalyId === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => onSelectAnomaly(item.id)}
                  className={`flex w-full flex-col gap-2 px-4 py-3.5 text-left transition-colors sm:flex-row sm:items-center sm:justify-between ${
                    isSelected
                      ? "bg-indigo-50/70"
                      : item.is_abstention
                        ? "bg-slate-50/60 hover:bg-slate-100/70"
                        : "bg-white hover:bg-slate-50/90"
                  }`}
                >
                  <div className="min-w-0 flex-1 space-y-1.5">
                    {/* Layer 1: Severity + Status + Channel + CoW */}
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge tone={sev.tone}>{sev.label}</Badge>
                      <Badge tone={st.tone}>{st.label}</Badge>
                      <span
                        className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-medium ${
                          CHANNEL_BADGE_CLASSES[item.channel_code] ??
                          "bg-slate-100 text-slate-700 border-slate-200"
                        }`}
                      >
                        {CHANNEL_LABELS[item.channel_code] ?? item.channel_code}
                      </span>
                      {item.invariant_code && (
                        <Badge tone="slate">
                          {INVARIANT_LABELS[item.invariant_code] ?? item.invariant_code}
                        </Badge>
                      )}
                      {item.sandbox_id && <Badge tone="indigo">Песочница CoW</Badge>}
                    </div>

                    {/* Title */}
                    <div className="text-[13px] sm:text-sm font-semibold text-slate-900 leading-snug">
                      {item.title_ru}
                    </div>

                    {/* Layer 2: SKU / Warehouse / Date / Bounded Action */}
                    <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[11px] text-slate-500">
                      <span>{formatDateRangeRu(item.period_start, item.period_end)}</span>
                      {item.sku_code && (
                        <span className="font-mono text-slate-700">
                          {item.sku_code}
                          {item.size_code ? ` (${item.size_code})` : ""}
                        </span>
                      )}
                      {item.warehouse_code && <span>Склад: {item.warehouse_code}</span>}
                      {item.proposed_action && (
                        <span className="text-slate-600">
                          → {PROPOSED_ACTION_LABELS[item.proposed_action] ?? item.proposed_action}
                        </span>
                      )}
                    </div>
                  </div>

                  {/* Right Impact Column */}
                  <div className="flex items-center justify-between gap-3 sm:flex-col sm:items-end sm:justify-center shrink-0 pt-1 sm:pt-0 border-t border-slate-100 sm:border-t-0">
                    <div className="text-left sm:text-right">
                      {item.is_abstention ? (
                        <span className="text-xs font-medium text-slate-500">
                          Недостаточно данных
                        </span>
                      ) : (
                        <div
                          className={`font-mono text-sm sm:text-[15px] font-bold tabular-nums ${
                            isNegativeDecimal(item.estimated_impact_rub)
                              ? "text-rose-700"
                              : "text-emerald-700"
                          }`}
                        >
                          {formatRub(item.estimated_impact_rub, { showSign: true })}
                        </div>
                      )}
                      <div className="font-mono text-[10px] text-slate-400">
                        v{item.version} · {item.has_fact_ledger ? "FactLedger ✓" : "SQL"}
                      </div>
                    </div>
                    <IconChevronRight size={16} className="text-slate-400" />
                  </div>
                </button>
              );
            })}
          </div>
        )}
      </Card>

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
