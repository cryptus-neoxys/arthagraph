# ArthaGraph

Open, reproducible telemetry for Indian capital flows and real trade. ArthaGraph
turns public NSDL FPI, AMFI, and MoCI TradeStat releases into deterministic Parquet
Gold and precompiled JSON slices that a static Astro site, build-time OG cards, and
a read-only MCP server can consume without a runtime database.

## Status

Step 0 freezes the cross-language contracts, golden fixtures, and monorepo
scaffolding. Adapters, registry mappings, the DuckDB pipeline, the consumer site,
OG generation, MCP tools, and CI land in Wave 1 worktrees.

## Layout

| Path | Purpose |
| --- | --- |
| `contracts/` | Frozen Pydantic models, JSON Schemas, TypeScript types, golden fixtures |
| `adapters/` | One government-portal adapter per subfolder |
| `registry/` | Human-verified sector, entity, and HSN mappings |
| `pipeline/` | Deterministic DuckDB and Parquet build |
| `web/` | Static Astro consumer site |
| `og-gen/` | Build-time 1200x630 social cards |
| `mcp/` | Read-only stdio MCP server |
| `scripts/` | Bootstrap and repository maintenance tooling |

DuckDB-WASM is limited to `web/src/pages/explore.astro` and
`web/src/components/explore/`. Everything else ships precompiled JSON.

## Commands

```bash
uv sync
uv run pytest
uv run ruff check .
pnpm install
pnpm --filter web build
pnpm --filter mcp build
```

Regenerate the frozen schemas and fixtures:

```bash
uv run python contracts/scripts/export_schemas.py
uv run python contracts/scripts/generate_golden_fixtures.py
```

Run the full local gate with `just check`.

## Scope

No NSE/BSE price or index redistribution, no IEPF or citizen PII, no live database
servers, and no runtime WASM OG workers. See `AGENTS.md` for the full invariants and
the per-worktree ownership map.

## Licenses

TradeStat-derived rows carry `GODL-India`. NSDL and AMFI-derived rows carry
`Upstream-Attributed-NonCommercial-Research`. The registry is human-verified.
