import type { Cell, ColumnDef } from "./types";

const numberFormatter = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 6 });
const countFormatter = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });

export function formatCount(value: number): string {
  return countFormatter.format(value);
}

export function isNumericType(type: string): boolean {
  return /^(Int|Uint|Float|Double|Decimal|HalfFloat)/.test(type);
}

function timestampToIso(value: number, type: string): string | null {
  let milliseconds = value;
  if (type.includes("NANO")) milliseconds = value / 1_000_000;
  else if (type.includes("MICRO")) milliseconds = value / 1_000;
  else if (type.includes("MILLI")) milliseconds = value;
  else if (type.includes("SECOND")) milliseconds = value * 1_000;
  const date = new Date(milliseconds);
  return Number.isNaN(date.getTime()) ? null : date.toISOString();
}

function dateToIso(value: number, type: string): string | null {
  if (type.startsWith("Date32") || type.startsWith("Date64")) {
    const magnitude = Math.abs(value);
    // Arrow date vectors normally carry days or milliseconds, but DuckDB-WASM
    // has surfaced seconds/microseconds in the worker. Normalise by magnitude.
    let milliseconds = value;
    if (magnitude < 1_000_000) milliseconds = value * 86_400_000;
    else if (magnitude < 100_000_000_000) milliseconds = value * 1_000;
    else if (magnitude < 100_000_000_000_000) milliseconds = value;
    else if (magnitude < Number.MAX_SAFE_INTEGER) milliseconds = value / 1_000;
    else milliseconds = value / 1_000_000;
    return timestampToIso(milliseconds, "Timestamp<MILLISECOND>");
  }
  return timestampToIso(value, "Timestamp<MILLISECOND>");
}

/**
 * Arrow values become plain scalars before they cross into the renderer. This
 * keeps exports free of BigInt/Date/Uint8Array surprises for the data shown.
 */
export function normalizeCell(value: unknown, type: string): Cell {
  if (value === null || value === undefined) return null;

  if (value instanceof Date) {
    if (Number.isNaN(value.getTime())) return null;
    const iso = value.toISOString();
    return type.startsWith("Date32") ? iso.slice(0, 10) : iso;
  }
  if (typeof value === "bigint") {
    if (type.startsWith("Timestamp"))
      return timestampToIso(Number(value), type) ?? value.toString();
    return value <= BigInt(Number.MAX_SAFE_INTEGER) && value >= BigInt(Number.MIN_SAFE_INTEGER)
      ? Number(value)
      : value.toString();
  }
  if (typeof value === "number") {
    if (type.startsWith("Date32") || type.startsWith("Date64")) {
      const iso = dateToIso(value, type);
      if (iso) return type.startsWith("Date32") ? iso.slice(0, 10) : iso;
      return String(value);
    }
    if (type.startsWith("Timestamp")) return timestampToIso(value, type) ?? String(value);
    return value;
  }
  if (typeof value === "string" || typeof value === "boolean") return value;
  if (value instanceof Uint8Array) {
    const hex = Array.from(value, (byte) => byte.toString(16).padStart(2, "0")).join("");
    return `0x${hex}`;
  }

  try {
    return JSON.stringify(value, (_key, nested: unknown) =>
      typeof nested === "bigint" ? nested.toString() : nested,
    );
  } catch {
    return String(value);
  }
}

export function displayCell(value: Cell): string {
  if (value === null) return "NULL";
  if (typeof value === "number") {
    if (!Number.isFinite(value)) return String(value);
    return numberFormatter.format(value);
  }
  if (typeof value === "boolean") return value ? "true" : "false";
  return value;
}

export function formatDuration(milliseconds: number): string {
  if (!Number.isFinite(milliseconds) || milliseconds < 1) return "<1 ms";
  if (milliseconds < 1_000) return `${Math.round(milliseconds)} ms`;
  return `${(milliseconds / 1_000).toFixed(2)} s`;
}

const ARROW_TYPE_LABELS: Readonly<Record<string, string>> = {
  Bool: "BOOLEAN",
  Date32: "DATE",
  Date64: "DATE",
  Decimal128: "DECIMAL",
  Decimal256: "DECIMAL",
  Float64: "DOUBLE",
  Int64: "BIGINT",
  LargeUtf8: "VARCHAR",
  Timestamp: "TIMESTAMP",
  Utf8: "VARCHAR",
};

export function shortType(type: string): string {
  const base = type.split("<")[0];
  return ARROW_TYPE_LABELS[base] ?? base.replace("Large", "").toUpperCase();
}

function csvCell(value: Cell): string {
  if (value === null) return "";
  const text = String(value);
  return /[",\n\r]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}

export function toCsv(columns: readonly ColumnDef[], rows: readonly (readonly Cell[])[]): string {
  const header = columns.map((column) => csvCell(column.name)).join(",");
  const body = rows.map((row) => row.map(csvCell).join(","));
  return [header, ...body].join("\n");
}

export function toJson(columns: readonly ColumnDef[], rows: readonly (readonly Cell[])[]): string {
  const records = rows.map((row) =>
    Object.fromEntries(columns.map((column, index) => [column.name, row[index] ?? null])),
  );
  return JSON.stringify(records, null, 2);
}
