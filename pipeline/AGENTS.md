# pipeline/

Deterministic build from Bronze or fixture inputs to Gold Parquet, SQLite, diffs, and static JSON slices.

## Ownership

`wt/pipeline-duckdb` owns `pipeline/`. Do not edit adapters, registry, contracts, web, OG, or MCP from this worktree.

## Inputs

`arthagraph build --bronze-dir <dir>` accepts a staged directory containing the frozen
`fact_trade_hsn.parquet`, `fact_institutional_flows.parquet`, and
`meta_provenance.parquet` tables. Missing tables fail loudly. `--from-fixtures`
selects `contracts/fixtures/`; it is the default for the root `just build` recipe.

Optional reconciliation sidecars:

- `published_grand_totals.parquet`, `.json`, `.ndjson`, or `.jsonl` with
  `source_id`, `period_end_date`, `key`, and `value`. The key grammar follows the
  adapters: `export:all:<metric>` and `import:fpi_<class>_<measure>_<date>` for
  TradeStat/NSDL, and `export:amfi_*:value_inr_cr` for AMFI.
- `nsdl_sector_labels.parquet` with a `sector_label` column for raw-label drift checks.

`--registry-dir` defaults to the real `registry/`. A blank `cin` is valid because
several statutory and PAN-only entities legitimately have no CIN.

## CLI

```bash
arthagraph build \
  --bronze-dir contracts/fixtures \
  --registry-dir registry \
  --out-dir dist-data \
  --snapshot 2026-11-30 \
  --from-fixtures \
  --verify-checksums
```

The snapshot date is explicit and never read from the wall clock. Identical inputs and
snapshot produce identical bytes and SHA-256 hashes.

## Outputs

```
dist-data/v1/fact_trade_hsn/year=YYYY/data.parquet
dist-data/v1/fact_institutional_flows/year=YYYY/data.parquet
dist-data/v1/meta_provenance.parquet
dist-data/v1/arthagraph-latest.sqlite
dist-data/v1/diffs/<YYYY-MM-DD>.ndjson
dist-data/v1/releases/drift_report.json
dist-data/v1/releases/manifest.json
dist-data/api/v1/sectors/<slug>.json
dist-data/api/v1/entities/<isin>.json
dist-data/api/v1/hsn/<hsn8>.json
dist-data/api/v1/divergence/<slug>.json
dist-data/api/v1/divergences/latest.json
dist-data/api/v1/releases/latest.json
```
The canonical manifest is ``v1/releases/manifest.json``; ``api/v1/releases/latest.json``
is an identical consumer alias for web and MCP. Manifest ``files[].path`` values
are relative to ``/api/v1`` for JSON slices and carry the ``v1/`` prefix for bulk
Parquet, SQLite, diffs, and the canonical manifest.

Every v1/api artifact except the canonical manifest and its consumer alias is
listed in the manifest with `sha256`, byte size,
gzip size, schema name, and record count. `--verify-checksums` re-hashes every listed
artifact after the build.

## Gates

Four gates fail the build before publication and always write a machine-readable
`drift_report.json`:

- `schema_contract`: strict columns and types, non-null primary keys, non-negative
  quantities/AUM, enum domains, HSN padding, and month-first/month-end dates.
- `reconciliation_sum`: TradeStat world aggregates (`WL` preferred, then `ALL`, then
  partner rows), NSDL class totals with the exact integer-rounding envelope, and AMFI
  `sec:amfi-*` buckets. Domestic Fund-of-Funds is informational; overseas Fund-of-Funds
  skips are added to the computed side only when published as an `overseas`/`skipped`
  total. SIP totals are optional and ignored for grand-total reconciliation.
- `taxonomy_continuity`: unmapped NSDL sectors and raw labels, unknown AMFI buckets,
  and TradeStat unit transitions without a matching `registry/hsn_concordance.csv` row.
- `unit_price_integrity`: implied-price arithmetic and suppression of YoY unit-price
  math across `unit_code` or taxonomy breaks. Compiled HSN slices are checked again
  after export.

Reconciliation tolerance is 0.05% with whole-crore rounding floors where the upstream
publishes rounded totals. NSDL integer-rounded class totals additionally allow the exact
rounding envelope `0.5 * (N + 1)` INR crore for `N` contributing sector rows; drift inside
that envelope is reported as a non-failing `NSDL_TOTAL_ROUNDING` warning.

## Parquet

- Compression is ZSTD; files are sorted by `(period_date, primary_id)`.
- Column order follows the frozen `TableSpec`.
- Fact rows contain no random UUIDs, ingestion timestamps, or machine paths.
- Partition only on data-derived years. Write through a temporary path and rename.
- World aggregates use `partner_iso2 IN ('WL', 'ALL')`, preferring `WL`, and never add
  partner rows on top of them.

## Slices

- Each compiled consumer JSON slice stays under 25 KB gzipped.
- `search-index.json` stays under 150 KB gzipped.
- Measure with `gzip -c file.json | wc -c`, not with the uncompressed size.
- HSN slices retain USD totals and partner value shares when a nonzero trade row has no
  positive reported quantity. Affected aggregate quantities and unit prices stay null;
  known quantities in other rows cannot stand in for the whole denominator.
- Slices are validated against `contracts/jsonschema/` before publication.
- `divergences/latest.json` carries the total-market card first, then sector cards.
  The domestic denominator is the market-wide `sec:amfi-equity` series (golden
  fixtures may attach equity rows to sector ids; those are summed once per month).
  It is never sector-attributed. Sector cards set `absorption_ratio` to null; only the
  `sec:total-market-equity` card computes an exact absorption ratio.

## Verification

```bash
just build
uv run pytest tests/test_pipeline.py
uv run pytest
just check
```

## Private energy and aviation preview

`arthagraph build` does not discover or ingest energy/aviation sidecars. Use a
separate local directory and the explicit preview command instead:

```bash
arthagraph preview-activity --input /tmp/ppac.json --input /tmp/dgca.json \
  --snapshot 2026-11-30 --out-dir /tmp/artha-private
```

Supply one or more JSON arrays of normalized observations (one per metric and
calendar month), not raw portal responses. Example using **invented** data:

```json
[{"month":"2026-03","metric_id":"ppac.atf","unit":"thousand_metric_tonnes","value":0,"source_url":"https://ppac.gov.in/consumption/products-wise"}]
```

Use the official report URL for each record. DGCA domestic passengers are
whole persons; load factor is a national monthly percentage, never the mean
of airline percentages. Missing observations are absent, not estimated or zero.
The output, `activity/energy-aviation.json`, is deliberately outside public
schemas, the release manifest, canonical diffs, and scheduled publication.
A source URL attributes provenance, **not** redistribution rights. Do not
commit actual observations, put the preview in a deployed directory, or
upload it. Publication requires a separate license decision and release contract.
