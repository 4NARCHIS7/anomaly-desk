import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  formatAgeSeconds,
  formatCountdown,
  formatDateRangeRu,
  formatDateRu,
  formatInt,
  formatKopeksRub,
  formatPct,
  formatRatioPct,
  formatRub,
  formatRubAxis,
  generateIdempotencyKey,
  isNegativeDecimal,
  isPositiveDecimal,
  parseKopeks,
  pluralRu,
  toSvgNumber,
} from "../src/lib/format.ts";

const NBSP = "\u00A0";
const MINUS = "\u2212";

describe("format.ts — BigInt monetary precision & RU formatting", () => {
  it("parses kopeks exactly via BigInt beyond Number.MAX_SAFE_INTEGER", () => {
    assert.equal(parseKopeks("184210.50"), 18_421_050n);
    assert.equal(parseKopeks("-419646.92"), -41_964_692n);
    assert.equal(parseKopeks("99999999999999.99"), 9_999_999_999_999_999n);
    assert.equal(parseKopeks("1 234,565"), 123_457n); // half-up rounding
    assert.equal(parseKopeks("-0.004"), 0n);
    assert.equal(parseKopeks(null), 0n);
    assert.equal(parseKopeks("not-a-number"), 0n);
  });

  it("formats BigInt kopek sums accurately without float drift", () => {
    const total = parseKopeks("-419646.92") + parseKopeks("-409814.10") + parseKopeks("-350290.00");
    assert.equal(total, -117_975_102n);
    assert.equal(
      formatKopeksRub(total, { decimals: 2 }),
      `${MINUS}1${NBSP}179${NBSP}751,02${NBSP}₽`,
    );
    assert.equal(
      formatKopeksRub(total, { decimals: 0 }),
      `${MINUS}1${NBSP}179${NBSP}751${NBSP}₽`,
    );
    assert.equal(formatKopeksRub(0n, { showSign: true }), `0${NBSP}₽`);
  });

  it("formats RUB strings with NBSP grouping, Unicode minus, and optional sign", () => {
    assert.equal(formatRub("37039940.60"), `37${NBSP}039${NBSP}941${NBSP}₽`);
    assert.equal(
      formatRub("-184210.00", { decimals: 2 }),
      `${MINUS}184${NBSP}210,00${NBSP}₽`,
    );
    assert.equal(formatRub("500.40", { showSign: true }), `+500${NBSP}₽`);
    assert.equal(formatRub("-0.00", { decimals: 2, showSign: true }), `0,00${NBSP}₽`);
    assert.equal(formatRub(undefined), "—");
  });

  it("formats compact Russian SVG axis ticks", () => {
    assert.equal(formatRubAxis(1_460_000), `1,5${NBSP}млн`);
    assert.equal(formatRubAxis(2_000_000), `2,0${NBSP}млн`);
    assert.equal(formatRubAxis(-184_210), `${MINUS}184${NBSP}тыс`);
    assert.equal(formatRubAxis(420), "420");
    assert.equal(toSvgNumber("-1234.56"), -1234.56);
  });

  it("formats raw percent and 0..1 ratio strings without float arithmetic", () => {
    assert.equal(formatPct("21.45", { decimals: 1 }), "21,5%");
    assert.equal(formatPct("-12.4", { showSign: true }), `${MINUS}12,4%`);
    assert.equal(formatRatioPct("0.1484", { decimals: 1 }), "14,8%");
    assert.equal(formatRatioPct("-0.2481", { decimals: 1, showSign: true }), `${MINUS}24,8%`);
    assert.equal(formatRatioPct("0.3733", { decimals: 0 }), "37%");
    assert.equal(formatRatioPct("1.0000", { decimals: 0, showSign: true }), "+100%");
    assert.equal(formatRatioPct("-0.0000", { decimals: 1, showSign: true }), "0,0%");
  });

  it("detects positive and negative decimals accurately (normalizing -0.00)", () => {
    assert.equal(isNegativeDecimal("-0.01"), true);
    assert.equal(isNegativeDecimal("-0.00"), false);
    assert.equal(isPositiveDecimal("0.01"), true);
    assert.equal(isPositiveDecimal("0.00"), false);
    assert.equal(isPositiveDecimal("-5"), false);
  });

  it("handles Russian plural forms across 1/2/5/11-19/21/22/25/112", () => {
    const p = (n: number) => pluralRu(n, "строка", "строки", "строк");
    assert.equal(p(0), "строк");
    assert.equal(p(1), "строка");
    assert.equal(p(2), "строки");
    assert.equal(p(4), "строки");
    assert.equal(p(5), "строк");
    assert.equal(p(11), "строк");
    assert.equal(p(14), "строк");
    assert.equal(p(21), "строка");
    assert.equal(p(22), "строки");
    assert.equal(p(25), "строк");
    assert.equal(p(112), "строк");
    assert.equal(p(-3), "строки");
  });

  it("formats dates, ranges, integers, countdowns, ages, and idempotency keys", () => {
    assert.equal(formatDateRu("2026-12-27"), `27${NBSP}дек`);
    assert.equal(formatDateRu("2026-11-11", true), `11${NBSP}ноя${NBSP}2026`);
    assert.equal(formatDateRangeRu("2026-11-28", "2026-12-27"), `28${NBSP}ноя – 27${NBSP}дек`);
    assert.equal(formatDateRangeRu("2026-12-27", "2026-12-27"), `27${NBSP}дек`);
    assert.equal(formatInt(-12345), `${MINUS}12${NBSP}345`);
    assert.equal(formatInt(Number.NaN), "—");
    assert.equal(formatCountdown(3599), "59:59");
    assert.equal(formatCountdown(-5), "00:00");
    assert.equal(formatAgeSeconds(null, Date.now()), "нет сигнала");
    const now = Date.parse("2026-12-30T10:00:45Z");
    assert.equal(formatAgeSeconds("2026-12-30T10:00:30Z", now), "15 сек назад");
    assert.equal(formatAgeSeconds("2026-12-30T09:55:45Z", now), "5 мин назад");
    assert.equal(formatAgeSeconds("2026-12-30T08:00:45Z", now), "2 ч назад");

    const k1 = generateIdempotencyKey("tg_prev");
    const k2 = generateIdempotencyKey("tg_prev");
    assert.match(k1, /^tg_prev:[a-f0-9]{16}$/);
    assert.notEqual(k1, k2);
  });
});
