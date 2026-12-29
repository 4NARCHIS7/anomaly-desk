import { useEffect, useRef, useState } from "react";
import type {
  OverviewTimeseriesPoint,
  ShapleyPayload,
  WaterfallPayload,
} from "../../api/types";
import {
  formatDateRangeRu,
  formatDateRu,
  formatRatioPct,
  formatRub,
  formatRubAxis,
  isNegativeDecimal,
  toSvgNumber,
} from "../../lib/format";
import { PROMO_LABELS, SEVERITY_META } from "../../lib/labels";

interface SwimlaneIncident {
  anomalyId: string;
  title: string;
  severity: string;
  isAbstention: boolean;
  startIdx: number;
  endIdx: number;
  startDate: string;
  endDate: string;
  lane: number;
}

/**
 * Custom zero-dependency ResizeObserver Inline SVG daily Net Profit chart.
 * - 1:1 CSS px rendering (axis labels stay 10–11px even on 360px phones).
 * - Crisp ink line (#141413), zero gradients, micro revenue sparkline.
 * - Non-overlapping swimlane tracks so every single incident is visible & clickable.
 */
export function ProfitTimeseriesChart({
  points,
  selectedAnomalyId,
  onSelectAnomaly,
}: {
  points: readonly OverviewTimeseriesPoint[];
  selectedAnomalyId?: string | null;
  onSelectAnomaly: (anomalyId: string) => void;
}) {
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const [containerWidth, setContainerWidth] = useState<number>(760);
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);
  const [hoveredAnomalyId, setHoveredAnomalyId] = useState<string | null>(null);

  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const measure = () => {
      const next = Math.floor(el.getBoundingClientRect().width);
      if (next > 120) setContainerWidth(next);
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  if (points.length === 0) {
    return (
      <div
        ref={wrapRef}
        className="flex h-36 items-center justify-center border border-dashed border-[#C9C6BC] bg-[#F4F3EF]/50 text-xs text-[#78756D]"
      >
        Нет дневных данных за выбранный период
      </div>
    );
  }

  const isCompact = containerWidth < 460;
  const width = Math.max(260, containerWidth);
  const padL = isCompact ? 46 : 56;
  const padR = isCompact ? 8 : 14;
  const padT = 18;
  const profitH = isCompact ? 96 : 92;
  const revGap = 8;
  const revH = 18;

  // Build unique incident spans across all visible days and pack into non-overlapping lanes
  const spanMap = new Map<string, Omit<SwimlaneIncident, "lane">>();
  points.forEach((pt, idx) => {
    for (const marker of pt.anomaly_markers) {
      const existing = spanMap.get(marker.anomaly_id);
      if (!existing) {
        spanMap.set(marker.anomaly_id, {
          anomalyId: marker.anomaly_id,
          title: marker.title_ru,
          severity: marker.severity,
          isAbstention: marker.is_abstention,
          startIdx: idx,
          endIdx: idx,
          startDate: pt.op_date,
          endDate: pt.op_date,
        });
      } else {
        existing.startIdx = Math.min(existing.startIdx, idx);
        existing.endIdx = Math.max(existing.endIdx, idx);
        if (pt.op_date < existing.startDate) existing.startDate = pt.op_date;
        if (pt.op_date > existing.endDate) existing.endDate = pt.op_date;
      }
    }
  });

  const sortedSpans = Array.from(spanMap.values()).sort(
    (a, b) => a.startIdx - b.startIdx || b.endIdx - b.startIdx - (a.endIdx - a.startIdx) || a.anomalyId.localeCompare(b.anomalyId),
  );
  const laneEndIdx: number[] = [];
  const swimlanes: SwimlaneIncident[] = sortedSpans.map((sp) => {
    let lane = laneEndIdx.findIndex((lastEnd) => lastEnd + 1 < sp.startIdx);
    if (lane === -1) {
      lane = laneEndIdx.length;
      laneEndIdx.push(sp.endIdx);
    } else {
      laneEndIdx[lane] = sp.endIdx;
    }
    return { ...sp, lane };
  });

  const laneCount = laneEndIdx.length;
  const lanePitch = isCompact ? 11 : 9;
  const laneGapTop = laneCount > 0 ? 8 : 0;
  const swimH = laneCount > 0 ? laneCount * lanePitch + 2 : 0;
  const axisH = 20;

  const revTop = padT + profitH + revGap;
  const swimTop = revTop + revH + laneGapTop;
  const height = swimTop + swimH + axisH;

  const plotW = Math.max(120, width - padL - padR);
  const colW = points.length > 1 ? plotW / (points.length - 1) : plotW;

  const profitVals = points.map((p) => toSvgNumber(p.net_profit_rub));
  const rawMin = Math.min(...profitVals, 0);
  const rawMax = Math.max(...profitVals, 1000);
  const span = Math.max(rawMax - rawMin, 1000);
  const yMin = rawMin - span * 0.1;
  const yMax = rawMax + span * 0.12;

  const revVals = points.map((p) => Math.max(0, toSvgNumber(p.net_sales_rub)));
  const maxRev = Math.max(1, ...revVals);

  const xFor = (idx: number): number =>
    points.length === 1 ? padL + plotW / 2 : padL + (idx / (points.length - 1)) * plotW;
  const yFor = (val: number): number => padT + ((yMax - val) / (yMax - yMin)) * profitH;

  const zeroY = yFor(0);
  const linePath = points
    .map(
      (pt, i) =>
        `${i === 0 ? "M" : "L"} ${xFor(i).toFixed(1)} ${yFor(toSvgNumber(pt.net_profit_rub)).toFixed(1)}`,
    )
    .join(" ");

  const ticks = [0, 0.5, 1].map((t) => ({
    val: yMin + (yMax - yMin) * (1 - t),
    y: padT + profitH * t,
  }));

  // Group contiguous promo days
  const promoBands: { startIdx: number; endIdx: number; code: string }[] = [];
  for (let i = 0; i < points.length; i += 1) {
    const pt = points[i];
    if (!pt || !pt.is_promo) continue;
    const code = pt.promo_code ?? "promo";
    const prev = promoBands[promoBands.length - 1];
    if (prev && prev.endIdx === i - 1 && prev.code === code) prev.endIdx = i;
    else promoBands.push({ startIdx: i, endIdx: i, code });
  }

  // Pick crisp non-overlapping X-axis tick indices based on pixel width
  const desiredLabels = isCompact ? 3 : width < 760 ? 5 : 7;
  const step = Math.max(1, Math.ceil((points.length - 1) / Math.max(1, desiredLabels - 1)));
  const xLabelIndices: number[] = [];
  for (let i = 0; i < points.length; i += step) xLabelIndices.push(i);
  const lastIdx = points.length - 1;
  if (xLabelIndices[xLabelIndices.length - 1] !== lastIdx) {
    if (lastIdx - (xLabelIndices[xLabelIndices.length - 1] ?? 0) < step * 0.45 && xLabelIndices.length > 1) {
      xLabelIndices.pop();
    }
    xLabelIndices.push(lastIdx);
  }

  const activePoint = hoveredIdx !== null ? (points[hoveredIdx] ?? null) : null;
  const activeLane = hoveredAnomalyId
    ? (swimlanes.find((s) => s.anomalyId === hoveredAnomalyId) ?? null)
    : null;

  return (
    <div ref={wrapRef} className="w-full min-w-0">
      <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2 text-[11px] text-[#52504A]">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="inline-flex items-center gap-1.5 font-medium text-[#141413]">
            <span className="h-[2px] w-3 bg-[#141413] inline-block" />
            Чистая прибыль
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2 w-2.5 bg-[#C9C6BC] inline-block" />
            Выручка
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2 w-2.5 bg-[#F6EFE2] border border-[#E2CEAC] inline-block" />
            Промо РФ
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-[3px] w-3 bg-[#B42318] inline-block" />
            Инциденты ({swimlanes.length})
          </span>
        </div>

        <div className="min-h-[18px] text-[11px] tabular-nums">
          {activeLane ? (
            <span className="inline-flex items-center gap-1.5 text-[#141413]">
              <span
                className="h-2 w-2 rounded-full shrink-0"
                style={{
                  backgroundColor: activeLane.isAbstention
                    ? "#78756D"
                    : (SEVERITY_META[activeLane.severity]?.dot ?? "#B42318"),
                }}
              />
              <span className="font-medium truncate max-w-[300px] sm:max-w-[420px]">
                {activeLane.title}
              </span>
              <span className="ml-mono-token hidden sm:inline">
                {formatDateRangeRu(activeLane.startDate, activeLane.endDate)}
              </span>
            </span>
          ) : activePoint ? (
            <span className="inline-flex items-center gap-2 text-[#141413]">
              <span className="font-semibold">{formatDateRu(activePoint.op_date)}</span>
              <span
                className={
                  isNegativeDecimal(activePoint.net_profit_rub)
                    ? "font-semibold text-[#B42318]"
                    : "font-semibold text-[#1F6E43]"
                }
              >
                {formatRub(activePoint.net_profit_rub)}
              </span>
              <span className="hidden sm:inline text-[#78756D]">
                выручка {formatRub(activePoint.net_sales_rub)}
              </span>
              {activePoint.promo_code && (
                <span className="ml-badge ml-badge-warn !py-0">
                  {PROMO_LABELS[activePoint.promo_code] ?? activePoint.promo_code}
                </span>
              )}
            </span>
          ) : (
            <span className="text-[#78756D]">
              {isCompact ? "Нажмите на полосу инцидента" : "Наведите на день или полосу инцидента ниже"}
            </span>
          )}
        </div>
      </div>

      <svg
        width={width}
        height={height}
        viewBox={`0 0 ${width} ${height}`}
        className="block select-none"
        role="img"
        aria-label="График дневной чистой прибыли, выручки и дорожек инцидентов"
        onMouseLeave={() => {
          setHoveredIdx(null);
          setHoveredAnomalyId(null);
        }}
      >
        {/* Horizontal dashed grid */}
        {ticks.map((t, i) => (
          <g key={i}>
            <line
              x1={padL}
              y1={t.y}
              x2={width - padR}
              y2={t.y}
              stroke="#E2E0D8"
              strokeWidth="1"
              strokeDasharray="2 3"
            />
            <text
              x={padL - 6}
              y={t.y + 3.5}
              textAnchor="end"
              fontSize="10"
              className="fill-[#78756D] tabular-nums"
            >
              {formatRubAxis(t.val)}
            </text>
          </g>
        ))}

        {/* Promo calendar bands */}
        {promoBands.map((b, i) => {
          const x1 = Math.max(padL, xFor(b.startIdx) - colW * 0.45);
          const x2 = Math.min(width - padR, xFor(b.endIdx) + colW * 0.45);
          return (
            <g key={i}>
              <rect
                x={x1}
                y={padT}
                width={Math.max(6, x2 - x1)}
                height={profitH + revGap + revH}
                fill="#F6EFE2"
                opacity="0.9"
              />
              <text
                x={(x1 + x2) / 2}
                y={padT - 5}
                textAnchor="middle"
                fontSize="10"
                fontWeight="600"
                className="fill-[#9A5B13]"
              >
                {PROMO_LABELS[b.code] ?? b.code}
              </text>
            </g>
          );
        })}

        {/* Highlight band for hovered incident span */}
        {activeLane && (
          <rect
            x={Math.max(padL, xFor(activeLane.startIdx) - colW * 0.35)}
            y={padT}
            width={Math.max(
              6,
              xFor(activeLane.endIdx) - xFor(activeLane.startIdx) + colW * 0.7,
            )}
            height={profitH + revGap + revH}
            fill={activeLane.isAbstention ? "#78756D" : "#B42318"}
            opacity="0.08"
          />
        )}

        {/* Zero baseline */}
        {zeroY >= padT && zeroY <= padT + profitH && (
          <line
            x1={padL}
            y1={zeroY}
            x2={width - padR}
            y2={zeroY}
            stroke="#C9C6BC"
            strokeWidth="1"
          />
        )}

        {/* Crisp ink line (no gradient fill) */}
        <path
          d={linePath}
          fill="none"
          stroke="#141413"
          strokeWidth="1.75"
          strokeLinejoin="round"
          strokeLinecap="round"
        />

        {/* Micro revenue sparkline bars */}
        <line
          x1={padL}
          y1={revTop + revH}
          x2={width - padR}
          y2={revTop + revH}
          stroke="#E2E0D8"
          strokeWidth="1"
        />
        <text
          x={padL - 6}
          y={revTop + revH - 3}
          textAnchor="end"
          fontSize="10"
          className="fill-[#78756D]"
        >
          Выр.
        </text>
        {points.map((pt, i) => {
          const v = revVals[i] ?? 0;
          const bh = Math.max(1, (v / maxRev) * (revH - 1));
          const bw = Math.max(2, Math.min(12, colW * 0.62));
          return (
            <rect
              key={`r-${pt.op_date}`}
              x={xFor(i) - bw / 2}
              y={revTop + revH - bh}
              width={bw}
              height={bh}
              fill={hoveredIdx === i ? "#0D4F55" : "#C9C6BC"}
            />
          );
        })}

        {/* Hover crosshair */}
        {hoveredIdx !== null && activePoint && (
          <g pointerEvents="none">
            <line
              x1={xFor(hoveredIdx)}
              y1={padT}
              x2={xFor(hoveredIdx)}
              y2={revTop + revH}
              stroke="#0D4F55"
              strokeWidth="1"
              strokeDasharray="2 2"
            />
            <circle
              cx={xFor(hoveredIdx)}
              cy={yFor(toSvgNumber(activePoint.net_profit_rub))}
              r="3.5"
              fill="#FFFFFF"
              stroke="#0D4F55"
              strokeWidth="1.8"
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
              height={profitH + revGap + revH}
              fill="transparent"
              onMouseEnter={() => {
                setHoveredIdx(idx);
                setHoveredAnomalyId(null);
              }}
              className="cursor-crosshair"
            />
          );
        })}

        {/* Non-overlapping swimlane tracks for ALL incidents */}
        {swimlanes.length > 0 && (
          <g>
            <text
              x={padL - 6}
              y={swimTop + Math.min(swimH, 10) - 1}
              textAnchor="end"
              fontSize="10"
              className="fill-[#78756D]"
            >
              Инц.
            </text>
            {Array.from({ length: laneCount }).map((_, laneIdx) => (
              <line
                key={`ln-${laneIdx}`}
                x1={padL}
                y1={swimTop + laneIdx * lanePitch + lanePitch / 2}
                x2={width - padR}
                y2={swimTop + laneIdx * lanePitch + lanePitch / 2}
                stroke="#ECEAE3"
                strokeWidth="1"
              />
            ))}
            {swimlanes.map((sp) => {
              const color = sp.isAbstention
                ? "#78756D"
                : (SEVERITY_META[sp.severity]?.dot ?? "#B42318");
              const x1 = xFor(sp.startIdx);
              const x2 = xFor(sp.endIdx);
              const barX = Math.max(padL, x1 - (sp.startIdx === sp.endIdx ? 3 : 2));
              const barW = Math.max(8, x2 - x1 + (sp.startIdx === sp.endIdx ? 6 : 4));
              const cy = swimTop + sp.lane * lanePitch + lanePitch / 2;
              const isActive =
                hoveredAnomalyId === sp.anomalyId || selectedAnomalyId === sp.anomalyId;
              return (
                <g
                  key={sp.anomalyId}
                  role="button"
                  tabIndex={0}
                  aria-label={`Инцидент: ${sp.title}`}
                  onMouseEnter={() => setHoveredAnomalyId(sp.anomalyId)}
                  onFocus={() => setHoveredAnomalyId(sp.anomalyId)}
                  onBlur={() => setHoveredAnomalyId(null)}
                  onClick={() => onSelectAnomaly(sp.anomalyId)}
                  onKeyDown={(ev) => {
                    if (ev.key === "Enter" || ev.key === " ") {
                      ev.preventDefault();
                      onSelectAnomaly(sp.anomalyId);
                    }
                  }}
                  className="cursor-pointer"
                >
                  {/* Generous invisible hit area */}
                  <rect
                    x={barX - 3}
                    y={cy - lanePitch / 2}
                    width={Math.min(width - padR - (barX - 3), barW + 6)}
                    height={lanePitch}
                    fill="transparent"
                  />
                  {/* Span bar */}
                  <rect
                    x={barX}
                    y={cy - (isActive ? 2.5 : 1.75)}
                    width={Math.min(width - padR - barX, barW)}
                    height={isActive ? 5 : 3.5}
                    rx="1"
                    fill={color}
                    opacity={isActive ? 1 : 0.85}
                  />
                  {/* Endpoint dot for instant scan */}
                  <circle
                    cx={Math.min(width - padR - 2, barX + Math.min(width - padR - barX, barW))}
                    cy={cy}
                    r={isActive ? 3.5 : 2.5}
                    fill={color}
                    stroke="#FFFFFF"
                    strokeWidth="1"
                  />
                  <title>{`${sp.title} (${formatDateRangeRu(sp.startDate, sp.endDate)})`}</title>
                </g>
              );
            })}
          </g>
        )}

        {/* Crisp 1:1 X-axis dates (10px even at 360px!) */}
        {xLabelIndices.map((idx) => {
          const pt = points[idx];
          if (!pt) return null;
          return (
            <text
              key={pt.op_date}
              x={xFor(idx)}
              y={height - 5}
              textAnchor={
                idx === 0 ? "start" : idx === lastIdx ? "end" : "middle"
              }
              fontSize="10"
              className="fill-[#78756D] tabular-nums"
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
 * True stepped cumulative SVG P&L Waterfall Bridge.
 * - Desktop (>= 480px): horizontal bridge with dashed vertical connectors, full labels, hatched < 0 zone.
 * - Mobile (< 480px, incl. 360px): stacked cumulative SVG rails at 100% width (zero label clipping).
 */
export function WaterfallChart({ waterfall }: { waterfall: WaterfallPayload }) {
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const [containerWidth, setContainerWidth] = useState<number>(600);

  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const measure = () => {
      const next = Math.floor(el.getBoundingClientRect().width);
      if (next > 120) setContainerWidth(next);
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const baseVal = toSvgNumber(waterfall.baseline_net_profit_rub);
  const endVal = toSvgNumber(waterfall.current_net_profit_rub);
  const nonZero = waterfall.components.filter((c) => toSvgNumber(c.delta_rub) !== 0);
  const items = nonZero.length > 0 ? nonZero : waterfall.components;

  interface BridgeStep {
    key: string;
    label: string;
    deltaRaw: string;
    start: number;
    end: number;
    isAnchor: boolean;
    neg: boolean;
  }

  let running = baseVal;
  const steps: BridgeStep[] = [
    {
      key: "__base",
      label: "База (чистая прибыль)",
      deltaRaw: waterfall.baseline_net_profit_rub,
      start: 0,
      end: baseVal,
      isAnchor: true,
      neg: baseVal < 0,
    },
  ];
  for (const comp of items) {
    const d = toSvgNumber(comp.delta_rub);
    const next = running + d;
    steps.push({
      key: comp.name,
      label: comp.label_ru,
      deltaRaw: comp.delta_rub,
      start: running,
      end: next,
      isAnchor: false,
      neg: isNegativeDecimal(comp.delta_rub),
    });
    running = next;
  }
  steps.push({
    key: "__end",
    label: "Текущий период",
    deltaRaw: waterfall.current_net_profit_rub,
    start: 0,
    end: endVal,
    isAnchor: true,
    neg: endVal < 0,
  });

  const allVals = [0, baseVal, endVal, ...steps.flatMap((s) => [s.start, s.end])];
  const minV = Math.min(...allVals);
  const maxV = Math.max(...allVals);
  const padV = Math.max(Math.abs(maxV - minV) * 0.08, 100);
  const dMin = minV < 0 ? minV - padV : 0;
  const dMax = maxV > 0 ? maxV + padV : padV;
  const dSpan = Math.max(dMax - dMin, 1);

  const isMobile = containerWidth < 480;
  const rowH = 26;
  const gapY = 4;
  const labelW = isMobile ? 0 : Math.min(200, Math.max(168, Math.floor(containerWidth * 0.34)));
  const valueW = isMobile ? 0 : 108;
  const trackW = Math.max(120, containerWidth - labelW - valueW - (isMobile ? 0 : 16));
  const xOf = (val: number): number => ((val - dMin) / dSpan) * trackW;
  const zeroX = xOf(0);
  const patternId = isMobile ? "mlWfHatchMob" : "mlWfHatchDesk";

  return (
    <div ref={wrapRef} className="space-y-2.5 min-w-0">
      {/* Compact hairline reconciliation header */}
      <div className="ml-hairline-grid grid-cols-3 text-xs tabular-nums">
        <div className="bg-[#F8F7F3] px-2.5 py-2">
          <div className="ml-kicker">База</div>
          <div className="mt-0.5 font-semibold text-[#141413]">
            {formatRub(waterfall.baseline_net_profit_rub)}
          </div>
          {waterfall.baseline_margin_pct && (
            <div className="text-[10px] text-[#78756D]">
              маржа {formatRatioPct(waterfall.baseline_margin_pct)}
            </div>
          )}
        </div>
        <div className="bg-[#F8F7F3] px-2.5 py-2">
          <div className="ml-kicker">Δ прибыли</div>
          <div
            className={`mt-0.5 font-semibold ${
              isNegativeDecimal(waterfall.delta_net_profit_rub)
                ? "text-[#B42318]"
                : "text-[#1F6E43]"
            }`}
          >
            {formatRub(waterfall.delta_net_profit_rub, { showSign: true })}
          </div>
          <div className="font-mono text-[10px] text-[#78756D]">
            Σ = Δ · ост. {formatRub(waterfall.reconciliation_residual_rub, { decimals: 2 })}
          </div>
        </div>
        <div className="bg-[#F8F7F3] px-2.5 py-2 text-right">
          <div className="ml-kicker">Итог</div>
          <div
            className={`mt-0.5 font-semibold ${
              isNegativeDecimal(waterfall.current_net_profit_rub)
                ? "text-[#B42318]"
                : "text-[#141413]"
            }`}
          >
            {formatRub(waterfall.current_net_profit_rub)}
          </div>
          {waterfall.current_margin_pct && (
            <div className="text-[10px] text-[#78756D]">
              маржа {formatRatioPct(waterfall.current_margin_pct)}
            </div>
          )}
        </div>
      </div>

      {/* Shared SVG hatch definition for negative-profit territory */}
      <svg width="0" height="0" className="absolute pointer-events-none" aria-hidden="true">
        <defs>
          <pattern id={patternId} width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <rect width="6" height="6" fill="#F9EAE8" />
            <line x1="0" y1="0" x2="0" y2="6" stroke="#B42318" strokeOpacity="0.32" strokeWidth="1.5" />
          </pattern>
        </defs>
      </svg>

      {isMobile ? (
        /* Mobile stacked cumulative rails (100% width, zero clipped labels) */
        <div className="divide-y divide-[#E2E0D8] border-y border-[#E2E0D8]">
          {steps.map((s, idx) => {
            const left = Math.min(xOf(s.start), xOf(s.end));
            const right = Math.max(xOf(s.start), xOf(s.end));
            const barW = Math.max(2, right - left);
            const prevStep = idx > 0 ? steps[idx - 1] : null;
            const belowZero = Math.min(s.start, s.end) < 0;
            const fill = s.isAnchor
              ? s.neg
                ? `url(#${patternId})`
                : "#141413"
              : s.neg
                ? belowZero
                  ? `url(#${patternId})`
                  : "#B42318"
                : "#1F6E43";
            const stroke = s.neg && (s.isAnchor || belowZero) ? "#B42318" : "none";
            return (
              <div key={s.key} className={`py-1.5 ${s.isAnchor ? "bg-[#F8F7F3] px-1" : ""}`}>
                <div className="mb-1 flex items-baseline justify-between gap-2 text-[12px]">
                  <span className={s.isAnchor ? "font-semibold text-[#141413]" : "text-[#52504A]"}>
                    {s.label}
                  </span>
                  <span
                    className={`font-semibold tabular-nums whitespace-nowrap ${
                      s.isAnchor
                        ? s.neg
                          ? "text-[#B42318]"
                          : "text-[#141413]"
                        : s.neg
                          ? "text-[#B42318]"
                          : "text-[#1F6E43]"
                    }`}
                  >
                    {formatRub(s.deltaRaw, { showSign: !s.isAnchor })}
                  </span>
                </div>
                <svg
                  width={trackW}
                  height={16}
                  viewBox={`0 0 ${trackW} 16`}
                  className="block w-full"
                  aria-hidden="true"
                >
                  {dMin < 0 && (
                    <rect x={0} y={0} width={Math.max(0, zeroX)} height={16} fill="#F9EAE8" opacity="0.55" />
                  )}
                  <line x1={zeroX} y1={0} x2={zeroX} y2={16} stroke="#C9C6BC" strokeWidth="1" />
                  {prevStep && !s.isAnchor && (
                    <line
                      x1={xOf(prevStep.end)}
                      y1={0}
                      x2={xOf(prevStep.end)}
                      y2={16}
                      stroke="#78756D"
                      strokeWidth="1"
                      strokeDasharray="2 2"
                    />
                  )}
                  <rect
                    x={left}
                    y={3}
                    width={barW}
                    height={10}
                    fill={fill}
                    stroke={stroke}
                    strokeWidth={stroke !== "none" ? 1 : 0}
                  />
                </svg>
              </div>
            );
          })}
        </div>
      ) : (
        /* Desktop single unified stepped bridge SVG with connectors */
        <div className="w-full overflow-hidden">
          {steps.map((s, idx) => {
            const left = Math.min(xOf(s.start), xOf(s.end));
            const right = Math.max(xOf(s.start), xOf(s.end));
            const barW = Math.max(2, right - left);
            const nextStep = steps[idx + 1] ?? null;
            const crossesNeg = Math.min(s.start, s.end) < 0;
            const fill = s.isAnchor
              ? s.neg
                ? `url(#${patternId})`
                : "#141413"
              : s.neg
                ? crossesNeg
                  ? `url(#${patternId})`
                  : "#B42318"
                : "#1F6E43";
            const stroke = s.neg && (s.isAnchor || crossesNeg) ? "#B42318" : "none";
            return (
              <div
                key={s.key}
                className={`grid items-center gap-2 ${
                  s.isAnchor ? "bg-[#F8F7F3] border-y border-[#E2E0D8]" : ""
                }`}
                style={{
                  gridTemplateColumns: `${labelW}px ${trackW}px ${valueW}px`,
                  height: `${rowH + gapY}px`,
                }}
              >
                <span
                  className={`text-[12px] leading-tight pl-1 ${
                    s.isAnchor ? "font-semibold text-[#141413]" : "text-[#52504A]"
                  }`}
                >
                  {s.label}
                </span>

                <svg width={trackW} height={rowH + gapY} viewBox={`0 0 ${trackW} ${rowH + gapY}`} className="block">
                  {/* Subtle hatched background for < 0 zone */}
                  {dMin < 0 && (
                    <rect
                      x={0}
                      y={0}
                      width={Math.max(0, zeroX)}
                      height={rowH + gapY}
                      fill="#F9EAE8"
                      opacity="0.4"
                    />
                  )}
                  <line x1={zeroX} y1={0} x2={zeroX} y2={rowH + gapY} stroke="#C9C6BC" strokeWidth="1" />
                  {/* Vertical dashed connector down to next step */}
                  {nextStep && !nextStep.isAnchor && (
                    <line
                      x1={xOf(s.end)}
                      y1={rowH / 2}
                      x2={xOf(s.end)}
                      y2={rowH + gapY}
                      stroke="#78756D"
                      strokeWidth="1"
                      strokeDasharray="2 2"
                    />
                  )}
                  {/* Connector coming from previous step */}
                  {idx > 0 && !s.isAnchor && (
                    <line
                      x1={xOf(s.start)}
                      y1={0}
                      x2={xOf(s.start)}
                      y2={rowH / 2}
                      stroke="#78756D"
                      strokeWidth="1"
                      strokeDasharray="2 2"
                    />
                  )}
                  <rect
                    x={left}
                    y={6}
                    width={barW}
                    height={rowH - 8}
                    fill={fill}
                    stroke={stroke}
                    strokeWidth={stroke !== "none" ? 1 : 0}
                  />
                </svg>

                <span
                  className={`pr-1 text-right text-[12px] font-semibold tabular-nums whitespace-nowrap ${
                    s.isAnchor
                      ? s.neg
                        ? "text-[#B42318]"
                        : "text-[#141413]"
                      : s.neg
                        ? "text-[#B42318]"
                        : "text-[#1F6E43]"
                  }`}
                >
                  {formatRub(s.deltaRaw, { showSign: !s.isAnchor })}
                </span>
              </div>
            );
          })}
          {/* X-axis zero / min / max ticks */}
          <div
            className="grid items-center gap-2 pt-1 text-[10px] text-[#78756D] tabular-nums"
            style={{ gridTemplateColumns: `${labelW}px ${trackW}px ${valueW}px` }}
          >
            <span />
            <div className="flex items-center justify-between">
              <span>{formatRubAxis(dMin)}</span>
              {dMin < 0 && dMax > 0 && <span>0</span>}
              <span>{formatRubAxis(dMax)}</span>
            </div>
            <span />
          </div>
        </div>
      )}
    </div>
  );
}

/**
 * 3-Factor Shapley Revenue Decomposition (Orders × AOV × Buyout Rate).
 * Thin bilateral rules centered at 0: left #B42318, right #1F6E43.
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
      <div className="flex flex-wrap items-center justify-between gap-1 text-[11px] text-[#78756D]">
        <span className="font-mono">R = Orders × AOV × Buyout (6 перестановок)</span>
        <span className="font-semibold tabular-nums text-[#141413]">
          Δ R: {formatRub(shapley.delta_model_rub, { showSign: true })}
        </span>
      </div>

      <div className="divide-y divide-[#E2E0D8] border-y border-[#E2E0D8]">
        {factors.map((f) => {
          const val = toSvgNumber(f.delta);
          const neg = isNegativeDecimal(f.delta);
          const isDom = shapley.dominant_driver === f.key;
          const halfPct = Math.min(50, Math.max(1.5, (Math.abs(val) / maxAbs) * 50));
          return (
            <div key={f.key} className="py-2 space-y-1">
              <div className="flex items-baseline justify-between gap-2 text-[12px]">
                <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                  <span className={isDom ? "font-semibold text-[#141413]" : "text-[#52504A]"}>
                    {f.label}
                  </span>
                  {isDom && (
                    <span className="ml-badge ml-badge-accent !py-0 font-mono">
                      dominant
                    </span>
                  )}
                  <span className="text-[11px] text-[#78756D] tabular-nums">{f.meta}</span>
                </div>
                <span
                  className={`font-semibold tabular-nums whitespace-nowrap ${
                    neg ? "text-[#B42318]" : val > 0 ? "text-[#1F6E43]" : "text-[#78756D]"
                  }`}
                >
                  {formatRub(f.delta, { showSign: true })}
                </span>
              </div>
              <div className="relative h-2.5 w-full bg-[#ECEAE3]">
                <div className="absolute left-1/2 top-0 bottom-0 w-px bg-[#C9C6BC]" />
                {neg ? (
                  <div
                    className="absolute top-[2px] bottom-[2px] bg-[#B42318]"
                    style={{ right: "50%", width: `${halfPct.toFixed(1)}%` }}
                  />
                ) : (
                  <div
                    className="absolute top-[2px] bottom-[2px] bg-[#1F6E43]"
                    style={{ left: "50%", width: `${halfPct.toFixed(1)}%` }}
                  />
                )}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
