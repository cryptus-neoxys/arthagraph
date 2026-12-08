# og-gen/

Build-time social card and release-note generator. This package never runs at
request time.

## Ownership

`wt/og-cards-release` owns `og-gen/`. Do not edit web pages, pipeline code,
contracts, or root lockfiles.

## Runtime

- Node.js build scripts using `satori` for layout and `@resvg/resvg-js` for PNG
  rasterization.
- No Cloudflare Worker, no runtime WASM, no server, and no browser automation.
- No network calls during generation. Fonts are vendored in `fonts/` and loaded
  by path. Never fetch a font in CI.
- `pnpm --filter og-gen generate` builds the TypeScript and writes both the PNG
  cards and `RELEASE_NOTES.md` before the web build.

## Output

- Cards are exactly 1200x630 PNG. Standard cards live at
  `<out>/<type>/<id>.png`; the overview card is `<out>/default.png`.
  Types are `default`, `sector`, `divergence`, `entity`, and `hsn`.
- The default output is `web/public/og/`. The generator writes
  `manifest.json` with each card's path, byte count, dimensions, canonical id,
  source slice, license, and SHA-256.
- `RELEASE_NOTES.md` is written beside the cards by default. Override it with
  `--notes <file>`.
- `.og-cache.json` stores content hashes, not timestamps. Unchanged cards are
  skipped and the manifest stays byte-identical.
- Do not overwrite unrelated files in `web/public/og/`. The generator only
  writes its own type directories, manifest, cache, and notes file.

## Inputs

- Read compiled slices from `contracts/fixtures/api/v1/` or built `dist-data/`.
- Divergence input is read from `divergences/latest.json` when present, then
  `divergence/*.json`, then the `divergence` object embedded in a sector slice.
- Release notes read `manifest.json` or `releases/latest.json` and optionally
  `drift_report.json`.
- Validate the fields the renderer consumes before rendering. A missing required
  field is a build error, not a placeholder card.
- Never fetch NSDL, AMFI, TradeStat, or any portal at generation time.

## Design and compliance

- Palette: obsidian canvas, surface, hairline, primary/secondary ink, emerald
  inflow, rose outflow, amber taxonomy/unit warning, sky secondary series.
- Type: Inter for display and body, JetBrains Mono for ids, labels, axes, and
  numbers. Fonts are embedded from local `.ttf` files.
- Keep text inside the safe margin. The title, hero number, and chart must read
  at 300 px; supporting stats and legal text are secondary.
- Every card shows the canonical id, snapshot period, upstream authority,
  license, and `arthagraph.dev`.
- Do not use NSE/BSE prices, OHLCV, bhavcopies, Nifty index values, or citizen
  PII.
- `WL`/`ALL` world partner rows never become a top-partner callout.
- A null AMFI SIP value falls back to `AMFI MKT-WIDE EQ 12M`. Sector divergence cards
  label the shared domestic series `AMFI MKT-WIDE EQ` and never show an absorption
  ratio; only the `sec:total-market-equity` card shows `ABSORPTION`.
- Divergence card labels use `window_months` (`${window_months}M`), never a hardcoded
  six-month string.

## Verification

```bash
pnpm --filter og-gen generate --input contracts/fixtures/api/v1 --out web/public/og
pnpm --filter og-gen test
pnpm exec biome check og-gen
```

Generate twice into separate directories and compare `sha256` values. The test
suite also checks the PNG magic bytes, 1200x630 dimensions, and the 120 KB card
budget for every card.

## Handoff

Report cards generated, release-note hash, input snapshot, output manifest
hash, byte sizes, cache hit count, and the determinism check. Flag any card that
needs a new fixture or slice instead of hardcoding values.
