import type { ParquetFile } from "./config";

/** A scalar after Arrow/JS normalisation. Kept small so export is predictable. */
export type Cell = string | number | boolean | null;

export interface ColumnDef {
  name: string;
  type: string;
  numeric: boolean;
}

export interface QueryResult {
  columns: readonly ColumnDef[];
  rows: readonly (readonly Cell[])[];
  rowCount: number;
  capturedRowCount: number;
  elapsedMs: number;
}

export interface ResolvedSources {
  /** Parquet URLs registered with DuckDB-WASM for range reads. */
  urls: Record<ParquetFile, readonly string[]>;
  /** Absolute base used by the copyable DuckDB CLI command. */
  baseUrl: string;
  /** True when the browser is reading the repository fixtures in dev. */
  local: boolean;
}

export interface QueryExecution {
  columns: readonly ColumnDef[];
  rows: readonly (readonly Cell[])[];
  rowCount: number;
  capturedRowCount: number;
  elapsedMs: number;
}

export interface WorkbenchEngine {
  version: string;
  query(sql: string): Promise<QueryExecution>;
  terminate(): Promise<void>;
}
