# AGENTS.md

Repository-wide rules for ArthaGraph. Read this file and the nearest scoped `AGENTS.md` before editing. Scoped files add constraints; they never relax these rules.

## Architecture

ArthaGraph is a static, zero-server telemetry product for India capital flows and real trade. Official upstream data (NSDL FPI, AMFI monthly, MoCI TradeStat) enters through typed adapters, becomes deterministic DuckDB/Parquet Gold, then precompiled JSON slices. Consumers are a static Astro site, build-time OG cards, and a read-only MCP server over stdio. Hosting is Cloudflare Workers Static Assets plus R2 for Parquet range reads. No application database runs at request time.

## Scope and Non-Goals

- No NSE/BSE price, OHLCV, bhavcopy, or Nifty index redistribution.
- No IEPF data and no citizen PII.
- No live database servers at runtime: no Postgres, MySQL, Redis, or hosted DuckDB.
- No runtime WASM OG workers. OG generation is build-time only.
- No scraped content without a license tag and source attribution.
- No joins keyed on free-text commodity descriptions.

## Commands

```bash
uv sync
uv run pytest
uv run ruff check .
pnpm install
pnpm --filter web build
pnpm --filter mcp build
just verify-model
```

Full local gate, then deterministic fixture regeneration:

```bash
just check
uv run python contracts/scripts/generate_golden_fixtures.py
just stage-bronze
just build-live
```

`just build` is the fixture build. `just stage-bronze` turns downloaded raw adapter artifacts into Bronze Parquet; `just build-live` runs the deterministic Gold/slice build from that Bronze directory. Live portal probes are manual, single-request runs of `just probe`.

## Change Workflow

1. Read this file and the scoped `AGENTS.md` for the folder you will touch.
2. Confirm the folder and worktree in the ownership map.
3. Change only that folder. Do not clean up or reformat adjacent code.
4. Update tests and fixtures with the change.
5. Run the language gate for the code you touched, then `just check`.
6. Report commands, outputs, hashes, and unresolved risk.

## Change Discipline

- Do not add a dependency, service, or deployment target without Step 0 owner approval.
- Preserve public URLs, JSON field names, and file paths unless the change is explicitly breaking.
- Do not commit generated build output such as `dist-data/`, raw caches, or local databases.
- Prefer removing a parallel code path over maintaining two implementations.

## Worktree Isolation Rule

> Only edit files inside your assigned folder(s). NEVER modify `contracts/` or root lockfiles unless explicitly instructed.

One worktree owns one top-level area. Do not reformat, rename, or delete files outside your scope, including another worktree's partial work.

## Ownership Map

| Path | Worktree | Scope |
| --- | --- | --- |
| `contracts/` | none | Frozen schemas, Python models, fixtures, scripts |
| `config/` | none | Canonical non-secret platform manifest and thin readers |
| `docs/`, `SECURITY.md` | none | Runbook, security policy, operational prose |
| `adapters/nsdl_fpi/` | `wt/adapter-nsdl` | NSDL FPI adapter |
| `adapters/amfi_monthly/` | `wt/adapter-amfi` | AMFI monthly adapter |
| `adapters/tradestat_meidb/` | `wt/adapter-tradestat` | TradeStat adapter |
| `registry/` | `wt/registry-rosetta` | Human-verified mappings and concordance |
| `pipeline/` | `wt/pipeline-duckdb` | DuckDB build, Parquet, JSON slices |
| `web/` except explore paths | `wt/web-core` | Static Astro pages and components |
| `web/src/pages/explore.astro`, `web/src/components/explore/` | `wt/web-explore-wasm` | DuckDB-WASM island only |
| `og-gen/` | `wt/og-cards-release` | Build-time 1200x630 cards |
| `mcp/` | `wt/mcp-server` | Read-only stdio MCP server |
| `.github/` | `wt/ci-oss-gravity` | Workflows, issue forms, bots |
| `scripts/` | `wt/registry-rosetta` | Bootstrap (Step 0 owner) and registry tooling |

