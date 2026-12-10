/**
 * Static shape of the published Gold layer. Keep these names aligned with
 * `contracts/python/arthagraph_contracts/models.py`; the browser never creates
 * local tables with drifting column names.
 */
export const PARQUET_FILES = [
  "fact_trade_hsn.parquet",
  "fact_institutional_flows.parquet",
  "meta_provenance.parquet",
] as const;

export type ParquetFile = (typeof PARQUET_FILES)[number];

/** Public R2 bucket origin for WASM and bulk data. */
const configuredR2Base = import.meta.env.PUBLIC_R2_BASE_URL?.trim();
if (!configuredR2Base) {
  throw new Error(
    "PUBLIC_R2_BASE_URL must be injected from config/platform.json by the Astro build",
  );
}
export const PROD_R2_BASE_URL = configuredR2Base.replace(/\/+$/, "");

/** Published R2 partition base for production builds. */
const configuredBase = import.meta.env.PUBLIC_PARQUET_BASE_URL?.trim();
export const PROD_PARQUET_BASE_URL = (
  configuredBase && configuredBase.length > 0 ? configuredBase : `${PROD_R2_BASE_URL}/v1`
).replace(/\/+$/, "");

/** DuckDB-WASM MVP binary is too large for a Worker asset; R2 serves it. */
const configuredWasmBase = import.meta.env.PUBLIC_DUCKDB_WASM_BASE_URL?.trim();
export const PROD_WASM_BASE_URL = (
  configuredWasmBase && configuredWasmBase.length > 0
    ? configuredWasmBase
    : `${PROD_R2_BASE_URL}/wasm`
).replace(/\/+$/, "");

/**
 * Dev server route for the pinned MVP binary. `vite-duckdb-wasm-dev.mjs` serves
 * it from `node_modules`; it is never imported with `?url`, so Vite cannot emit
 * a multi-megabyte `.wasm` copy into `dist/_astro/`.
 */
export const DEV_WASM_URL = "/wasm/duckdb-mvp.wasm";

/** Runtime-only WASM URL. Production always reads the pinned object from R2. */
export const DUCKDB_MVP_WASM_URL =
  import.meta.env.DEV && !(configuredWasmBase && configuredWasmBase.length > 0)
    ? DEV_WASM_URL
    : `${PROD_WASM_BASE_URL}/duckdb-mvp.wasm`;

/**
 * Same-origin worker path. The worker is copied to `dist/explore/` at build
 * time so `/explore/*` governs its response CSP. A dedicated worker enforces
 * the CSP of its own script response, not the parent document's policy.
 */
export const DUCKDB_MVP_WORKER_URL = `${import.meta.env.BASE_URL}explore/duckdb-browser-mvp.worker.js`;

/** How many rows the workbench keeps in memory for rendering and export. */
export const MAX_CAPTURE_ROWS = 10_000;

/** How many rows are painted into the result table. */
export const MAX_RENDER_ROWS = 200;
