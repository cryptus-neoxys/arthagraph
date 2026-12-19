# ArthaGraph

**Live Terminal:** https://arthagraph-web.sharma-dev4242.workers.dev  
**Browser SQL Workbench (DuckDB-WASM):** https://arthagraph-web.sharma-dev4242.workers.dev/explore/  
**MCP Server (Claude Desktop / Cursor / OpenCode):** `npx -y @arthagraph/mcp`  
**Parquet Mirror:** https://huggingface.co/datasets/cryptus-neoxys/arthagraph-india

![ArthaGraph Total Market Equity Divergence](https://arthagraph-web.sharma-dev4242.workers.dev/og/divergence/total-market-equity.png)

### Query Live Indian Telemetry in 3 Lines (Zero Signup, Zero API Key)

```sql
-- Run directly in DuckDB CLI against public Cloudflare R2 Parquet (HTTP Range reads):
SELECT
  date_trunc('month', period_end_date)::DATE AS month,
  source_id,
  round(sum(net_flow_inr_cr), 2) AS equity_net_inr_cr
FROM read_parquet('[https://pub-0330868ba7d241258cc9e2e95fd51fab.r2.dev/v1/fact_institutional_flows/year=*/data.parquet](https://pub-0330868ba7d241258cc9e2e95fd51fab.r2.dev/v1/fact_institutional_flows/year=*/data.parquet)')
WHERE instrument_class = 'equity'
GROUP BY 1, 2
ORDER BY 1 DESC, 2;
```

Open telemetry for Indian capital flows and real trade. ArthaGraph compiles
official NSDL FPI, AMFI monthly, and MoCI TradeStat releases into deterministic
Parquet Gold and static JSON slices. A static Astro site, build-time OG cards,
and a read-only MCP server consume the same release. There is no API key, no
database, and no request-time server.

**30-second tour:** pick a sector, compare foreign portfolio flows with the shared
market-wide domestic equity-MF series for the same month, then follow the mapped
companies and HSN codes into customs trade. Every response carries its snapshot,
license, and source URL.

## Divergence cards

![Sector divergence card with market-wide AMFI equity context](web/public/og/divergence/chemicals.png)

<!-- Generated from contracts/fixtures by `just og`; CI regenerates before deployment. -->

AMFI publishes one market-wide equity mutual-fund inflow series, not sector-level
domestic flows. The lead total-market card compares total NSDL FPI equity net with
AMFI market-wide equity-MF net inflow in INR crore, so `absorption_ratio` is exact
there: how many rupees of market-wide domestic equity inflow arrived for every rupee
of total FPI equity outflow. Sector cards use the same market-wide denominator as
context and do not claim a sector absorption ratio.

## Live release

All published artifacts share one static R2 origin with two frozen prefixes:

```text
https://pub-0330868ba7d241258cc9e2e95fd51fab.r2.dev
  /api/v1   JSON slices + releases/latest.json
  /v1       Parquet, SQLite, diffs, and releases/manifest.json
  /wasm     pinned DuckDB-WASM MVP binary (outside the Worker asset limit)
```

Every artifact is listed in the canonical manifest at
`/v1/releases/manifest.json` with its SHA-256, byte size, gzip size, schema name,
record count, and license. The consumer alias `/api/v1/releases/latest.json`
contains the same payload. In the manifest, JSON paths are relative to
`/api/v1`; bulk paths carry the `v1/` prefix.

### DuckDB

```sql
INSTALL httpfs; LOAD httpfs;
SELECT canonical_name, as_of_month, metrics.entity_count
FROM read_json_auto('https://pub-0330868ba7d241258cc9e2e95fd51fab.r2.dev/api/v1/sectors/chemicals.json');
```

### Python

```python
import json, urllib.request

url = "https://pub-0330868ba7d241258cc9e2e95fd51fab.r2.dev/v1/releases/manifest.json"
print(json.load(urllib.request.urlopen(url))["release_id"])
```

### curl

```bash
API=https://pub-0330868ba7d241258cc9e2e95fd51fab.r2.dev/api/v1
DATA=https://pub-0330868ba7d241258cc9e2e95fd51fab.r2.dev/v1
curl -s "$DATA/releases/manifest.json" | jq -r '.release_id, .snapshot_date'
curl -s "$API/divergence/total-market-equity.json" | jq '{headline, fpi_net_inr_cr, domestic_net_inr_cr, absorption_ratio}'
```

### MCP

```json
{"mcpServers": {
  "arthagraph": {"command": "npx", "args": ["-y", "@arthagraph/mcp"]}
}}
```

The server reads the same release over HTTPS. It exposes `search_indian_economy`,
`get_sector_flows`, `get_entity_telemetry`, `get_trade_hsn`, and
`get_latest_divergences`. See [mcp/README.md](mcp/README.md) for the full tool
surface and configuration.

## What is inside

| Artifact                            | Contents                                                                                               |
| ----------------------------------- | ------------------------------------------------------------------------------------------------------ |
| `/v1/releases/manifest.json`        | Canonical release manifest with checksums and coverage                                                 |
| `/api/v1/releases/latest.json`      | Consumer alias used by web and MCP                                                                     |
| `/api/v1/search-index.json`         | Sectors, listed companies, and HSN codes                                                               |
| `/api/v1/sectors/<slug>.json`       | FPI flows, shared market-wide AMFI equity context, metrics, top entities, divergence card              |
| `/api/v1/entities/<ISIN>.json`      | Registry identity, verified HSN exposures, trade telemetry                                             |
| `/api/v1/hsn/<code>.json`           | Export/import values, quantities, unit prices, partner rows                                            |
| `/api/v1/divergence/<slug>.json`    | FPI-versus-market-wide-equity card with monthly series; exact absorption only on `total-market-equity` |
| `/v1/fact_*/year=YYYY/data.parquet` | ZSTD-compressed facts sorted by `(period_date, primary_id)`                                            |
| `/v1/arthagraph-latest.sqlite`      | Offline query copy                                                                                     |
| `/v1/diffs/<YYYY-MM-DD>.ndjson`     | Release-to-release changes                                                                             |

Facts contain no wall-clock timestamps or random identifiers. Identical inputs
produce identical bytes and identical SHA-256 hashes.

## Licenses

| Layer              | License                                      | Applies to                                        |
| ------------------ | -------------------------------------------- | ------------------------------------------------- |
| Code               | `Apache-2.0`                                 | Adapters, pipeline, web, OG generator, MCP server |
| Registry           | `ODbL-1.0`                                   | Human-verified sector, entity, and HSN mappings   |
| TradeStat data     | `GODL-India`                                 | MoCI export/import facts and partner rows         |
| NSDL and AMFI data | `Upstream-Attributed-NonCommercial-Research` | FPI flows, AUC, AMFI flows, and AUM               |

TradeStat and NSDL/AMFI releases remain subject to their upstream terms. Keep
the source URL and license tag with any redistribution.

## Add a mapping in 5 minutes

Finance analysts can add one company-to-HSN exposure without writing code. Open
the structured issue form, name the public evidence URL, and the bot opens a
draft YAML pull request for human review:

**[Map a company to an HSN code](https://github.com/cryptus-neoxys/arthagraph/issues/new?template=map-company-hsn.yml)**

The full analyst walkthrough is in [CONTRIBUTING.md](CONTRIBUTING.md#track-1-yaml-analysts-15-minutes).

## Citation

If you use a release in research or an article, cite the snapshot:

```bibtex
@misc{arthagraph2026,
  title        = {ArthaGraph: Open Indian capital-flow and real-trade telemetry},
  author       = {{ArthaGraph contributors}},
  year         = {2026},
  howpublished = {\url{https://github.com/cryptus-neoxys/arthagraph}},
  note         = {Snapshot 2026-11-30; static release at
                  https://pub-0330868ba7d241258cc9e2e95fd51fab.r2.dev/api/v1}
}
```

## Energy and aviation (local preview)

The optional [Phase 2 activity preview](docs/PHASE2-ACTIVITY-PREVIEW.md)
compares archived PPAC and reviewed DGCA observations. It is not a public feed
and is excluded from the scheduled production release.

## Development

```bash
uv sync
uv run pytest
uv run ruff check .
pnpm install
pnpm --filter mcp test && pnpm --filter mcp build
pnpm --filter web build
```

Run the full local gate with `just check`. Regenerate frozen contracts with
`uv run python contracts/scripts/export_schemas.py` and
`uv run python contracts/scripts/generate_golden_fixtures.py`.

## Scope

No NSE/BSE price or index redistribution, no IEPF or citizen PII, no live
database servers at runtime, and no runtime WASM OG workers. See
[AGENTS.md](AGENTS.md) for the data invariants and the worktree ownership map.