## Contracts Freeze

`contracts/` is read-only for Wave 1 and Wave 2. A change needs explicit Step 0 owner approval, then schema export, TypeScript type updates, fixture regeneration, and a typecheck of the fixtures in the same change. Never hand-edit generated JSON Schema or golden fixture JSON.

## Data Invariants

- TradeStat row key: `(hs_taxonomy, hsn_code, partner_iso2, period_month, flow_direction)`. Never key on commodity text.
- `hsn_code` is always a zero-padded 8-character string.
- Use `itc_hs_2026` for periods on or after `2026-04-01`; older periods keep their published taxonomy.
- Block YoY comparisons across mismatched `unit_code` values.
- Strip India total rows into `published_grand_totals`. They never enter partner-level facts.
- Gold Parquet uses ZSTD compression and is sorted by `(period_date, primary_id)`.
- Facts contain no wall-clock timestamps or random identifiers. Identical inputs produce identical `sha256` hashes.
- License tags: TradeStat `GODL-India`; NSDL and AMFI `Upstream-Attributed-NonCommercial-Research`.
- Every golden fixture and compiled JSON slice stays under 25 KB gzipped. `search-index.json` stays under 150 KB gzipped.
- DuckDB-WASM is 0 KB outside `web/src/pages/explore.astro` and `web/src/components/explore/`.

## Definition of Done

- All unit tests pass, including contract and fixture tests.
- Zero lint or type errors: `ruff`, `ty`, Biome, and `astro check` where applicable.
- Deterministic outputs verified by regenerating fixtures and comparing `sha256` values.
- No wall-clock values or random IDs inside fact rows.
- Slice and fixture gzip budgets above are met.
- A scoped `AGENTS.md` exists for every area you touched and is updated if behavior changed.

## Tooling

- Python 3.12 and `uv` only. Never use `pip`, `poetry`, or `conda`.
- JavaScript and TypeScript use `pnpm` only. Never use `npm` or `yarn`.
- Python gate: `uv run ruff check .`, `uv run ruff format --check .`, `uv run ty check`, `uv run pytest`.
- JS gate: `pnpm exec biome check .`, plus the package build and test scripts.
- Git hooks live in `lefthook.yml`. Do not bypass them with `--no-verify` except during an announced emergency.

## Skill Routing

- Python (`adapters/`, `pipeline/`, `contracts/python/`, `scripts/`): use `uv`, `ruff`, `ty`, and `arthagraph-data-hygiene`.
- DuckDB SQL (`pipeline/`, `web/src/components/explore/`): use `motherduck-duckdb-sql`.
- Frontend & OG Cards (`web/`, `og-gen/`): use `astro-best-practices` and `impeccable` (respect `DESIGN.md`).
- Cloudflare & MCP (`wrangler.jsonc`, `.github/`, `mcp/`): use `wrangler`, `frameworks-on-cloudflare`, and `mcp-builder`.
- Docs and prose (`AGENTS.md`, `README.md`, docs): use `humanizer` before handoff.
- Bugs and failing tests: use `systematic-debugging` before proposing a fix.
- TradeStat session, retry, or checkpoint changes (`verification/tradestat_session/`, `adapters/tradestat_meidb/fetch.py`): use the `tradestat-session-model` skill and run `just verify-model`.
- Before claiming ANY task complete or opening a PR: follow `verification-before-completion`.

## Secret Hygiene

- Never commit `.env`. Commit only placeholder keys in `.env.example`.
- Never paste tokens, cookies, or portal session data into issues, logs, fixtures, or chat.
- Load secrets from the environment. Do not echo them in scripts or CI.
- Live portal probes are single-request, rate-limited, and polite. No crawlers, no retry storms.
- Report suspected leaks immediately and rotate the credential.

## Product Spec

`project-context.md` is the product specification when present. Read it before larger changes. Do not invent its contents or treat this file as a substitute. If the spec and a scoped document disagree, stop and ask the Step 0 owner.
