# @arthagraph/mcp

A zero-server MCP server for Indian capital flows and real trade. It reads the
static ArthaGraph JSON release over HTTPS and returns telemetry with the release
snapshot, license, and source URL attached. There is no API key, database, or
ArthaGraph backend.

## Run it

```bash
npx -y @arthagraph/mcp
```

Example MCP client configuration:

```json
{
  "mcpServers": {
    "arthagraph": {
      "command": "npx",
      "args": ["-y", "@arthagraph/mcp"],
      "env": {
        "ARTHAGRAPH_DATA_URL": "https://pub-0330868ba7d241258cc9e2e95fd51fab.r2.dev/api/v1"
      }
    }
  }
}
```

The server speaks stdio. stdout is reserved for JSON-RPC; diagnostics go to
stderr.

## Tools

| Tool | Input | Returns |
| --- | --- | --- |
| `search_indian_economy` | `query`, optional `kind`, `limit`, `offset` | Ranked sectors, listed companies, and HSN codes from the static search index |
| `get_sector_flows` | `sector_slug`, optional `months` | FPI series, shared market-wide AMFI equity context, 12-month metrics, top entities, divergence card |
| `get_entity_telemetry` | `isin_or_symbol`, optional `months` | Registry identity, HSN exposures, monthly customs trade telemetry |
| `get_trade_hsn` | `hsn_code`, optional `partner_iso2`, `months` | Export/import value, quantity, unit price, partner rows; `WL` world aggregate by default |
| `get_latest_divergences` | optional `limit` | Latest total-market and sector divergence cards; absorption is exact only on the total-market card |

Successful responses share one envelope:

```json
{
  "snapshot": {
    "release_id": "rel-2026-11-30-7aac3305",
    "snapshot_date": "2026-11-30",
    "generated_at_utc": "2026-12-01T00:00:00Z",
    "pipeline_git_sha": "17f4c464f83d927261f9c4dfcdb95379833fc161",
    "api_base_url": "/api/v1",
    "data_url": "https://pub-0330868ba7d241258cc9e2e95fd51fab.r2.dev/api/v1"
  },
  "license": ["GODL-India"],
  "source_url": "https://pub-0330868ba7d241258cc9e2e95fd51fab.r2.dev/api/v1/hsn/29339990.json",
  "data": {}
}
```

Failed calls set `isError` and return a stable structured body:

```json
{
  "error": {
    "code": "NOT_FOUND",
    "message": "No HSN slice is published for 00000541.",
    "details": { "hsn_code": "00000541" }
  }
}
```

Codes: `INVALID_INPUT`, `NOT_FOUND`, `DATA_UNAVAILABLE`, `INTERNAL`.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `ARTHAGRAPH_DATA_URL` | `https://pub-0330868ba7d241258cc9e2e95fd51fab.r2.dev/api/v1` | Release prefix that serves `releases/latest.json` and the slices |
| `ARTHAGRAPH_CACHE_DIR` | OS temp dir + `arthagraph-mcp-cache` | Local cache; `off` disables disk caching |
| `ARTHAGRAPH_CACHE_TTL_SECONDS` | `900` | Cache lifetime |
| `ARTHAGRAPH_REQUEST_TIMEOUT_SECONDS` | `10` | Per-request timeout |

The client caches only successful JSON responses, in memory and on disk. It
never caches a missing slice or an error. A fetch is a plain HTTPS GET with no
credentials.

## Data and licenses

- Code is Apache-2.0.
- Registry metadata is ODbL-1.0.
- TradeStat-derived fields are `GODL-India`.
- NSDL and AMFI-derived fields are `Upstream-Attributed-NonCommercial-Research`.

## Development

```bash
pnpm install
pnpm --filter mcp test
pnpm --filter mcp build
pnpm exec biome check mcp
```

Tests run offline against `contracts/fixtures/api/v1` through a mocked fetch,
plus one localhost stdio smoke test. No test calls a live portal or the public
R2 bucket.
