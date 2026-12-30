import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  ACCOUNTING_BADGE_META,
  CHANNEL_DOT_COLORS,
  CHANNEL_LABELS,
  CHANNEL_MONO_LABELS,
  INGEST_STATUS_META,
  INVARIANT_LABELS,
  PROMO_LABELS,
  PROPOSED_ACTION_LABELS,
  SAMPLE_CSV_PRESETS,
  SEVERITY_META,
  SIMULATION_PRESETS,
  STATUS_META,
  VERIFIER_PRESETS,
  formatWarehouseRu,
} from "../src/lib/labels.ts";

describe("labels.ts — Russian e-commerce domain registries", () => {
  it("maps all 6 RF warehouse slugs case-insensitively and preserves unknown codes", () => {
    assert.equal(formatWarehouseRu("koledino"), "Коледино");
    assert.equal(formatWarehouseRu("KOLEDINO"), "Коледино");
    assert.equal(formatWarehouseRu("kazan"), "Казань");
    assert.equal(formatWarehouseRu("elektrostal"), "Электросталь");
    assert.equal(formatWarehouseRu("ozon_khorugvino"), "Озон Хоругвино");
    assert.equal(formatWarehouseRu("ozon_ekb"), "Озон Екатеринбург");
    assert.equal(formatWarehouseRu("b2b_main_1c"), "1С Основной склад");
    assert.equal(formatWarehouseRu("custom_wh_42"), "custom_wh_42");
    assert.equal(formatWarehouseRu(null), "—");
    assert.equal(formatWarehouseRu(""), "—");
  });

  it("covers all canonical channels, HITL statuses, invariants, actions, and accounting contours", () => {
    for (const ch of ["wb", "ozon", "b2b_1c"]) {
      assert.ok(CHANNEL_LABELS[ch]);
      assert.ok(CHANNEL_MONO_LABELS[ch]);
      assert.ok(CHANNEL_DOT_COLORS[ch]);
    }
    for (const st of ["new", "notified", "approved", "dismissed", "resolved", "abstained"]) {
      assert.ok(STATUS_META[st]?.label);
    }
    for (const inv of ["INV-1", "INV-2", "INV-3", "INV-4", "INV-5", "INV-6"]) {
      assert.ok(INVARIANT_LABELS[inv]);
    }
    for (const act of [
      "quarantine_import",
      "pause_ads_or_cap_bid",
      "draft_mp_dimension_dispute",
      "draft_price_stoplist_and_task",
      "insufficient_evidence",
    ]) {
      assert.ok(PROPOSED_ACTION_LABELS[act]);
    }
    for (const contour of ["estimated", "settled", "mixed"]) {
      assert.ok(ACCOUNTING_BADGE_META[contour]?.label);
    }
    for (const promo of ["nov_11", "black_friday", "feb_23", "mar_08"]) {
      assert.ok(PROMO_LABELS[promo]);
    }
    for (const sev of ["critical", "high", "medium", "info"]) {
      assert.ok(SEVERITY_META[sev]?.dot);
    }
    for (const st of ["accepted", "confirmed", "soft_quarantine", "hard_blocked", "rejected"]) {
      assert.ok(INGEST_STATUS_META[st]?.label);
    }
  });

  it("keeps simulation, CSV, and Test Verifier presets well-formed with unique IDs", () => {
    assert.equal(SIMULATION_PRESETS.length, 4);
    assert.equal(new Set(SIMULATION_PRESETS.map((p) => p.id)).size, 4);

    assert.equal(SAMPLE_CSV_PRESETS.length, 4);
    assert.equal(new Set(SAMPLE_CSV_PRESETS.map((p) => p.id)).size, 4);

    assert.equal(VERIFIER_PRESETS.length, 5);
    assert.equal(new Set(VERIFIER_PRESETS.map((p) => p.id)).size, 5);
    assert.equal(VERIFIER_PRESETS.filter((p) => p.expectPass).length, 1);
    assert.equal(VERIFIER_PRESETS.filter((p) => !p.expectPass).length, 4);
  });
});
