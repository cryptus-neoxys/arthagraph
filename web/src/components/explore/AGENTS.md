# web/src/components/explore/

Exclusive ownership: `wt/web-explore-wasm`. This is the only client-side query surface in ArthaGraph.

## Boundary

DuckDB-WASM imports are allowed only in this directory and in `web/src/pages/explore.astro`. Every other file in `web/` must ship 0 KB DuckDB-WASM. Do not import this component from unrelated pages.

Do not edit `web/` core files, `contracts/`, or pipeline code from this worktree. If the page shell needs a change, coordinate with `wt/web-core`.

## Data Access

- Query Parquet with HTTP range requests against R2. Use `https://` URLs from the published manifest.
- Never download the full Parquet file for a filtered view. Read only the footer and the row groups the query needs.
- The R2 CORS policy must expose `ETag`, `Content-Length`, `Content-Range`, and `Accept-Ranges`. Update `scripts/r2-cors.json` only through the scripts owner.
- Keep the Parquet schema identical to the frozen contract. Do not create local tables with drifting column names.
- Push filters and column projection into SQL. Limit result rows before rendering.
- Cache the database instance for the page session and terminate workers on teardown.

## WASM Isolation

- No build-time DuckDB-WASM execution.
- No runtime OG rendering and no WASM OG worker. OG cards are generated at build time by `og-gen/`.
- Load the WASM bundle lazily after a user action or when the island becomes visible.
- Pin the `@duckdb/duckdb-wasm` version in `web/package.json`. Do not load a floating CDN build.
- Serve WASM assets as static files. No server-side proxy.

## UX and Failure

- Show a static summary or table before the island loads.
- Provide a clear error state when range requests, CORS, or WASM initialization fail.
- Keep loading states stable in height to avoid layout shift.
- Expose keyboard controls for filters and sorting.
- Announce result counts to assistive technology.
- Respect `prefers-reduced-motion` in any chart animation.

## Verification

```bash
pnpm --filter web build
pnpm --filter web exec astro check
rg -n "duckdb" web/src --glob '!**/components/explore/**' --glob '!**/pages/explore.astro'
```

The search must return no DuckDB-WASM import outside the allowed files. Test range requests in a browser with the network panel and confirm `206 Partial Content` responses.

## Handoff

Report the Parquet files queried, columns projected, range request behavior, bundle size added, fallback behavior, and the isolation check output. Flag any query that needs a new slice or index to the pipeline owner.

## Implementation

- `presets.ts` holds the five one-click SQL presets. World totals use
  `partner_iso2 = 'WL'`; China slices use `'CN'`.
- `sources.ts` resolves `PUBLIC_PARQUET_BASE_URL`, falls back to the Vite-served
  repository fixtures in dev, and defaults to the published R2 `/v1` base in
  production. `dev-fixtures.ts` is dynamically imported behind `import.meta.env.DEV`
  and is not emitted in the production build.
- `engine.ts` is the only module that imports `@duckdb/duckdb-wasm`. It is
  dynamically imported on the first Run, registers each Parquet object as an HTTP
  file with direct range reads, and is terminated on `pagehide`.
- `url-state.ts` stores gzip-compressed, base64url-encoded SQL in `?sql=`.
- `workbench.ts` owns the DOM, presets, exports, URL sync, and DuckDB CLI
  command. Result rows render up to 200 rows; exports capture up to 10,000.
