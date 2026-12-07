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

const MONTHS_LONG = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
] as const;

const integerFormat = new Intl.NumberFormat("en-IN", {
  maximumFractionDigits: 0,
});

const decimalFormat = new Intl.NumberFormat("en-IN", {
  minimumFractionDigits: 1,
  maximumFractionDigits: 1,
});

const compactFormat = new Intl.NumberFormat("en-US", {
  notation: "compact",
  maximumFractionDigits: 1,
});

function parseIso(value: string): Date {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    throw new Error(`Invalid ISO date: ${value}`);
  }
  return date;
}

export function formatMonth(
  value: string | null | undefined,
  style: "short" | "long" = "short",
): string {
  if (!value) return "—";
  const date = parseIso(value);
  const month =
    style === "short" ? MONTHS_SHORT[date.getUTCMonth()] : MONTHS_LONG[date.getUTCMonth()];
  return `${month} ${date.getUTCFullYear()}`;
}

export function formatMonthCode(value: string | null | undefined): string {
  if (!value) return "—";
  const date = parseIso(value);
  return `${MONTHS_SHORT[date.getUTCMonth()]} ${String(date.getUTCFullYear()).slice(2)}`;
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  const date = parseIso(value);
  return `${String(date.getUTCDate()).padStart(2, "0")} ${
    MONTHS_SHORT[date.getUTCMonth()]
  } ${date.getUTCFullYear()}`;
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return "—";
  const date = parseIso(value);
  return `${formatDate(value)} · ${String(date.getUTCHours()).padStart(2, "0")}:${String(
    date.getUTCMinutes(),
  ).padStart(2, "0")} UTC`;
}

export function formatNumber(value: number | null | undefined, maximumFractionDigits = 0): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  if (maximumFractionDigits === 1) return decimalFormat.format(value);
  return new Intl.NumberFormat("en-IN", {
    maximumFractionDigits,
    minimumFractionDigits: maximumFractionDigits,
  }).format(value);
}

export function formatInteger(value: number): string {
  return integerFormat.format(value);
}

export function formatCompact(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return compactFormat.format(value);
}

export function formatSigned(value: number, formatter: (n: number) => string): string {
  if (value > 0) return `+${formatter(value)}`;
  return formatter(value);
}

export function formatInrCr(value: number | null | undefined, signed = false, digits = 0): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  const body = `₹${formatNumber(Math.abs(value), digits)} cr`;
  if (value < 0) return `-${body}`;
  if (signed && value > 0) return `+${body}`;
  return body;
}

export function formatUsdMn(value: number | null | undefined, signed = false, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  const body = `$${formatNumber(Math.abs(value), digits)} mn`;
  if (value < 0) return `-${body}`;
  if (signed && value > 0) return `+${body}`;
  return body;
}

export function formatUsd(value: number | null | undefined, digits = 4): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return `$${formatNumber(value, digits)}`;
}

export function formatUsdPerUnit(
  value: number | null | undefined,
  unitCode: string | null | undefined,
): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return `$${formatNumber(value, 4)}/${unitLabel(unitCode)}`;
}

export function formatPct(value: number | null | undefined, signed = false, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  if (value < 0) return `-${formatNumber(Math.abs(value), digits)}%`;
  if (signed && value > 0) return `+${formatNumber(value, digits)}%`;
  return `${formatNumber(value, digits)}%`;
}

export function formatRatio(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return `${formatNumber(value, digits)}×`;
}

export function formatShare(value: number | null | undefined): string {
  return formatPct(value, false, 1);
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${formatInteger(bytes)} B`;
  if (bytes < 1024 * 1024) return `${formatNumber(bytes / 1024, 1)} KB`;
  return `${formatNumber(bytes / (1024 * 1024), 1)} MB`;
}

export function formatMonthCount(months: number): string {
  return `${formatInteger(months)} ${months === 1 ? "month" : "months"}`;
}

export function signClass(value: number | null | undefined): string {
  if (value == null || value === 0) return "text-muted";
  return value > 0 ? "text-inflow" : "text-outflow";
}

export function signOf(value: number | null | undefined): "flat" | "inflow" | "outflow" {
  if (value == null || value === 0) return "flat";
  return value > 0 ? "inflow" : "outflow";
}

export const UNIT_LABELS: Record<string, string> = {
  KGM: "kg",
  NOS: "nos",
  LTR: "L",
  MTR: "m",
  SQM: "m²",
  GRM: "g",
  TNE: "t",
  DOZ: "dozen",
  SET: "set",
  UNT: "unit",
  MLT: "mL",
};

export function unitLabel(code: string | null | undefined): string {
  if (!code) return "unit";
  return UNIT_LABELS[code] ?? code;
}

export function unitPriceLabel(code: string | null | undefined): string {
  return `USD / ${unitLabel(code)}`;
}

export function formatQuantity(
  value: number | null | undefined,
  unitCode: string | null | undefined,
): string {
  if (value == null) return "—";
  return `${formatCompact(value)} ${unitLabel(unitCode)}`;
}

export const TAXONOMY_LABELS: Record<string, string> = {
  itc_hs_2017: "ITC-HS 2017",
  itc_hs_2022: "ITC-HS 2022",
  itc_hs_2026: "ITC-HS 2026",
};

export function taxonomyLabel(value: string): string {
  return TAXONOMY_LABELS[value] ?? value;
}

export const LISTING_STATUS_LABELS: Record<string, string> = {
  listed: "Listed",
  delisted: "Delisted",
  unlisted: "Unlisted",
};

export const EXPOSURE_ROLE_LABELS: Record<string, string> = {
  manufacturer: "Manufacturer",
  exporter: "Exporter",
  importer: "Importer",
  import_competing: "Import-competing",
  user_industry: "User industry",
  proxy: "Proxy exposure",
};

export const CONCORDANCE_LABELS: Record<string, string> = {
  unchanged: "Unchanged",
  split: "Split",
  merged: "Merged",
  renumbered: "Renumbered",
  unit_change: "Unit change",
  retired: "Retired",
  introduced: "Introduced",
};

export const DATA_STATUS_LABELS: Record<string, string> = {
  final: "Final",
  provisional: "Provisional",
  revised: "Revised",
};

export function embedSnippet(url: string, title: string, height = 520): string {
  const safeTitle = title.replaceAll('"', "&quot;");
  return `<iframe src="${url}" width="100%" height="${height}" style="border:0;max-width:100%" title="${safeTitle}" loading="lazy"></iframe>`;
}

export function absoluteUrl(site: URL | undefined, path: string): string {
  if (!site) return path;
  return new URL(path, site).toString();
}

export function slugFromHref(href: string): string {
  return href.replace(/\/+$/, "").split("/").pop() ?? href;
}
