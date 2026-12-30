/**
 * Deterministic Decimal-string formatting & comparison utilities.
 *
 * Strictly avoids floating-point arithmetic on monetary values:
 * - Backend OpenAPI returns all RUB / percentage fields as Decimal strings.
 * - Comparisons use integer kopek parsing (BigInt).
 */

const NBSP = "\u00A0";
const MINUS = "\u2212";

interface ParsedDecimal {
  negative: boolean;
  intPart: string;
  fracPart: string;
}

function parseDecimalString(raw: string | null | undefined): ParsedDecimal | null {
  if (raw == null) return null;
  const trimmed = raw.trim().replace(/\s+/g, "").replace(",", ".");
  if (!trimmed) return null;
  const match = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(trimmed);
  if (!match) return null;
  const sign = match[1] ?? "";
  const intRaw = match[2] ?? "0";
  const fracRaw = match[3] ?? "";
  const intClean = intRaw.replace(/^0+(?=\d)/, "");
  const isZero = intClean === "0" && /^0*$/.test(fracRaw);
  return {
    negative: !isZero && sign === "-",
    intPart: intClean,
    fracPart: fracRaw,
  };
}

function groupThousands(intPart: string): string {
  return intPart.replace(/\B(?=(\d{3})+(?!\d))/g, NBSP);
}

function roundDecimalToPlaces(parsed: ParsedDecimal, places: number): ParsedDecimal {
  const padded = parsed.fracPart.padEnd(places + 1, "0");
  const keepFrac = padded.slice(0, places);
  const nextDigit = Number(padded.charAt(places));
  let scale = 1n;
  for (let i = 0; i < places; i += 1) {
    scale *= 10n;
  }
  let scaled = BigInt(parsed.intPart) * scale + BigInt(keepFrac || "0");
  if (nextDigit >= 5) {
    scaled += 1n;
  }
  if (scaled === 0n) {
    return { negative: false, intPart: "0", fracPart: "0".repeat(places) };
  }
  const intOut = (scaled / scale).toString();
  const fracOut = places > 0 ? (scaled % scale).toString().padStart(places, "0") : "";
  return { negative: parsed.negative, intPart: intOut, fracPart: fracOut };
}

/** Parse a Decimal string into exact integer kopeks (1 RUB = 100 kopeks) via BigInt. */
export function parseKopeks(raw: string | null | undefined): bigint {
  const parsed = parseDecimalString(raw);
  if (!parsed) return 0n;
  const rounded = roundDecimalToPlaces(parsed, 2);
  const mag = BigInt(rounded.intPart) * 100n + BigInt(rounded.fracPart || "0");
  return rounded.negative ? -mag : mag;
}

/** Format an integer kopek total (BigInt) as RUB with zero floating-point math. */
export function formatKopeksRub(
  kopeks: bigint,
  options: { decimals?: 0 | 2; showSign?: boolean } = {},
): string {
  const neg = kopeks < 0n;
  const abs = neg ? -kopeks : kopeks;
  const intPart = (abs / 100n).toString();
  const fracPart = (abs % 100n).toString().padStart(2, "0");
  const raw = `${neg ? "-" : ""}${intPart}.${fracPart}`;
  return formatRub(raw, options);
}

/** Parse a Decimal string to a finite chart coordinate number (for SVG geometry ONLY, never math). */
export function toSvgNumber(raw: string | null | undefined): number {
  const kopeks = parseKopeks(raw);
  return Number(kopeks) / 100;
}

export function isNegativeDecimal(raw: string | null | undefined): boolean {
  const parsed = parseDecimalString(raw);
  return parsed ? parsed.negative : false;
}

export function isPositiveDecimal(raw: string | null | undefined): boolean {
  const parsed = parseDecimalString(raw);
  if (!parsed || parsed.negative) return false;
  return !(parsed.intPart === "0" && /^0*$/.test(parsed.fracPart));
}

/** Format RUB amount with thousands NBSP and optional kopeks (default: 0 decimals for KPI, 2 for exact). */
export function formatRub(
  raw: string | null | undefined,
  options: { decimals?: 0 | 2; showSign?: boolean } = {},
): string {
  const parsed = parseDecimalString(raw);
  if (!parsed) return "—";
  const decimals = options.decimals ?? 0;
  const rounded = roundDecimalToPlaces(parsed, decimals);
  const sign = rounded.negative
    ? MINUS
    : options.showSign && (rounded.intPart !== "0" || /[1-9]/.test(rounded.fracPart))
      ? "+"
      : "";
  const frac = decimals > 0 ? `,${rounded.fracPart}` : "";
  return `${sign}${groupThousands(rounded.intPart)}${frac}${NBSP}₽`;
}

