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
- Never query a live database and never start a database server.
- Never import DuckDB-WASM here. That is exclusive to the explore island.
- Treat missing slices as a build error, not as an empty state.
- Keep `license`, `source_url`, and `snapshot` visible on pages that render facts.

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

- Follow `DESIGN.md` once it exists. Do not invent a parallel token system.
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
