# adapters/nsdl_fpi/

Scope: `wt/adapter-nsdl`. Edit only this folder. Do not change `contracts/`, `registry/`, root lockfiles, or another adapter.

## Protocol

`NsdlFpiAdapter` implements `arthagraph_contracts.AdapterProtocol`:

- `source_id = "nsdl_fpi_sectoral"`
- `cadence = Cadence.FORTNIGHTLY`
- `license_id = LicenseId.UPSTREAM_ATTRIBUTED_NONCOMMERCIAL_RESEARCH`

`fetch(period, out_dir)` discovers and downloads one report. `fetch_range(start, end, out_dir)` downloads every published report in the inclusive window with the same rate limiter; a rerun revalidates each completed report with `ETag` / `If-Modified-Since`, so a mid-run failure resumes from the missing report. `parse(raw_path, provenance_id)` returns typed `FactInstitutionalFlow` rows plus published totals.

## Fetch

- Discovery reads `https://www.fpi.nsdl.co.in/web/Reports/FPI_Fortnightly_Selection.aspx`.
- Report URLs follow `https://www.fpi.nsdl.co.in/web/StaticReports/Fortnightly_Sector_wise_FII_Investment_Data/FIIInvestSector_<MON><DD><YYYY>.html`. Some older files omit the underscore after `FIIInvestSector`; discovery accepts both.
- Each single-period invocation makes one selection-page request and one report request. A `--start`/`--end` backfill makes one selection-page request and one report request per published period in the window. The report request sends `ETag` and `If-Modified-Since` from the existing sidecar and reuses the cached body on HTTP 304.
- Requests are spaced at least three seconds apart. Only transient network errors, HTTP 408/425/429, and 5xx responses retry, at most twice, with exponential backoff.
- Downloads land in the requested output directory. The adjacent `<report>.html.meta.json` sidecar records `raw_payload_sha256`, source URL, period end, retrieval time, HTTP validators, upstream date, size, content type, adapter and parser versions, license, and authority.
- `--probe` makes a single request and prints `{reachable, status_code, latest_period, geo_blocked_suspected}` as JSON. It does not download a report and does not retry.
- Unit tests use `httpx.MockTransport`. Never call the live portal from tests or CI.

```bash
uv run python -m adapters.nsdl_fpi.fetch --period 2026-11-30 --out-dir raw_cache/nsdl_fpi
uv run python -m adapters.nsdl_fpi.fetch --start 2025-10-01 --end 2026-11-30 --out-dir raw_cache/nsdl_fpi
uv run python -m adapters.nsdl_fpi.fetch --probe
```

## Parse

The report is one wide table with four 24-column measurement blocks. Each block has twelve INR crore columns followed by twelve USD million columns. The adapter reads the latest net-investment block and the latest AUC block:

- `equity` maps to the published Equity column.
- `debt` maps to Debt General Limit + Debt VRR + Debt-FAR.
- `hybrid` maps to the published Hybrid column.
- Mutual-fund and AIF sub-columns are not assigned to an instrument class. Their values stay inside the reported Grand Total line and produce a warning; they are not dropped silently.

The published Grand Total row is never emitted as a fact. Its modelled class values are published under `published_grand_totals`. The frozen `ParseResult` key grammar only allows `export` or `import` namespaces, so FPI capital totals use `import:fpi_<class>_<measure>_<YYYY_MM_DD>:value_inr_cr`, plus `import:fpi_reported_<measure>_<YYYY_MM_DD>:value_inr_cr` for the full published total.

Reconciliation treats a one-INR-crore difference as published rounding and allows at most 0.05% relative drift above that floor. A larger mismatch adds a warning; tests fail on it.

Sector labels resolve through `registry/sectors.yaml` (`nsdl_labels`). Parse raises `UnmappedSectorError` listing every missing label. It never drops an unmapped sector. When two published labels resolve to the same canonical sector (for example `Power` and `Utilities`), the parser sums their net/AUC values into one canonical fact set and emits an explicit `merged NSDL labels ...` warning. Set `ARTHAGRAPH_SECTOR_REGISTRY` to point at an alternate registry during local testing.

The license tag for downloaded metadata is `Upstream-Attributed-NonCommercial-Research`. Fact rows carry no retrieval timestamp; the sidecar owns it.

## Fixtures

- `fixtures/nsdl_fortnightly_2026-11-30.html`: trimmed real report structure and values.
- `fixtures/nsdl_fortnightly_2026-11-30_renamed-sector.html`: same report with `Information Technology` renamed to `IT Services & Software` to exercise drift failure.
- `fixtures/sectors_test.yaml`: test-only registry covering the published labels. It is not the production registry.

## Commands

```bash
uv run pytest adapters/nsdl_fpi
uv run ruff check adapters/nsdl_fpi
uv run ruff format --check adapters/nsdl_fpi
uv run ty check
```

## Dependency

The production `registry/sectors.yaml` belongs to `wt/registry-rosetta`. This worktree does not ship it. Parsing against the real portal therefore requires that file to exist, or an explicit `ARTHAGRAPH_SECTOR_REGISTRY` override.
