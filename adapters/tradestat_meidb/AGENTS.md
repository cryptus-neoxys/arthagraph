# adapters/tradestat_meidb/

MoCI TradeStat MEIDB adapter. It owns monthly 8-digit ITC-HS export and import
pages, saved HTML artifacts, and parser tests. It does not write Gold data.

## Endpoints

- Portal root: `https://tradestat.commerce.gov.in/meidb/`
- All commodities, one month and report: `commoditywise_export`, `commoditywise_import`
- One HS code, all partners: `commodity_wise_all_countries_export`,
  `commodity_wise_all_countries_import`

The portal serves one report per request: US dollar million (`ddReportVal=1`),
quantity (`2`), or rupee crore (`3`). Fetch downloads all three and the parser
merges them by row key. It refuses periods spanning more than one calendar month
so `published_grand_totals` cannot collide across periods.

## Fetch contract

`fetch.py` uses one `httpx.Client` per run so Laravel session cookies survive.
Each POST is preceded by a fresh GET for `input[name="_token"]`; a token is never
reused. Requests wait at least four seconds plus jitter, retry at most twice on
transport or 5xx failures, and never run in parallel.

`fetch_checkpoint.json` records completed downloads by task key and SHA-256. A
rerun skips every page whose bytes still match. Successful runs write
`meidb_<start>_<end>.json`, which lists each HTML page, its report kind, page
kind, period, flow, and checksum. `parse()` accepts that manifest or a single
HTML page with an optional `<stem>.meta.json` sidecar.

`--probe` makes one request and prints exactly:

```json
{"reachable": true, "status_code": 200, "last_updated": "2026-11-18", "geo_blocked_suspected": false}
```

The CLI loads unique 8-digit `hsn_code` values from
`registry/hsn_to_entity/*.yaml` for partner splits by default. `--hsn` overrides
that list. `--latest` reads the portal's published range and fetches the newest
month; `--start` and `--end` must span one calendar month.

## Parser invariants

- Fact key: `(hs_taxonomy, hsn_code, partner_iso2, period_month, flow_direction)`.
- Commodity descriptions never enter a key. Duplicate descriptions stay distinct.
- `hsn_code` is always eight digits. `5411` becomes `00005411`.
- `itc_hs_2026` applies from 2026-04-01; earlier months use `itc_hs_2022`.
- `India's Total Export/Import` rows go only to `published_grand_totals` as
  `export:all:<metric>` or `import:all:<metric>`.
- Partner-page `Total` rows use scope `hsn_<code>`; they never overwrite `all`.
- Units normalise to UN/CEFACT. Unknown labels skip the row.
- `implied_unit_price_usd` exists only when quantity is greater than zero.
- World-level commodity pages use partner code `WL`. Real country pages use ISO2.

## Fixtures and tests

`fixtures/` holds March and April 2026 export pages, April import pages, partner
pages, and three manifests. They cover duplicate descriptions, grand-total
stripping, zero quantity, a KGM to NOS transition, and the `(R)`/`(F)` flags.
Tests use `httpx.MockTransport`; they never call the portal.

```bash
uv run pytest adapters/tradestat_meidb
uv run ruff check adapters/tradestat_meidb
uv run ruff format --check adapters/tradestat_meidb
uv run ty check
```

Live checks are manual, single-request `just probe` runs. Rows carry
`GODL-India`; the manifest records `license_spdx_or_id`.
