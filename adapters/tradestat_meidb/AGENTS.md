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
merges them by row key. A multi-month range is split into one manifest per
calendar month so `published_grand_totals` never collide across periods.

## Fetch contract

`fetch.py` uses one `httpx.Client` per run so Laravel session cookies survive.
The portal rotates the CSRF token when it regenerates the session after a POST,
so the adapter adopts the fresh `_token` embedded in each response instead of
replaying a stale one. When a response carries no token the cache is cleared and
the next POST is preceded by a token GET, which avoids a doomed POST either way.
A marked 403/419 or token-mismatch page still refreshes the token and retries.
An unmarked 403, a body-level geo-block page, and a 200 page without the
`Data available` stamp raise `PortalAccessBlockedError` instead of being
checkpointed as data.
Requests use the module-level `FETCH_TIMEOUT` (15s connect/write/pool, 45s read),
wait at least four seconds plus jitter, retry at most twice on transport,
408/425/429, or 5xx failures, and never run in parallel. Every finished task
prints one flushed stderr line:
`[i/N] <flow> <scope> <hsn> <metric> -> <status> (Xs)`, where status is `cached`,
`ok`, or `failed: <ExceptionClassName>`.

`fetch_checkpoint.json` records completed downloads by task key and SHA-256. A
rerun skips every page whose bytes still match. `fetch_many()` processes a range
month by month and writes one completed-month manifest
`meidb_<month-start>_<month-end>.json` before starting the next month, so a
mid-run failure leaves every completed month stageable and resumes from the
first missing page. `parse()` accepts each monthly manifest or a single HTML
page with an optional `<stem>.meta.json` sidecar.

`--probe` makes one request and prints exactly:

```json
{"reachable": true, "status_code": 200, "last_updated": "2026-11-18", "geo_blocked_suspected": false}
```

The CLI loads unique 8-digit `hsn_code` values from
`registry/hsn_to_entity/*.yaml` for partner splits by default. `--hsn` overrides
that list. `--latest` reads the portal's published range and fetches the newest
month. `--start` and `--end` accept an inclusive multi-month window for a manual
historical backfill; each completed month gets its own manifest. A failed run
exits non-zero with a JSON error and resumes from the checkpoint on the next run.

## Parser invariants

- Fact key: `(hs_taxonomy, hsn_code, partner_iso2, period_month, flow_direction)`.
- Commodity descriptions never enter a key. Duplicate descriptions stay distinct.
- `hsn_code` is always eight digits. `5411` becomes `00005411`.
- `itc_hs_2026` applies from 2026-04-01; earlier months use `itc_hs_2022`.
- `India's Total Export/Import` rows go only to `published_grand_totals` as
  `export:all:<metric>` or `import:all:<metric>`.
- Partner-page `Total` rows use scope `hsn_<code>`; they never overwrite `all`.
- Units normalise to UN/CEFACT. Unknown labels skip the row. Partner quantity
  pages may publish the unit only in the page header
  (`Commodity: … Unit: KGS`); use it when the table has no Unit column.
- Skipped-row warnings aggregate per category and show up to five labels by
  count, so an unmapped partner or unit never prints one line per row. Rows kept
  despite an unknown unit are reported as retained, not skipped.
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
