# pipeline/

Deterministic build from Bronze or fixture inputs to Gold Parquet and static JSON slices.

## Ownership

`wt/pipeline-duckdb` owns `pipeline/`. Do not edit adapters, registry, contracts, web, OG, or MCP from this worktree.

## Build Rules

- DuckDB runs in-process. No Postgres, MySQL, Redis, hosted DuckDB, or long-running database service at build time or runtime.
- DuckDB-WASM is a web-only concern. The pipeline must not import it, bundle it, or emit WASM assets.
- Inputs are cached upstream snapshots or `contracts/fixtures/`. A build must work offline from fixtures.
- Output goes to `dist-data/` (gitignored) with a `manifest.json` of relative paths, sizes, and `sha256` hashes.
- The snapshot date is an explicit argument. Never read the wall clock for a fact value.
- Every build is repeatable: same inputs, same snapshot, same bytes, same hashes.
- SQL is read-only against staged inputs. No `ATTACH` to remote databases and no `httpfs` calls during the pipeline build.

## Parquet

- Compression is ZSTD.
- Sort by `(period_date, primary_id)` before writing.
- Column order is stable across runs.
- Fact rows contain no random UUIDs, ingestion timestamps, or machine paths.
- Partition only when the partition key is derived from data, never from build time.
- Write through a temporary path and rename on success so partial files never reach `dist-data/`.

## Slices

- Each compiled consumer JSON slice stays under 25 KB gzipped.
- `search-index.json` stays under 150 KB gzipped.
- Measure with `gzip -c file.json | wc -c`, not with the uncompressed size.
- Slice names and shapes follow the frozen contracts. Do not add ad hoc fields for one page.
- Carry `license`, `source_url`, and `snapshot` metadata into every published slice.
- Keep `published_grand_totals` separate from partner-level facts.

## Data Guards

- TradeStat key is `(hs_taxonomy, hsn_code, partner_iso2, period_month, flow_direction)`.
- `hsn_code` is always an 8-character zero-padded string.
- Use `itc_hs_2026` from `2026-04-01`.
- Strip India total rows into `published_grand_totals`.
- Block YoY comparisons across mismatched `unit_code`.
- Tag TradeStat `GODL-India`; tag NSDL and AMFI `Upstream-Attributed-NonCommercial-Research`.

## Verification

```bash
just build
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run ty check
```

Build twice into different directories and compare the manifest hashes. Regenerate contracts fixtures and confirm the pipeline output hash is unchanged when inputs did not change.

## Handoff

Report the input snapshot, row counts, output paths, manifest hash, slice sizes, and all verification commands. Flag any taxonomy, unit, or reconciliation anomaly instead of normalizing it away silently.
