# og-gen/

Build-time social card generator. This package never runs at request time.

## Ownership

`wt/og-cards-release` owns `og-gen/`. Do not edit web pages, pipeline code, contracts, or root lockfiles.

## Runtime

- Node.js build script using `satori` for layout and `resvg` for PNG rasterization.
- No Cloudflare Worker, no runtime WASM, no server, and no browser automation.
- No network calls during generation. Fonts and assets are vendored in the repository.
- Generation runs as `pnpm --filter og-gen generate` in CI or locally, before the web build.

## Output

- Cards are exactly 1200x630 PNG.
- Write to `web/public/og/` with stable, slug-based filenames.
- Emit a manifest mapping card id to output path and `sha256`.
- Do not overwrite unrelated files in `web/public/og/`.
- Keep source text and data snapshots in the build metadata, not in pixel-only form.

## Determinism

- Same input fixtures produce byte-identical PNGs.
- No `Date.now()`, random IDs, locale-dependent formatting, or machine-specific font fallbacks.
- Sort collections before rendering. Use fixed number and date formatters.
- Pin the satori and resvg versions. Font files are checked in and loaded by path.
- Render text with embedded font data, not system fonts.

## Inputs

- Read fixtures from `contracts/fixtures/api/v1/` or built slices from `dist-data/`.
- Validate input against the frozen contract before rendering.
- A missing field is a build error, not a reason to render a placeholder card.
- Never fetch NSDL, AMFI, TradeStat, or any portal at generation time.

## Design and Compliance

- Keep text inside a safe margin. Assume the card is viewed at 300 px wide.
- Body text contrast must remain readable after downscaling.
- Show the ArthaGraph name, snapshot period, and license or source attribution on every card.
- Do not use NSE/BSE prices, OHLCV, bhavcopies, Nifty index values, or citizen PII.
- Follow `DESIGN.md` once it exists for palette and typography.

## Verification

```bash
pnpm --filter og-gen generate --input contracts/fixtures/api/v1 --out web/public/og
pnpm --filter og-gen test
pnpm exec biome check og-gen
```

Generate twice into separate directories and compare `sha256` hashes. Check PNG dimensions and inspect the smallest rendered size.

## Handoff

Report cards generated, input snapshot, output manifest hash, byte sizes, and the determinism check. Flag any card that needs a new fixture or slice instead of hardcoding values.
