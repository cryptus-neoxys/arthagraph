# web/

Static Astro consumer site. `wt/web-core` owns this tree except the explore island.

## Ownership

- Own `web/` pages, layouts, components, styles, and public assets.
- Do not edit `web/src/pages/explore.astro` or `web/src/components/explore/`. Those belong to `wt/web-explore-wasm`.
- Do not edit `contracts/`, pipeline outputs, or root lockfiles.

## Rendering

- Astro output is static. No SSR adapter, no request-time server, no API routes that query a database.
- Ship zero client JavaScript by default. Add an island only when interaction requires it, and state why in the component.
- Use explicit hydration directives such as `client:visible` or `client:idle`. Avoid `client:load` unless the control is above the fold and required immediately.
- Prefer HTML, CSS, and small inline scripts over framework islands.
- No runtime calls to NSDL, AMFI, TradeStat, or any upstream portal. Data is prebuilt.

## Data

- Read prebuilt `/api/v1` JSON from `web/public/api/v1/` or import built slices at build time.
- The build-time loader lives in `src/lib/data.ts`. It resolves `PUBLIC_DATA_DIR` (default
  `../contracts/fixtures/api/v1`) and fails the build on a missing slice. `scripts/publish-data.mjs`
  copies the JSON tree to the gitignored `public/api/v1/` before dev and build, so browser islands
  and external consumers share the same static files. `PUBLIC_R2_BASE_URL` overrides the R2 origin
  used for Parquet, SQLite, diff, and checksum links. `PUBLIC_PARQUET_BASE_URL` overrides the
  `/v1` Parquet prefix used by `/explore`; the island derives partition URLs from
  `/api/v1/releases/latest.json`.
- Never query a live database and never start a database server.
- Never import DuckDB-WASM here. That is exclusive to the explore island.
- Treat missing slices as a build error, not as an empty state.
- Keep `license`, `source_url`, and `snapshot` visible on pages that render facts.
- Optional AMFI SIP/category fields and nullable entity CIN/LEI are read defensively; absent data
  is labelled “Not in this release” or “Not published”, never estimated.
- AMFI publishes one market-wide equity-MF series, not sector-level domestic flows. Sector
  slices repeat it as shared context; the UI labels it `AMFI Mkt-Wide Equity` and never claims
  it as a sector inflow. Only the `sec:total-market-equity` divergence card shows an absorption
  ratio. Divergence windows render `${window_months}-month` / `${window_months}M`, never a
  hardcoded six-month label.
- The HSN all-source price and China premium require complete quantities in a shared unit.
- `WL` and `ALL` partner rows are rendered as World Total and are never treated as a country.

## Implemented surface

- `/` — Cmd/Ctrl+K MiniSearch palette, total-market equity lead card plus sector divergence bento, freshness bar, source ledger.
- `/sector/[slug]/` — NSDL FPI vs AMFI flows, SIP-absent fund detail, mapped HSN8 realization.
- `/entity/isin/[isin]/` — mapped sector flows, linked HSN8 curves, evidence links, GitHub CTA.
- `/c/[slug]/`, `/entities/[isin]/`, `/sectors/[slug]/` — static canonical redirects.
- `/entity` canonical pages are driven by ISIN; legacy entity URLs remain valid.
- `/trade/hsn/[code]/` — value, volume, unit-price curves, taxonomy callout, China focus.
- `/releases/[date]/` and `/datasets/` — notes, checksums, R2 links, DuckDB/Python/curl snippets,
  schema.org Dataset JSON-LD.
- `/embed/[type]/[id]/` — chromeless iframe widget with mandatory live backlink and disclaimer.
- `/activity/` — optional monthly PPAC/DGCA preview. Reads a private local slice only via ARTHAGRAPH_ACTIVITY_PREVIEW_DIR, never PUBLIC_DATA_DIR. Astro production builds ignore the preview flag; use the local dev server on loopback. By default the route has no data; navigation and the datasets listing only advertise it when observations exist. Use synthetic fixtures or authorized data, never publish restricted source values without permission.
- `/sectors/`, `/trade/`, `/entities/`, `/releases/`, `/licenses/` — browse and provenance pages.

Islands:

- `SearchPalette.astro` — MiniSearch is dynamically imported on first use; the 6 KB index is
  prefetched during idle. No search dependency is in the initial page bundle.
- `Chart.astro` / `HsnRealizationChart.astro` — uPlot for financial series. Every chart ships a
  server-rendered data table; window/metric/partner state lives in the query string.
- `copy.ts` — one event-delegated clipboard handler for all share controls.

`web/scripts/render-headers.mjs` renders `dist/_headers` from `config/platform.json` during every
build, so the edge policy and the R2 origin cannot drift into a checked-in copy. It sets immutable
caching for `_astro/*`, stale-while-revalidate for HTML and JSON, CORS on `/api/v1/*`, and a
frame-friendly CSP plus `noindex` for `/embed/*`. Every rule that overrides the global `/*` CSP or
`Cache-Control` detaches it first with `!`; Cloudflare joins matching rules in file order, and
duplicate values intersect or keep the first `max-age`. `/explore` and `/explore/*`
allow `'wasm-unsafe-eval'` plus R2 and `extensions.duckdb.org`; consumer pages stay on
`script-src 'self'; connect-src 'self'`. The DuckDB worker is served from
`/explore/duckdb-browser-mvp.worker.js` so its own response CSP is scoped correctly.

The global policy also sets `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
`Referrer-Policy: strict-origin-when-cross-origin`, and a closed `Permissions-Policy`.
`/embed/*` detaches `X-Frame-Options` and expresses framing with CSP `frame-ancestors *`.

## Accessibility

- Target WCAG 2.2 AA.
- Use semantic landmarks, one `h1` per page, and logical heading order.
- Every interactive element is keyboard reachable with a visible focus style.
- Text contrast is at least 4.5:1 for body copy and 3:1 for large text.
- Tables use `caption`, `th scope`, and readable number formatting.
- Charts need a text summary or data table equivalent.
- Respect `prefers-reduced-motion`. No autoplaying motion.
- Images need alt text; decorative images use empty alt.

## Design

- Follow `DESIGN.md`. Do not invent a parallel token system.
- Use the `impeccable` skill for layout, hierarchy, and polish reviews.
- Keep typography and spacing on shared tokens. No one-off hex colors in components.
- Test at 320 px, 768 px, and desktop widths.

## Budgets

- No client JS on data reading pages.
- Keep each page's transferred JS small and justified by the island it ships.
- Optimize images and fonts. Do not ship unused font weights.
- Do not inline large JSON into HTML when a fetchable slice exists.

## Commands

```bash
pnpm install
pnpm --filter web dev
pnpm --filter web build
pnpm --filter web exec astro check
pnpm exec biome check web
```

## Handoff

Report pages changed, islands added with justification, accessibility checks, build output, and any slice the page expects. Flag missing or oversized slices to the pipeline owner rather than adding a fallback query.
