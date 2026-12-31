import assert from "node:assert/strict";
import { describe, it } from "node:test";
import type { OverviewTimeseriesPoint, WaterfallPayload } from "../src/api/types.ts";
import { buildWaterfallBridge, packIncidentSwimlanes } from "../src/components/charts/chartMath.ts";

function makeDay(
  op_date: string,
  markers: Array<{ id: string; severity?: string; is_abstention?: boolean }> = [],
): OverviewTimeseriesPoint {
  return {
    op_date,
    net_sales_rub: "100000.00",
    cogs_rub: "40000.00",
    channel_and_tax_costs_rub: "35000.00",
    net_profit_rub: "25000.00",
    orders_count: 50,
    is_promo: false,
    promo_code: null,
    anomaly_markers: markers.map((m) => ({
      anomaly_id: m.id,
      incident_key: `key:${m.id}`,
      title_ru: `Incident ${m.id}`,
      severity: m.severity ?? "critical",
      invariant_code: "INV-1",
      is_abstention: m.is_abstention ?? false,
    })),
  };
}

describe("chartMath.ts — swimlane packing & Waterfall bridge geometry", () => {
  it("packs 6 overlapping incidents into 6 separate non-overlapping lanes", () => {
    const ids = ["inc-1", "inc-2", "inc-3", "inc-4", "inc-5", "inc-6"];
    const points = [
      makeDay("2026-12-20", [{ id: "inc-1" }, { id: "inc-2" }]),
      makeDay(
        "2026-12-21",
        ids.map((id) => ({ id })),
      ),
      makeDay("2026-12-22", [{ id: "inc-1" }, { id: "inc-6", is_abstention: true }]),
    ];

    const { swimlanes, laneCount } = packIncidentSwimlanes(points);
    assert.equal(swimlanes.length, 6);
    assert.equal(laneCount, 6);
    assert.equal(new Set(swimlanes.map((s) => s.lane)).size, 6);

    const inc1 = swimlanes.find((s) => s.anomalyId === "inc-1");
    assert.ok(inc1);
    assert.equal(inc1.startIdx, 0);
    assert.equal(inc1.endIdx, 2);
    assert.equal(inc1.startDate, "2026-12-20");
    assert.equal(inc1.endDate, "2026-12-22");
  });

  it("reuses lane 0 for disjoint incident spans separated by at least 1 gap day", () => {
    const points = [
      makeDay("2026-12-01", [{ id: "early" }]),
      makeDay("2026-12-02", [{ id: "early" }]),
      makeDay("2026-12-03", []),
      makeDay("2026-12-04", [{ id: "late" }]),
      makeDay("2026-12-05", [{ id: "late" }]),
    ];
    const { swimlanes, laneCount } = packIncidentSwimlanes(points);
    assert.equal(laneCount, 1);
    assert.deepEqual(
      swimlanes.map((s) => [s.anomalyId, s.lane]),
      [
        ["early", 0],
        ["late", 0],
      ],
    );
  });

  it("builds a negative-margin P&L Waterfall bridge crossing zero accurately (Ozon #3 pattern)", () => {
    const wf: WaterfallPayload = {
      group_by: "channel_sku_warehouse",
      baseline_net_sales_rub: "900000.00",
      current_net_sales_rub: "720000.00",
      baseline_net_profit_rub: "250000.00",
      current_net_profit_rub: "-169646.92",
      delta_net_profit_rub: "-419646.92",
      baseline_margin_pct: "0.2778",
      current_margin_pct: "-0.2356",
      reconciliation_residual_rub: "0.00",
      slices_residual_rub: "0.00",
      slices: [],
      components: [
        {
          name: "net_sales",
          label_ru: "Выручка",
          baseline_rub: "900000.00",
          current_rub: "720000.00",
          delta_rub: "-180000.00",
        },
        {
          name: "logistics",
          label_ru: "Логистика",
          baseline_rub: "100000.00",
          current_rub: "339646.92",
          delta_rub: "-239646.92",
        },
        {
          name: "fines",
          label_ru: "Штрафы",
          baseline_rub: "0.00",
          current_rub: "0.00",
          delta_rub: "0.00",
        },
      ],
    };

    const bridge = buildWaterfallBridge(wf);
    // Zero-delta component ("fines") is filtered out; anchors + 2 active components = 4 steps
    assert.equal(bridge.steps.length, 4);
    assert.equal(bridge.steps[0]?.key, "__base");
    assert.equal(bridge.steps[0]?.end, 250_000);
    assert.equal(bridge.steps[1]?.start, 250_000);
    assert.equal(bridge.steps[1]?.end, 70_000);
    assert.equal(bridge.steps[2]?.start, 70_000);
    assert.ok(Math.abs((bridge.steps[2]?.end ?? 0) - -169_646.92) < 0.01);
    assert.ok(Math.abs(bridge.runningEnd - bridge.endVal) < 0.01);
    assert.equal(bridge.steps[3]?.neg, true);
    // Domain spans negative and positive sides cleanly
    assert.ok(bridge.dMin < -169_646.92);
    assert.ok(bridge.dMax > 250_000);
    assert.ok(bridge.dSpan > 419_646.92);
  });

  it("handles all-zero waterfall components safely without dividing by zero", () => {
    const wf: WaterfallPayload = {
      group_by: "channel_sku_warehouse",
      baseline_net_sales_rub: "0.00",
      current_net_sales_rub: "0.00",
      baseline_net_profit_rub: "0.00",
      current_net_profit_rub: "0.00",
      delta_net_profit_rub: "0.00",
      baseline_margin_pct: null,
      current_margin_pct: null,
      reconciliation_residual_rub: "0.00",
      slices_residual_rub: "0.00",
      slices: [],
      components: [
        {
          name: "net_sales",
          label_ru: "Выручка",
          baseline_rub: "0.00",
          current_rub: "0.00",
          delta_rub: "0.00",
        },
      ],
    };

    const bridge = buildWaterfallBridge(wf);
    assert.equal(bridge.steps.length, 3);
    assert.ok(bridge.dSpan >= 100);
  });
});
