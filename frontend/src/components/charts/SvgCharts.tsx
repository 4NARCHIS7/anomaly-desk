import { useState } from "react";
import type {
  OverviewTimeseriesPoint,
  ShapleyPayload,
  WaterfallPayload,
} from "../../api/types";
import {
  formatDateRu,
  formatPct,
  formatRatioPct,
  formatRub,
  formatRubAxis,
  isNegativeDecimal,
  toSvgNumber,
} from "../../lib/format";
import { PROMO_LABELS, SEVERITY_META } from "../../lib/labels";

/**
 * Custom zero-dependency Inline SVG daily Net Profit + Promo + Anomaly Marker chart.
 * Crisp at 1440px and 360px, keyboard/click accessible, zero canvas overhead.
 */
export function ProfitTimeseriesChart({
  points,
  onSelectAnomaly,
}: {
  points: readonly OverviewTimeseriesPoint[];
  onSelectAnomaly: (anomalyId: string) => void;
}) {
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);

  if (points.length === 0) {
    return (
      <div className="flex h-48 items-center justify-center rounded-lg border border-dashed border-slate-200 text-xs text-slate-500">
        Нет дневных данных за выбранный период
      </div>
    );
  }

  const width = 760;
  const height = 232;
  const padL = 62;
  const padR = 16;
  const padT = 24;
  const padB = 34;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const profitVals = points.map((p) => toSvgNumber(p.net_profit_rub));
  const rawMin = Math.min(...profitVals, 0);
  const rawMax = Math.max(...profitVals, 1000);
  const span = Math.max(rawMax - rawMin, 1000);
  const yMin = rawMin - span * 0.14;
  const yMax = rawMax + span * 0.16;

  const xFor = (idx: number): number =>
    points.length === 1 ? padL + plotW / 2 : padL + (idx / (points.length - 1)) * plotW;
  const yFor = (val: number): number => padT + ((yMax - val) / (yMax - yMin)) * plotH;

  const zeroY = yFor(0);

  const linePath = points
    .map((pt, i) => `${i === 0 ? "M" : "L"} ${xFor(i).toFixed(1)} ${yFor(toSvgNumber(pt.net_profit_rub)).toFixed(1)}`)
    .join(" ");

  const firstX = xFor(0).toFixed(1);
  const lastX = xFor(points.length - 1).toFixed(1);
  const clampedZeroY = Math.max(padT, Math.min(padT + plotH, zeroY));
  const areaPath = `${linePath} L ${lastX} ${clampedZeroY.toFixed(1)} L ${firstX} ${clampedZeroY.toFixed(1)} Z`;

  // 4 horizontal grid ticks
  const ticks = [0, 0.33, 0.66, 1].map((t) => {
    const val = yMin + (yMax - yMin) * (1 - t);
    return { val, y: padT + plotH * t };
  });

  // Group contiguous promo days into shaded bands
  const promoBands: { startIdx: number; endIdx: number; code: string }[] = [];
  for (let i = 0; i < points.length; i += 1) {
    const pt = points[i];
    if (!pt || !pt.is_promo) continue;
    const code = pt.promo_code ?? "promo";
    const prev = promoBands[promoBands.length - 1];
    if (prev && prev.endIdx === i - 1 && prev.code === code) {
      prev.endIdx = i;
    } else {
      promoBands.push({ startIdx: i, endIdx: i, code });
    }
  }

  // Deduplicate anomaly pins: place one clickable pin at the worst profit day inside each incident span
  const anomalyPins: {
    anomalyId: string;
    title: string;
    severity: string;
    isAbstention: boolean;
    idx: number;
    x: number;
    y: number;
  }[] = [];
  const seenAnomaly = new Map<string, { idx: number; minProfit: number; title: string; severity: string; isAbstention: boolean }>();
  points.forEach((pt, idx) => {
    const pVal = toSvgNumber(pt.net_profit_rub);
    for (const marker of pt.anomaly_markers) {
      const existing = seenAnomaly.get(marker.anomaly_id);
      if (!existing || pVal < existing.minProfit) {
        seenAnomaly.set(marker.anomaly_id, {
          idx,
          minProfit: pVal,
          title: marker.title_ru,
          severity: marker.severity,
          isAbstention: marker.is_abstention,
        });
      }
    }
  });
  for (const [anomalyId, info] of seenAnomaly.entries()) {
    anomalyPins.push({
      anomalyId,
      title: info.title,
      severity: info.severity,
      isAbstention: info.isAbstention,
      idx: info.idx,
      x: xFor(info.idx),
      y: yFor(info.minProfit),
    });
  }

  // Pick 5–6 readable X-axis labels
  const step = Math.max(1, Math.ceil(points.length / 6));
  const xLabelIndices: number[] = [];
  for (let i = 0; i < points.length; i += step) {
    xLabelIndices.push(i);
  }
  if (xLabelIndices[xLabelIndices.length - 1] !== points.length - 1) {
    xLabelIndices.push(points.length - 1);
  }

  const activePoint = hoveredIdx !== null ? points[hoveredIdx] ?? null : null;
  const colW = points.length > 1 ? plotW / (points.length - 1) : plotW;

  return (
    <div className="relative">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500">
        <div className="flex flex-wrap items-center gap-3">
          <span className="inline-flex items-center gap-1.5 font-medium text-slate-700">
            <span className="h-2 w-2 rounded-full bg-indigo-600" />
            Чистая прибыль (₽/день)
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-sm bg-amber-100 border border-amber-300" />
            Промо РФ (11.11 / ЧП)
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-rose-600 ring-2 ring-rose-100" />
            Точка инцидента (клик → карточка)
          </span>
        </div>
        {activePoint ? (
          <div className="flex flex-wrap items-center gap-2 rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] text-slate-800 tabular-nums">
            <span className="font-semibold">{formatDateRu(activePoint.op_date)}</span>
            <span>
              Прибыль:{" "}
              <strong
                className={
                  isNegativeDecimal(activePoint.net_profit_rub) ? "text-rose-700" : "text-emerald-700"
                }
              >
                {formatRub(activePoint.net_profit_rub)}
              </strong>
            </span>
            <span className="hidden sm:inline text-slate-500">
              Выручка: {formatRub(activePoint.net_sales_rub)}
            </span>
            {activePoint.promo_code && (
              <span className="rounded bg-amber-100 px-1 font-medium text-amber-900">
                {PROMO_LABELS[activePoint.promo_code] ?? activePoint.promo_code}
              </span>
            )}
          </div>
        ) : (
          <span className="text-slate-400">Наведите на день или нажмите на красную точку</span>
        )}
      </div>

      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="h-auto w-full select-none overflow-visible"
        role="img"
        aria-label="График дневной чистой прибыли с промо-маркерами и инцидентами"
        onMouseLeave={() => setHoveredIdx(null)}
      >
        <defs>
          <linearGradient id="adProfitFill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#4F46E5" stopOpacity="0.18" />
            <stop offset="100%" stopColor="#4F46E5" stopOpacity="0.01" />
          </linearGradient>
        </defs>

        {/* Horizontal grid */}
        {ticks.map((t, i) => (
          <g key={i}>
            <line
              x1={padL}
              y1={t.y}
              x2={width - padR}
              y2={t.y}
              stroke="#E2E8F0"
              strokeWidth="1"
              strokeDasharray="3 3"
            />
            <text
              x={padL - 8}
              y={t.y + 3.5}
              textAnchor="end"
              className="fill-slate-400 text-[10px] tabular-nums"
            >
              {formatRubAxis(t.val)}
            </text>
          </g>
        ))}

        {/* Promo calendar highlight bands */}
        {promoBands.map((b, i) => {
          const x1 = Math.max(padL, xFor(b.startIdx) - colW * 0.45);
          const x2 = Math.min(width - padR, xFor(b.endIdx) + colW * 0.45);
          const label = PROMO_LABELS[b.code] ?? b.code;
          return (
            <g key={i}>
              <rect
                x={x1}
                y={padT}
                width={Math.max(8, x2 - x1)}
                height={plotH}
                fill="#FEF3C7"
                opacity="0.7"
                rx="3"
              />
              <text
                x={(x1 + x2) / 2}
                y={padT - 7}
                textAnchor="middle"
                className="fill-amber-800 text-[10px] font-semibold"
              >
                {label}
              </text>
            </g>
          );
        })}

        {/* Zero baseline */}
        {zeroY >= padT && zeroY <= padT + plotH && (
          <line
            x1={padL}
            y1={zeroY}
            x2={width - padR}
            y2={zeroY}
            stroke="#94A3B8"
            strokeWidth="1.2"
          />
        )}

        {/* Area & Profit polyline */}
        <path d={areaPath} fill="url(#adProfitFill)" />
        <path
          d={linePath}
          fill="none"
          stroke="#4F46E5"
          strokeWidth="2.2"
          strokeLinejoin="round"
          strokeLinecap="round"
        />

        {/* Hover crosshair */}
        {hoveredIdx !== null && activePoint && (
          <g pointerEvents="none">
            <line
              x1={xFor(hoveredIdx)}
              y1={padT}
              x2={xFor(hoveredIdx)}
              y2={padT + plotH}
              stroke="#6366F1"
              strokeWidth="1"
              strokeDasharray="2 2"
            />
            <circle
              cx={xFor(hoveredIdx)}
              cy={yFor(toSvgNumber(activePoint.net_profit_rub))}
              r="4.5"
              fill="#FFFFFF"
              stroke="#4F46E5"
              strokeWidth="2.2"
            />
          </g>
        )}

        {/* Transparent hover columns */}
        {points.map((pt, idx) => {
          const cx = xFor(idx);
          const rx = Math.max(padL, cx - colW / 2);
          const rw = Math.min(width - padR - rx, colW);
          return (
            <rect
              key={pt.op_date}
              x={rx}
              y={padT}
              width={Math.max(4, rw)}
              height={plotH}
              fill="transparent"
              onMouseEnter={() => setHoveredIdx(idx)}
              onClick={() => {
                setHoveredIdx(idx);
                const firstMarker = pt.anomaly_markers[0];
                if (firstMarker) onSelectAnomaly(firstMarker.anomaly_id);
              }}
              className="cursor-pointer"
            />
          );
        })}

        {/* Clickable anomaly pins */}
        {anomalyPins.map((pin) => {
          const dotColor = pin.isAbstention
            ? "#64748B"
            : (SEVERITY_META[pin.severity]?.dot ?? "#E11D48");
          return (
            <g
              key={pin.anomalyId}
              transform={`translate(${pin.x.toFixed(1)}, ${pin.y.toFixed(1)})`}
              role="button"
              tabIndex={0}
              aria-label={`Инцидент: ${pin.title}`}
              onClick={(ev) => {
                ev.stopPropagation();
                onSelectAnomaly(pin.anomalyId);
              }}
              onKeyDown={(ev) => {
                if (ev.key === "Enter" || ev.key === " ") {
                  ev.preventDefault();
                  onSelectAnomaly(pin.anomalyId);
                }
              }}
              onMouseEnter={() => setHoveredIdx(pin.idx)}
              className="cursor-pointer focus:outline-none"
            >
              <circle r="9" fill={dotColor} opacity="0.18" />
              <circle r="5" fill={dotColor} stroke="#FFFFFF" strokeWidth="1.8" />
              <title>{pin.title}</title>
            </g>
          );
        })}

        {/* X-axis dates */}
        {xLabelIndices.map((idx) => {
          const pt = points[idx];
          if (!pt) return null;
          return (
            <text
              key={pt.op_date}
              x={xFor(idx)}
              y={height - 10}
              textAnchor={
                idx === 0 ? "start" : idx === points.length - 1 ? "end" : "middle"
              }
              className="fill-slate-400 text-[10px] tabular-nums"
            >
              {formatDateRu(pt.op_date)}
            </text>
          );
        })}
      </svg>
    </div>
  );
}

