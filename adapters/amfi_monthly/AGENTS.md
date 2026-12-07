# adapters/amfi_monthly/

Ownership: `wt/adapter-amfi`. Edit only this folder. Do not touch `contracts/`, other adapters, or root lockfiles.

## What this adapter does

The adapter downloads the monthly AMFI industry flow workbook from the AMFI Monthly page and parses it into `FactInstitutionalFlow` rows plus reconciliation totals. It implements `AdapterProtocol` through `AmfiMonthlyAdapter` in `adapter.py`.

Source: `https://www.amfiindia.com/research-information/amfi-monthly`
Portal files: `https://portal.amfiindia.com/spages/am<mon><year>repo[revised].xls`
Cadence: monthly
License: `Upstream-Attributed-NonCommercial-Research`

## Commands

```bash
uv run pytest adapters/amfi_monthly
uv run ruff check adapters/amfi_monthly
uv run ruff format --check adapters/amfi_monthly
uv run ty check
```

Regenerate the synthetic fixtures after changing their shape:

```bash
uv run python adapters/amfi_monthly/fixtures/generate_fixtures.py
```

## Fetch

`fetch.py` reads workbook links from the server HTML. It also scans the embedded Next.js payload for absolute portal URLs. Relative `/spages/` links are moved to the `portal.amfiindia.com` host.

- `discover_workbooks(html)` returns links sorted by month, with revised files ordered after the original for the same month.
- `select_workbook(links, period)` picks the newest workbook inside the requested `FetchPeriod`. A revised file wins over the original for the same month.
- `download_workbook(link, out_dir)` writes `amfi_monthly_<YYYY-MM>.xls` or `.xlsx`, adds `-revised` when the source URL is a revision, and writes a sibling `.meta.json` sidecar containing the source URL, SHA-256, size, revision flag, retrieval time, license, and upstream `Last-Modified` date when present.
- `download_month_range(links, start, end, out_dir)` selects the best (revised) workbook per month and downloads each missing month. A cached workbook with a matching sidecar SHA-256 is reused, so a mid-run 5xx resumes from the first missing month.
- Requests are serial, use a repository User-Agent, time out after 30 seconds, and retry at most twice on transient network, 408/425/429, or 5xx failures. A process-local clock enforces a 3-second gap between portal requests.
- `--probe` performs one index request and prints JSON reachability metadata. It does not download a workbook.

Run a single month, a historical range, or the live probe manually:

```bash
uv run python -m adapters.amfi_monthly.fetch --month 2026-09 --out-dir raw_cache/amfi_monthly
uv run python -m adapters.amfi_monthly.fetch --start 2025-10-01 --end 2026-11-30 --out-dir raw_cache/amfi_monthly
uv run python -m adapters.amfi_monthly.fetch --probe
```

## Parse

`parse.py` opens both legacy OLE `.xls` files and zip-based `.xlsx` files with `python-calamine`. Some AMFI URLs end in `.xls` while serving zip bytes. The loader retries through `from_filelike` when the path-based reader fails.

The header is found by anchors, never by a fixed row or column:

- category: `Scheme Category`, `Scheme Name`, `Category of the Scheme`, or `Type and Category`
- net flow: `Net Inflow`
- AUM: `Net Assets Under Management` or `Net Assets under Mgmt`
- average AUM: `Average Net Assets`

Section context comes from the `Sr` marker column. Uppercase `A`, `B`, and `C` set the open, close, and interval parent. Uppercase Roman numerals set a subsection. Lowercase Roman numerals are leaf rows.

Rows are mapped to six adapter-local asset-class buckets. The bucket becomes `canonical_sector_id = "sec:amfi-<bucket>"`, and `instrument_class` separates mixed buckets such as index, ETF, and sectoral.

| Bucket | Examples | Instrument classes |
| --- | --- | --- |
| `debt` | Liquid Fund, Corporate Bond Fund, Fixed Term Plan | debt |
| `equity` | Large Cap Fund, Small Cap Fund, ELSS | equity |
| `hybrid` | Arbitrage Fund, Equity Savings Fund, Retirement Fund | hybrid |
| `index` | Index Fund subrows | equity, debt, hybrid |
| `etf` | Equity ETF, Debt ETF, Gold ETF | equity, debt, hybrid, money_market |
| `sectoral` | Sectoral Fund, Thematic Fund, Sectoral/Thematic Funds | equity, debt, hybrid |

Sectoral and thematic rows are carved out of their parent asset class. Adding the six buckets reproduces the workbook total, except for rows the adapter skips, such as overseas fund of funds.

The reporting month comes from the filename first, then the sheet name, title, or header cells. The period end is the last calendar day of that month.

## Published totals

`ParseResult.published_grand_totals` holds published values, not sums of parsed facts. The frozen contract limits keys to a trade-shaped grammar, so AMFI totals use the `export:` reconciliation namespace:

- `export:amfi_grand_total_net_inflow:value_inr_cr`
- `export:amfi_grand_total_aum:value_inr_cr`
- `export:amfi_fund_of_funds_domestic_net_inflow:value_inr_cr`
- `export:amfi_fund_of_funds_domestic_aum:value_inr_cr`
- `export:amfi_sip_contribution:value_inr_cr` when the workbook publishes a SIP row

The real monthly workbook usually has no SIP row. In that case the parser emits a warning and omits the SIP key. It also scans sheets whose names contain `SIP`.

## Fixtures and tests

`fixtures/amfi_monthly_standard.xlsx` is a standard header layout with all six buckets, a grand total, fund-of-funds row, and a SIP row. `fixtures/amfi_monthly_shifted.xlsx` has a merged title and group header, a header row shifted to column C, multi-class index and ETF rows, and SIP totals.

The generator uses only the standard library and fixes zip timestamps, so regenerating the fixtures produces identical bytes. `tests/test_fixtures.py` compares the committed bytes with a fresh build.

`tests/test_parse.py` covers bucket totals, shifted headers, period inference, mislabelled zip payloads, revised filenames, determinism, and Hypothesis properties for header detection, numeric parsing, and bucket classification. `tests/test_fetch.py` covers discovery, selection, sidecar metadata, polite delay, probe JSON, and CLI behaviour with mock transports. No test calls the live portal.

## Known risks

- AMFI changes category names between releases. Anchors and section markers are matched by token, but a new category name may need a mapping update in `classify_bucket`.
- The workbook does not publish sector-level detail. The buckets are fund asset classes, not the canonical economic sectors in `registry/sectors.yaml`. The pipeline or registry must map them before sector-level comparison.
- The six bucket IDs are adapter-local (`sec:amfi-*`) and do not add rows to the registry's canonical sector list.
- A SIP total is accepted only from a row that mentions SIP plus contribution, collection, or inflow. If AMFI moves SIP data to another release, the parser will warn instead of guessing.
