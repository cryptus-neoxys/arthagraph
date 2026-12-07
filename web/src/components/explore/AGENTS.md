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
- The MVP WASM binary is larger than the 24 MiB Workers Static Assets cap. It is
  served from the pinned R2 `/wasm/duckdb-mvp.wasm`. The worker JS is copied to
  `web/dist/explore/duckdb-browser-mvp.worker.js` so `/explore/*` governs its
  response CSP. Do not re-enable the EH bundle or upload WASM into `web/dist`.
- A dedicated worker enforces the CSP of its own script response, not the parent
  document's policy. `engine.ts` must load the worker from
  `/explore/duckdb-browser-mvp.worker.js`; never use a Vite `?url` import that
  emits it under `/_astro/`, where the strict global CSP applies.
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
find web/dist -name '*.wasm'   # must print nothing
find web/dist -type f -size +24M   # must print nothing
```

The search must return no DuckDB-WASM import outside the allowed files. Test range
requests in a browser with the network panel and confirm `206 Partial Content`
responses.

## Handoff

Report the Parquet files queried, columns projected, range request behavior, bundle size added, fallback behavior, and the isolation check output. Flag any query that needs a new slice or index to the pipeline owner.

## Implementation

- `presets.ts` holds the five one-click SQL presets. World totals use
  `partner_iso2 = 'WL'`; China slices use `'CN'`.
- `sources.ts` resolves `PUBLIC_PARQUET_BASE_URL` (default R2 `/v1`),
  fetches `/api/v1/releases/latest.json`, and derives the manifest-listed
  `fact_*/year=YYYY/data.parquet` objects. `dev-fixtures.ts` is dynamically
  imported behind `import.meta.env.DEV` and is not emitted in production.
- `engine.ts` is the only module that imports `@duckdb/duckdb-wasm`. It registers
  every yearly Parquet object as an HTTP file with direct range reads, unions
  them into the logical `fact_trade_hsn`, `fact_institutional_flows`, and
  `meta_provenance` views, and terminates on `pagehide`. The WASM binary is
  resolved at runtime from `DUCKDB_MVP_WASM_URL`: R2 in production, or the
  dev-only `/wasm/duckdb-mvp.wasm` route when no `PUBLIC_DUCKDB_WASM_BASE_URL`
  override is set. The worker URL is the stable same-origin
  `/explore/duckdb-browser-mvp.worker.js`. Never import the binary or worker with
  `?url`; Vite would emit a 39 MiB wasm copy or a worker under `web/dist/_astro/`.
- `vite-duckdb-wasm-dev.mjs` is the dev-only Vite middleware that streams the
  pinned MVP binary and worker from `node_modules`, including range requests for
  the binary. `web/astro.config.mjs` registers it and copies the worker plus
  `.assetsignore` into `web/dist/` after the build. `web/public/.assetsignore`
  blocks `**/*.wasm` from static-asset upload as defense-in-depth; the publish
  workflow restores that dotfile into the downloaded artifact before
  `wrangler deploy`. `just web-build`, CI, and the publish workflow fail if any
  `.wasm` file or any file above 24 MiB reaches `web/dist/`.
- `sources.ts` fetches `/api/v1/releases/latest.json`, then tries
  `/v1/snapshots/<release_id>/manifest.json` on the R2 origin. When that
  immutable snapshot exists, Parquet URLs come from the snapshot prefix so an
  in-flight range read survives a concurrent publish. It falls back to the
  stable `/v1/fact_*` mirror when the snapshot is absent.
- `url-state.ts` stores gzip-compressed, base64url-encoded SQL in `?sql=`.
- `workbench.ts` owns the DOM, presets, exports, URL sync, and DuckDB CLI
  command. Result rows render up to 200 rows; exports capture up to 10,000.