/** Compact Russian RUB label for SVG axis ticks (e.g., "1,4 млн ₽" or "−184 тыс ₽"). */
export function formatRubAxis(valueNum: number): string {
  const neg = valueNum < 0;
  const abs = Math.abs(valueNum);
  const sign = neg ? MINUS : "";
  if (abs >= 1_000_000) {
    return `${sign}${(abs / 1_000_000).toFixed(1).replace(".", ",")}${NBSP}млн`;
  }
  if (abs >= 1_000) {
    return `${sign}${Math.round(abs / 1_000)}${NBSP}тыс`;
  }
  return `${sign}${Math.round(abs)}`;
}

/** Format percentage Decimal string (backend sends either already in % like "21.4" or ratio? Pass scale="pct"|"ratio"). */
export function formatPct(
  raw: string | null | undefined,
  options: { decimals?: 0 | 1 | 2; showSign?: boolean; suffix?: string } = {},
): string {
  const parsed = parseDecimalString(raw);
  if (!parsed) return "—";
  const decimals = options.decimals ?? 1;
  const suffix = options.suffix ?? "%";
  const rounded = roundDecimalToPlaces(parsed, decimals);
  const isNonZero = rounded.intPart !== "0" || /[1-9]/.test(rounded.fracPart);
  const sign = rounded.negative ? MINUS : options.showSign && isNonZero ? "+" : "";
  const frac = decimals > 0 ? `,${rounded.fracPart}` : "";
  return `${sign}${groupThousands(rounded.intPart)}${frac}${suffix}`;
}

/** Format a ratio Decimal string (e.g. "0.6800") as percentage ("68,0%") with zero float math. */
export function formatRatioPct(
  raw: string | null | undefined,
  options: { decimals?: 0 | 1 | 2; showSign?: boolean; suffix?: string } = {},
): string {
  const parsed = parseDecimalString(raw);
  if (!parsed) return "—";
  const fracPadded = parsed.fracPart.padEnd(2, "0");
  const shiftedInt = `${parsed.intPart}${fracPadded.slice(0, 2)}`.replace(/^0+(?=\d)/, "");
  const shiftedFrac = fracPadded.slice(2);
  const sign = parsed.negative ? "-" : "";
  return formatPct(`${sign}${shiftedInt}${shiftedFrac ? `.${shiftedFrac}` : ""}`, options);
}

export function formatInt(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return "—";
  const neg = value < 0;
  const digits = Math.abs(Math.trunc(value)).toString();
  return `${neg ? MINUS : ""}${groupThousands(digits)}`;
}

/** Russian plural form selector (e.g. 1 строка, 2 строки, 5 строк). */
export function pluralRu(count: number, one: string, few: string, many: string): string {
  const n = Math.abs(Math.trunc(count)) % 100;
  const d = n % 10;
  if (n >= 11 && n <= 19) return many;
  if (d === 1) return one;
  if (d >= 2 && d <= 4) return few;
  return many;
}

const MONTHS_RU = [
  "янв",
  "фев",
  "мар",
  "апр",
  "май",
  "июн",
  "июл",
  "авг",
  "сен",
  "окт",
  "ноя",
  "дек",
];

/** Format ISO YYYY-MM-DD as "27 дек" or "27 дек 2026". */
export function formatDateRu(isoDate: string | null | undefined, withYear = false): string {
  if (!isoDate) return "—";
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(isoDate);
  if (!match) return isoDate;
  const year = match[1] ?? "";
  const monthIdx = Number(match[2] ?? "1") - 1;
  const day = Number(match[3] ?? "1");
  const mon = MONTHS_RU[monthIdx] ?? "";
  return withYear ? `${day}${NBSP}${mon}${NBSP}${year}` : `${day}${NBSP}${mon}`;
}

export function formatDateRangeRu(start: string, end: string): string {
  if (start === end) return formatDateRu(start);
  return `${formatDateRu(start)} – ${formatDateRu(end)}`;
}

/** Format ISO timestamp as local compact "29 дек, 12:34:05". */
export function formatDateTimeRu(iso: string | null | undefined): string {
  if (!iso) return "—";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  const day = dt.getDate();
  const mon = MONTHS_RU[dt.getMonth()] ?? "";
  const hh = String(dt.getHours()).padStart(2, "0");
  const mm = String(dt.getMinutes()).padStart(2, "0");
  const ss = String(dt.getSeconds()).padStart(2, "0");
  return `${day}${NBSP}${mon}, ${hh}:${mm}:${ss}`;
}

export function formatCountdown(seconds: number): string {
  const safe = Math.max(0, Math.floor(seconds));
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function formatAgeSeconds(iso: string | null | undefined, nowMs: number): string {
  if (!iso) return "нет сигнала";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return "—";
  const diffSec = Math.max(0, Math.floor((nowMs - dt.getTime()) / 1000));
  if (diffSec < 60) return `${diffSec} сек назад`;
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `${mins} мин назад`;
  return `${Math.floor(mins / 60)} ч назад`;
}

export function generateIdempotencyKey(prefix: string): string {
  const rand =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID().replace(/-/g, "").slice(0, 16)
      : `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
  return `${prefix}:${rand}`;
}
