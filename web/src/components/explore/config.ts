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

/** Published R2 release base for production builds. */
export const PROD_PARQUET_BASE_URL = "https://pub-0330868ba7d241258cc9e2e95fd51fab.r2.dev/v1";

/** How many rows the workbench keeps in memory for rendering and export. */
export const MAX_CAPTURE_ROWS = 10_000;

/** How many rows are painted into the result table. */
export const MAX_RENDER_ROWS = 200;
