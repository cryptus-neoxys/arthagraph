import assert from "node:assert/strict";
import test from "node:test";

import { parquetPathToUrl, selectParquetPaths } from "../src/components/explore/manifest-paths.ts";

const FILES = [
  "v1/fact_trade_hsn.parquet",
  "sectors/chemicals.json",
  "v1/fact_trade_hsn/year=2024/data.parquet",
  "v1/fact_trade_hsn/year=2025/data.parquet",
  "v1/fact_institutional_flows/year=2025/data.parquet",
  "v1/meta_provenance.parquet",
];

test("selects stable parquet objects when no snapshot exists", () => {
  assert.deepEqual(selectParquetPaths(FILES, "fact_trade_hsn.parquet", null), [
    "v1/fact_trade_hsn.parquet",
    "v1/fact_trade_hsn/year=2024/data.parquet",
    "v1/fact_trade_hsn/year=2025/data.parquet",
  ]);
  assert.deepEqual(selectParquetPaths(FILES, "meta_provenance.parquet", null), [
    "v1/meta_provenance.parquet",
  ]);
});

test("rewrites selected paths under the immutable snapshot prefix", () => {
  const release = "rel-2026-11-30-deadbeef";
  assert.deepEqual(selectParquetPaths(FILES, "fact_trade_hsn.parquet", release), [
    `v1/snapshots/${release}/fact_trade_hsn.parquet`,
    `v1/snapshots/${release}/fact_trade_hsn/year=2024/data.parquet`,
    `v1/snapshots/${release}/fact_trade_hsn/year=2025/data.parquet`,
  ]);
  assert.deepEqual(selectParquetPaths(FILES, "fact_institutional_flows.parquet", release), [
    `v1/snapshots/${release}/fact_institutional_flows/year=2025/data.parquet`,
  ]);
  assert.ok(
    !selectParquetPaths(FILES, "fact_trade_hsn.parquet", release).some((p) =>
      p.includes("/sectors/"),
    ),
  );
});

test("never selects JSON slices and never invents a parquet object", () => {
  assert.deepEqual(selectParquetPaths(FILES, "fact_imports.parquet", null), []);
  assert.deepEqual(selectParquetPaths([], "meta_provenance.parquet", null), []);
});

test("joins a /v1 base without double-prefixing", () => {
  assert.equal(
    parquetPathToUrl("https://r2.example.test/v1", "v1/fact_trade_hsn/year=2026/data.parquet"),
    "https://r2.example.test/v1/fact_trade_hsn/year=2026/data.parquet",
  );
  assert.equal(
    parquetPathToUrl("https://r2.example.test/v1", "v1/snapshots/rel-1/fact_trade_hsn.parquet"),
    "https://r2.example.test/v1/snapshots/rel-1/fact_trade_hsn.parquet",
  );
  assert.throws(() => parquetPathToUrl("https://r2.example.test/v1", "api/v1/file.json"));
});
