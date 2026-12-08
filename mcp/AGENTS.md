# mcp/

Read-only stdio MCP server for ArthaGraph data. It is published as
`@arthagraph/mcp` and runs via `npx -y @arthagraph/mcp`.

## Ownership

`wt/mcp-server` owns `mcp/`. Do not edit web, pipeline, adapters, contracts, or root lockfiles.

## Data Access

- Read precompiled static JSON slices from `ARTHAGRAPH_DATA_URL`, default
  `https://pub-0330868ba7d241258cc9e2e95fd51fab.r2.dev/api/v1`.
- No live database, no query server, no DuckDB daemon, no API key, and no
  upstream portal calls at tool runtime.
- Successful slices are cached in memory and in the OS temp directory
  (`ARTHAGRAPH_CACHE_DIR`, default `arthagraph-mcp-cache`). Cached entries keep
  the response `ETag`; an expired entry revalidates with `If-None-Match` and
  reuses the body on `304`, which limits R2 Class B reads. A slice is cached
  only after its schema validator returns; malformed 200 bodies are never
  persisted. Missing slices and errors are never cached.
- Load data lazily per tool call and keep memory bounded.
- Return the release snapshot, license, and source URL with every data response.

## Server

- stdio is the only transport.
- Reserve stdout for JSON-RPC. Send logs and diagnostics to stderr only.
- Never print banners, progress bars, or debug output to stdout.
- Handle SIGINT and SIGTERM by closing cleanly.
- Keep startup fast. Tool listing never touches the network.

## Tools

The published v1 surface uses exactly these five snake_case names:

- `search_indian_economy`
- `get_sector_flows`
- `get_entity_telemetry`
- `get_trade_hsn`
- `get_latest_divergences`

The historical `arthagraph_` prefix convention is superseded for this surface;
the package name already namespaces the server. New tools should still use
snake_case and an action-oriented name.

Every tool has a description that states what it returns, the release it reads,
and its license. Input schemas are explicit and strict; unknown fields are
rejected. Search, sector, entity, and HSN history are bounded by a maximum page
or month window.

Responses use one envelope: `snapshot`, `license`, `source_url`, and `data`.
`get_trade_hsn` defaults `partner_iso2` to `WL`, a world aggregate computed from
the published partner rows, because India total rows never enter partner facts.

AMFI domestic equity is market-wide, not sector-specific. `get_sector_flows`
repeats the shared series as context. `get_latest_divergences` returns the
`sec:total-market-equity` card first when present; sector cards carry a null
`absorption_ratio` and never claim sector-level AMFI demand. Legacy sector cards
from older releases are normalized on read for both tools.

## Packaging

`bin` values in `mcp/package.json` are relative paths without a leading `./`.
npm >= 11.6 strips a bin entry that begins with `./`, which silently removes the
`arthagraph-mcp` binary from the published tarball. The package test enforces
this.

## Errors

- Return structured errors: `code`, `message`, and an optional `details` object.
- Stable codes: `INVALID_INPUT`, `NOT_FOUND`, `DATA_UNAVAILABLE`, `INTERNAL`.
- Never expose stack traces, filesystem paths, environment variables, or tokens.
- A missing slice is `DATA_UNAVAILABLE` or `NOT_FOUND`, never an empty result.

## Testing

- Unit tests run against `contracts/fixtures/api/v1` through an injected fetch
  mock. No live portal or public CDN calls.
- The stdio smoke test starts a loopback fixture server and spawns the built CLI.
  Loopback is the only socket used in the suite.
- Coverage includes tool discovery, strict input validation, pagination bounds,
  structured error codes, license metadata, caching, and SIGTERM shutdown.

## Commands

```bash
pnpm install
pnpm --filter mcp build
pnpm --filter mcp test
pnpm exec biome check mcp
```

## Handoff

Report tools added or changed, input and output schemas, fixture coverage, and
the stdio smoke test. Flag any tool that needs a pipeline slice instead of
reading a file directly.
