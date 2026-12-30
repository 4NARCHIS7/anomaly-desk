import type { OverviewTimeseriesPoint, WaterfallPayload } from "../../api/types.ts";
import { isNegativeDecimal, toSvgNumber } from "../../lib/format.ts";

export interface SwimlaneIncident {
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
 * Extracts unique incident spans across visible timeseries days and packs them
 * into non-overlapping horizontal lanes with deterministic ordering.
 */
export function packIncidentSwimlanes(
  points: readonly OverviewTimeseriesPoint[],
): { swimlanes: SwimlaneIncident[]; laneCount: number } {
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
    (a, b) =>
      a.startIdx - b.startIdx ||
      b.endIdx - b.startIdx - (a.endIdx - a.startIdx) ||
      a.anomalyId.localeCompare(b.anomalyId),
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

  return { swimlanes, laneCount: laneEndIdx.length };
}

export interface BridgeStep {
  key: string;
  label: string;
  deltaRaw: string;
  start: number;
  end: number;
  isAnchor: boolean;
  neg: boolean;
}

export interface WaterfallBridgeGeometry {
  baseVal: number;
  endVal: number;
  runningEnd: number;
  steps: BridgeStep[];
  dMin: number;
  dMax: number;
  dSpan: number;
}

/**
 * Builds cumulative stepped P&L Waterfall bridge geometry safe on zero and negative margins.
 */
export function buildWaterfallBridge(waterfall: WaterfallPayload): WaterfallBridgeGeometry {
  const baseVal = toSvgNumber(waterfall.baseline_net_profit_rub);
  const endVal = toSvgNumber(waterfall.current_net_profit_rub);
  const nonZero = waterfall.components.filter((c) => toSvgNumber(c.delta_rub) !== 0);
  const items = nonZero.length > 0 ? nonZero : waterfall.components;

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

  return { baseVal, endVal, runningEnd: running, steps, dMin, dMax, dSpan };
}
