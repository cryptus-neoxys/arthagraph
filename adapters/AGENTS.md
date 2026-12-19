# adapters/

Ingestion code for official Indian government portals. Each adapter subfolder is one worktree and one ownership boundary.

## Ownership

- `adapters/nsdl_fpi/` belongs to `wt/adapter-nsdl`.
- `adapters/amfi_monthly/` belongs to `wt/adapter-amfi`.
- `adapters/tradestat_meidb/` belongs to `wt/adapter-tradestat`.
- `adapters/ppac_fuel/` and `adapters/dgca_aviation/` are Phase 2 offline preview adapters.

Edit only your assigned subfolder. Shared package files such as `adapters/__init__.py` and `adapters/pyproject.toml` need coordination with the Step 0 owner. Never edit another adapter, `contracts/`, or root lockfiles.

## AdapterProtocol

Every scheduled production adapter implements `AdapterProtocol` from `arthagraph_contracts` and exposes a deterministic `fetch` then `parse` then `normalize` path:

- Fetch raw bytes into `raw_cache/` (gitignored) with source URL and retrieval metadata.
- Parse with the declared parser dependency. Use `selectolax.lexbor.LexborHTMLParser` (the old `selectolax.parser` modest backend raises on import in 1.x) or `python-calamine` for spreadsheets.
- Normalize into typed contract models. No untyped dictionaries cross the adapter boundary.
- Emit facts plus provenance: source URL, published date, retrieval time, license tag, and upstream revision if published.
- Keep retrieval timestamps in metadata, never inside fact rows.

The Phase 2 preview parsers do not run on a schedule or emit frozen production facts.
They accept archived inputs, yield typed observations, and are staged by
`scripts/stage_activity_preview.py`. No implicit redistribution rights.

## No Gold Writes

Adapters produce Bronze or Silver outputs only. The pipeline owns Gold Parquet, sort order, and checksums. Do not write `dist-data/`, do not generate consumer JSON slices, and do not modify pipeline output.

## TradeStat Rules

- Row key is `(hs_taxonomy, hsn_code, partner_iso2, period_month, flow_direction)`. Never join on commodity description.
- `hsn_code` is a zero-padded 8-character string at every layer. `5411` becomes `00005411`; never trim or pad inconsistently.
- Use `itc_hs_2026` for periods from `2026-04-01`. Keep earlier periods on their published taxonomy.
- Strip India total rows into `published_grand_totals` and exclude them from partner facts.
- Block YoY unit-price math when `unit_code` changes between periods.
- Preserve `unit_code` and quantity as published. Do not silently convert units.

## Fetching

- Automated ingest makes one logical period per invocation. A manual historical backfill may pass `--start` and `--end`; it must reuse one rate limiter and one checkpoint, write one manifest per completed period, and stop cleanly on the first failure so a rerun resumes.
- Use a clear User-Agent with the repository URL and a contact address.
- Set explicit timeouts. Retry at most twice, with backoff, and only after a transient network, 408/425/429, or 5xx failure.
- Never run parallel crawls against a portal. Never bypass authentication, captchas, or rate limits.
- Cache downloads under `raw_cache/` and reuse them for offline tests.
- `just probe` is a manual single-request check. Do not call live portals from unit tests or CI.

## Licensing and Scope

- TradeStat rows carry `GODL-India`.
- NSDL and AMFI rows carry `Upstream-Attributed-NonCommercial-Research`.
- Never ingest NSE/BSE prices, OHLCV, bhavcopies, Nifty index values, IEPF records, or citizen PII.
- Keep upstream attribution and terms links in adapter metadata.

## Commands

```bash
uv sync
uv run pytest adapters/<name>
uv run ruff check adapters/<name>
uv run ruff format --check adapters/<name>
uv run ty check
```

## Handoff

Report the portal endpoint, sample response shape, fixture used, row counts, license tag, and any taxonomy or unit change. Flag upstream drift with the `upstream-drift` label instead of guessing.
