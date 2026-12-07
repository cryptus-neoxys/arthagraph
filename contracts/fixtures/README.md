# Golden fixtures

Deterministic Step 0 fixtures for adapters, the DuckDB pipeline, the static web app,
OG cards, and MCP tests. Every byte is generated, never hand-edited.

Regenerate from the repository root:

```bash
uv run python contracts/scripts/generate_golden_fixtures.py
```

The generator uses seed `0xA27A2026`, a fixed snapshot of `2026-11-30`, and fixed
provenance timestamps. Two runs produce byte-identical Parquet and JSON files.

## Parquet

| File | Rows | Table spec |
| --- | ---: | --- |
| `fact_institutional_flows.parquet` | 144 | `FACT_INSTITUTIONAL_FLOWS_TABLE` |
| `fact_trade_hsn.parquet` | 1,568 | `FACT_TRADE_HSN_TABLE` |
| `meta_provenance.parquet` | 72 | `META_PROVENANCE_TABLE` |

Coverage is December 2024 through November 2026. NSDL FPI and AMFI rows are monthly;
TradeStat rows are partner-level monthly exports and imports.

## JSON slices

All slices live under `api/v1/` and validate against `contracts/jsonschema/`:

| Path | Contract |
| --- | --- |
| `sectors/chemicals.json` | `SectorSlice` |
| `sectors/pharmaceuticals.json` | `SectorSlice` |
| `entities/INE463A01038.json` | `EntitySlice` |
| `entities/INE044A01036.json` | `EntitySlice` |
| `entities/INE361B01024.json` | `EntitySlice` |
| `entities/INE647A01010.json` | `EntitySlice` |
| `entities/INE769A01020.json` | `EntitySlice` |
| `hsn/29339990.json` | `HsnSlice` |
| `hsn/29420090.json` | `HsnSlice` |
| `hsn/29163990.json` | `HsnSlice` |
| `hsn/38089199.json` | `HsnSlice` |
| `hsn/29339991.json` | `HsnSlice` |
| `hsn/29339999.json` | `HsnSlice` |
| `divergence/chemicals.json` | `DivergenceCardData` |
| `divergence/pharmaceuticals.json` | `DivergenceCardData` |
| `search-index.json` | `SearchIndexFile` |
| `releases/latest.json` | `ReleaseManifest` |

Every slice stays under 25 KB gzipped. The sample search index is also under that
budget; production search indexes have a 150 KB gzipped budget.

## Taxonomy edge cases

- `itc_hs_2022` applies before `2026-04-01`; `itc_hs_2026` applies on and after it.
- HSN `29339990` splits into `29339991` and `29339999` in April 2026.
- HSN `29420090` changes from `KGM` to `NOS` in April 2026.
- YoY values are suppressed when the prior-year row has a different taxonomy or unit.
- April 2026 rows are provisional; May 2026 rows are revised.

## Licenses

TradeStat-derived rows carry `GODL-India`. NSDL and AMFI rows carry
`Upstream-Attributed-NonCommercial-Research`. Entity pages are illustrative fixture
data and do not replace the human-verified registry.
