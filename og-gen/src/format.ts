/**
 * Deterministic formatting. No `Intl`, no locale lookup, no wall-clock values.
 */

const MONTHS_SHORT = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
] as const;

const MINUS = "\u2212";
const EN_DASH = "\u2013";
const TIMES = "\u00d7";

export function compareStrings(a: string, b: string): number {
  if (a < b) return -1;
  if (a > b) return 1;
  return 0;
}

/** Indian digit grouping: 12,763 and 1,01,883. */
export function groupIndian(integerDigits: string): string {
  const digits = integerDigits.replace(/^0+(?=\d)/, "");
  if (digits.length <= 3) return digits;
  const lastThree = digits.slice(-3);
  let head = digits.slice(0, -3);
  const groups: string[] = [];
  while (head.length > 2) {
    groups.unshift(head.slice(-2));
    head = head.slice(0, -2);
  }
  if (head.length > 0) groups.unshift(head);
  return [...groups, lastThree].join(",");
}

function fixed(value: number, decimals: number): string {
  return Math.abs(value).toFixed(decimals);
}

function withGrouping(value: number, decimals: number): string {
  const [whole = "0", fraction] = fixed(value, decimals).split(".");
  const grouped = groupIndian(whole);
  return fraction === undefined ? grouped : `${grouped}.${fraction}`;
}

function signedPrefix(value: number, signed: boolean): string {
  if (value < 0) return MINUS;
  if (signed && value > 0) return "+";
  return "";
}

export interface AmountParts {
  readonly number: string;
  readonly unit: string;
}

/** Hero-sized INR crore amount, compacted only above one lakh crore. */
export function inrCroreHero(value: number): AmountParts {
  if (Math.abs(value) >= 100_000) {
    return {
      number: `${signedPrefix(value, false)}\u20b9${(Math.abs(value) / 100_000).toFixed(2)}`,
      unit: "L cr",
    };
  }
  return {
    number: `${signedPrefix(value, false)}\u20b9${withGrouping(value, Math.abs(value) < 10 ? 1 : 0)}`,
    unit: "cr",
  };
}

/** Compact INR crore amount, used in stats and prose. */
export function formatInrCr(value: number, signed = false): string {
  const parts = inrCroreHero(value);
  const plus = signed && value > 0 ? "+" : "";
  return `${plus}${parts.number} ${parts.unit}`;
}

/** Hero-sized USD million amount. */
export function usdMillionHero(value: number): AmountParts {
  const abs = Math.abs(value);
  const decimals = abs >= 100 ? 0 : abs >= 10 ? 1 : 2;
  return {
    number: `${signedPrefix(value, false)}$${withGrouping(value, decimals)}`,
    unit: "mn",
  };
}

/** Compact USD million amount, switching to billions above 1,000. */
export function formatUsdMn(value: number, signed = false): string {
  const prefix = signed && value > 0 ? "+" : signedPrefix(value, false);
  const abs = Math.abs(value);
  if (abs >= 1000) {
    return `${prefix}$${(abs / 1000).toFixed(2)} bn`;
  }
  const decimals = abs >= 100 ? 0 : abs >= 10 ? 1 : 2;
  return `${prefix}$${withGrouping(value, decimals)} mn`;
}

export function formatUsdCompact(value: number, signed = false): string {
  return formatUsdMn(value, signed);
}

export function formatInrCompact(value: number, signed = false): string {
  return formatInrCr(value, signed);
}

export function formatPercent(value: number, decimals = 1, signed = true): string {
  return `${signedPrefix(value, signed)}${Math.abs(value).toFixed(decimals)}%`;
}

export function monthRange(startMonth: string, endMonth: string): string {
  return formatPeriod(startMonth, endMonth);
}

export function formatRatio(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return "n/a";
  return `${value.toFixed(2)}${TIMES}`;
}

export function formatCount(value: number): string {
  return withGrouping(value, 0);
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function formatGzip(bytes: number): string {
  return formatBytes(bytes);
}

export function truncateWords(value: string, maxLength: number): string {
  return truncateText(value, maxLength);
}

export function parseMonth(month: string): { year: number; monthIndex: number } | null {
  const match = /^(\d{4})-(\d{2})/.exec(month);
  if (match === null) return null;
  const year = Number(match[1]);
  const monthIndex = Number(match[2]) - 1;
  if (!Number.isInteger(year) || monthIndex < 0 || monthIndex > 11) return null;
  return { year, monthIndex };
}

export function formatMonth(month: string): string {
  const parsed = parseMonth(month);
  if (parsed === null) return month;
  return `${MONTHS_SHORT[parsed.monthIndex]} ${parsed.year}`;
}

export function formatMonthShort(month: string): string {
  const parsed = parseMonth(month);
  if (parsed === null) return month;
  return MONTHS_SHORT[parsed.monthIndex] ?? month;
}

export function formatPeriod(startMonth: string, endMonth: string): string {
  const start = parseMonth(startMonth);
  const end = parseMonth(endMonth);
  if (start === null || end === null) return `${startMonth} ${EN_DASH} ${endMonth}`;
  if (start.year === end.year) {
    return `${MONTHS_SHORT[start.monthIndex]} ${EN_DASH} ${MONTHS_SHORT[end.monthIndex]} ${end.year}`;
  }
  return `${MONTHS_SHORT[start.monthIndex]} ${start.year} ${EN_DASH} ${MONTHS_SHORT[end.monthIndex]} ${end.year}`;
}

/** Percentage change of the latest value against the previous value. */
export function percentChange(latest: number, previous: number): number | null {
  if (!Number.isFinite(latest) || !Number.isFinite(previous) || previous === 0) return null;
  return ((latest - previous) / Math.abs(previous)) * 100;
}

/** Trim to a word boundary without adding mid-word ellipses. */
export function truncateText(value: string, maxLength: number): string {
  if (value.length <= maxLength) return value;
  const cut = value.slice(0, Math.max(0, maxLength - 1));
  const boundary = cut.lastIndexOf(" ");
  const base = boundary > maxLength * 0.55 ? cut.slice(0, boundary) : cut;
  return `${base.trimEnd()}\u2026`;
}

export function safeFileStem(value: string): string {
  const stem = value.replace(/[^A-Za-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "");
  return stem.length > 0 ? stem : "card";
}