/**
 * Additive P&L Waterfall diverging horizontal chart.
 * Reconciles baseline -> exact RUB component deltas -> current (Σ == Δ, works on negative margins).
 */
export function WaterfallChart({ waterfall }: { waterfall: WaterfallPayload }) {
  const nonZero = waterfall.components.filter((c) => toSvgNumber(c.delta_rub) !== 0);
  const items = nonZero.length > 0 ? nonZero : waterfall.components;

  const maxAbs = Math.max(
    100,
    ...items.map((c) => Math.abs(toSvgNumber(c.delta_rub))),
    Math.abs(toSvgNumber(waterfall.delta_net_profit_rub)),
  );

  return (
    <div className="space-y-2.5">
      <div className="grid grid-cols-3 gap-2 rounded-lg border border-slate-200 bg-slate-50/80 p-2.5 text-xs tabular-nums">
        <div>
          <div className="text-[11px] text-slate-500">База (прибыль)</div>
          <div className="font-semibold text-slate-900">
            {formatRub(waterfall.baseline_net_profit_rub)}
          </div>
          {waterfall.baseline_margin_pct && (
            <div className="text-[11px] text-slate-500">
              маржа {formatPct(waterfall.baseline_margin_pct)}
            </div>
          )}
        </div>
        <div>
          <div className="text-[11px] text-slate-500">Δ прибыли</div>
          <div
            className={`font-semibold ${
              isNegativeDecimal(waterfall.delta_net_profit_rub)
                ? "text-rose-700"
                : "text-emerald-700"
            }`}
          >
            {formatRub(waterfall.delta_net_profit_rub, { showSign: true })}
          </div>
          <div className="text-[11px] text-slate-500">
            Σ = Δ (остаток {formatRub(waterfall.reconciliation_residual_rub, { decimals: 2 })})
          </div>
        </div>
        <div className="text-right">
          <div className="text-[11px] text-slate-500">Текущий период</div>
          <div
            className={`font-semibold ${
              isNegativeDecimal(waterfall.current_net_profit_rub)
                ? "text-rose-700"
                : "text-slate-900"
            }`}
          >
            {formatRub(waterfall.current_net_profit_rub)}
          </div>
          {waterfall.current_margin_pct && (
            <div className="text-[11px] text-slate-500">
              маржа {formatPct(waterfall.current_margin_pct)}
            </div>
          )}
        </div>
      </div>

      <div className="space-y-1.5">
        {items.map((comp) => {
          const val = toSvgNumber(comp.delta_rub);
          const pctWidth = Math.min(100, Math.max(2, (Math.abs(val) / maxAbs) * 100));
          const neg = isNegativeDecimal(comp.delta_rub);
          return (
            <div key={comp.name} className="grid grid-cols-[118px_1fr_92px] items-center gap-2 text-xs">
              <span className="truncate text-slate-700" title={comp.label_ru}>
                {comp.label_ru}
              </span>
              <div className="relative h-5 rounded bg-slate-100 overflow-hidden">
                <div className="absolute left-1/2 top-0 bottom-0 w-px bg-slate-300" />
                {neg ? (
                  <div
                    className="absolute top-1 bottom-1 rounded-l bg-rose-500/85"
                    style={{
                      right: "50%",
                      width: `${(pctWidth / 2).toFixed(1)}%`,
                    }}
                  />
                ) : (
                  <div
                    className="absolute top-1 bottom-1 rounded-r bg-emerald-500/85"
                    style={{
                      left: "50%",
                      width: `${(pctWidth / 2).toFixed(1)}%`,
                    }}
                  />
                )}
              </div>
              <span
                className={`text-right font-mono text-[11px] font-semibold tabular-nums ${
                  neg ? "text-rose-700" : val > 0 ? "text-emerald-700" : "text-slate-500"
                }`}
              >
                {formatRub(comp.delta_rub, { showSign: true })}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

/**
 * 3-Factor Shapley Revenue Decomposition (Orders × AOV × Buyout Rate).
 */
export function ShapleyChart({ shapley }: { shapley: ShapleyPayload }) {
  const factors = [
    {
      key: "orders",
      label: "Заказы (шт.)",
      meta: `${shapley.baseline_orders} → ${shapley.current_orders}`,
      delta: shapley.phi_orders_rub,
    },
    {
      key: "aov",
      label: "Средний чек (AOV)",
      meta: `${formatRub(shapley.baseline_aov_rub)} → ${formatRub(shapley.current_aov_rub)}`,
      delta: shapley.phi_aov_rub,
    },
    {
      key: "buyout_rate",
      label: "Процент выкупа",
      meta: `${formatRatioPct(shapley.baseline_buyout_rate)} → ${formatRatioPct(
        shapley.current_buyout_rate,
      )}`,
      delta: shapley.phi_buyout_rub,
    },
  ] as const;

  const maxAbs = Math.max(100, ...factors.map((f) => Math.abs(toSvgNumber(f.delta))));

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-1 text-[11px] text-slate-500">
        <span>R = Заказы × AOV × Выкуп (6 перестановок)</span>
        <span className="font-mono tabular-nums text-slate-700">
          Δ R: {formatRub(shapley.delta_model_rub, { showSign: true })}
        </span>
      </div>

      <div className="space-y-2">
        {factors.map((f) => {
          const val = toSvgNumber(f.delta);
          const neg = isNegativeDecimal(f.delta);
          const isDom = shapley.dominant_driver === f.key;
          const pct = Math.min(100, Math.max(2, (Math.abs(val) / maxAbs) * 100));
          return (
            <div
              key={f.key}
              className={`rounded-lg border p-2 ${
                isDom ? "border-indigo-200 bg-indigo-50/40" : "border-slate-200/80 bg-white"
              }`}
            >
              <div className="mb-1 flex items-center justify-between gap-2 text-xs">
                <div className="flex items-center gap-1.5 min-w-0">
                  <span className="font-medium text-slate-800 truncate">{f.label}</span>
                  {isDom && (
                    <span className="rounded bg-indigo-100 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-800">
                      главный драйвер
                    </span>
                  )}
                </div>
                <span
                  className={`font-mono text-xs font-semibold tabular-nums ${
                    neg ? "text-rose-700" : val > 0 ? "text-emerald-700" : "text-slate-500"
                  }`}
                >
                  {formatRub(f.delta, { showSign: true })}
                </span>
              </div>
              <div className="flex items-center gap-2">
                <div className="relative h-2 flex-1 rounded-full bg-slate-100 overflow-hidden">
                  <div
                    className={`h-full rounded-full ${neg ? "bg-rose-500" : "bg-emerald-500"}`}
                    style={{ width: `${pct.toFixed(1)}%` }}
                  />
                </div>
                <span className="text-[10px] text-slate-500 tabular-nums shrink-0">{f.meta}</span>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
