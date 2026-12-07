# @arthagraph/og-gen

Build-time generator for ArthaGraph's 1200x630 Open Graph cards and release notes. It runs once before the web build, never at request time.

```bash
pnpm --filter @arthagraph/og-gen generate \
  --input contracts/fixtures/api/v1 \
  --out web/public/og
```

`generate` builds the TypeScript, renders every card, writes `manifest.json`, and writes `RELEASE_NOTES.md` next to the cards. Use `generate:og` or `generate:notes` to run one half.

## Output

| Path | Contents |
| --- | --- |
| `<out>/default.png` | Branded overview card for top-level pages |
| `<out>/sector/<slug>.png` | Sector flow card |
| `<out>/divergence/<slug>.png` | FPI vs domestic divergence card |
| `<out>/entity/<isin>.png` | Entity trade card |
| `<out>/hsn/<code>.png` | HSN trade card |
| `<out>/manifest.json` | Card paths, canonical ids, SHA-256 checksums, byte sizes |
| `<out>/.og-cache.json` | Content-hash render cache |
| `<out>/RELEASE_NOTES.md` | Release note, checksum table, warnings, and copy-ready thread |

Every PNG is exactly 1200x630 and must stay under 120 KB. The manifest is sorted and contains no wall-clock value.

## Inputs

- `sectors/*.json`, `entities/*.json`, and `hsn/*.json` from the compiled contract slices.
- `divergences/latest.json` when present. The loader also accepts `divergence/*.json` or the `divergence` object embedded in a sector slice.
- `manifest.json` or `releases/latest.json` for the release note.
- `drift_report.json` is optional. When present, its revision flags and warnings override the slice defaults.

The loader checks required contract fields before rendering. A missing required field fails the build. Optional AMFI SIP fields fall back to the equity or sectoral net label when null. Partner code `WL` and `ALL` are never used as the top partner.

## Fonts

Inter and JetBrains Mono are vendored in `fonts/` under the SIL Open Font License 1.1. The generator reads them from disk, hashes the bytes into the cache signature, and never fetches a font over the network. See `fonts/README.md` for sources and hashes.

## Design

The cards use the Obsidian Terminal palette shared with `web/`:

- canvas `#09090B`, card surface `#111114`, hairline `#27272A`
- primary ink `#F4F4F5`, secondary ink `#A1A1AA`
- emerald `#10B981` for inflow and positive values
- rose `#F43F5E` for outflow and negative values
- amber `#F59E0B` for taxonomy and unit alerts
- sky `#38BDF8` for accent and secondary series

Inter carries the title and hero metric. JetBrains Mono carries canonical ids, labels, chart axes, dates, and data values. Each card has a canonical id pill, one hero metric with a delta pill, up to three supporting stats, one chart, and a footer with source, exact date, license tags, and the `arthagraph.dev` wordmark.

## Cache

A card is skipped when its slice model, palette, font bytes, and renderer version still hash to the same value and the existing PNG matches its cached SHA-256. `--force` re-renders everything. The cache file is sorted and contains no timestamps.

## Verification

```bash
pnpm --filter @arthagraph/og-gen test
pnpm exec biome check og-gen
just check
just og
```

The tests generate every card twice, check PNG magic bytes and the exact 1200x630 size, verify the 120 KB budget, compare byte-identical output across clean directories, exercise the cache, check nullable SIP and world-partner handling, and validate release-note Markdown, checksums, revision flags, warnings, and X post lengths.
