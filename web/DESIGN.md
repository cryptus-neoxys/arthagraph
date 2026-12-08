# ArthaGraph web design system

**World:** Obsidian Terminal. Crisp, ultra-dense financial telemetry. The surface
is a dark ledger, not a dashboard marketing page. No gradients, glass, or
decorative glow; hierarchy comes from hairlines, tabular figures, and scale.

This file is the shared source of truth for `web/` and for `og-gen/` cards.

## Palette

| Token | Hex | Use |
| --- | --- | --- |
| `bg` | `#09090B` | Page ground |
| `surface` | `#111114` | Panels, tables, widgets |
| `line` | `#27272A` | Hairline borders, grid rules |
| `ink` | `#F4F4F5` | Primary text and figures |
| `muted` | `#A1A1AA` | Secondary text and metadata |
| `inflow` | `#10B981` | Positive / domestic inflow / exports |
| `outflow` | `#F43F5E` | Negative / FPI outflow / imports |
| `warn` | `#F59E0B` | Taxonomy or unit drift, China focus |
| `accent` | `#38BDF8` | Primary accent, links, focus, FPI |

No component defines a one-off hex value. Use the CSS custom properties emitted
by Tailwind's `@theme` block in `src/styles/global.css`.

## Typography

- UI and prose: **Inter Variable**, falling back to the system sans stack.
- Every financial figure, ISIN, HSN8, date, unit, and code sample:
  **JetBrains Mono Variable** with `font-variant-numeric: tabular-nums`.
- Body 14–15 px. Labels 10 px uppercase, `letter-spacing: 0.08em`.
- Headings use tight tracking (`-0.025em` to `-0.035em`) and balanced wrapping.
- Tables stay at 11 px mono so a full month × partner matrix fits on one line
  where possible.

## Surface rules

- One border, no shadow. Panels are `surface` with a 1 px `line` border and a
  4 px radius. Nested cards are avoided; use a rule and a label instead.
- The page is a single column with an 82 rem ceiling. Data pages can run dense.
- Use a full-width hairline to start a section, with its label and scope aligned
  on the same baseline.
- Selected rows and taxonomy callouts use a tint, never a one-sided stripe.
- Status is a square-ish chip or a 6 px dot; there are no pills unless the
  control is genuinely a small switch.

## Components

- `SiteHeader`: wordmark, section nav, snapshot date, Cmd/Ctrl+K trigger.
  Mobile nav wraps to a full-width scroll row under the wordmark.
- `SearchPalette`: native `<dialog>` with a combobox listbox. MiniSearch is
  fetched on idle and the library is imported only on first use.
- `Stat`: a `dt`/`dd` pair inside a `dl`, top hairline, mono value.
- `DivergenceCard`: data-first bento cell. The window-length bar strip is SVG; the
  monthly table is a native `<details>`. Sector cards label the domestic series
  `AMFI Mkt-Wide Equity`; only the total-market card shows an absorption ratio.
- `Chart`: uPlot canvas plus metric/window controls and a server-rendered data
  table. Window and metric state live in `?window=` and `?metric=`.
- `DataTable`: `<caption>`, `<th scope>`, mono figures, right-aligned numerics.
  Row headers keep their original case; only column headers are uppercase.
- `Provenance` footer: source links, license tag, provenance count, and a
  non-endorsement statement. Dynamic per page.
- `Embed`: chromeless widget at 420 px target height, mandatory backlink text
  “Live Govt Data via ArthaGraph · Source: …” and the non-endorsement line.

## Motion and states

- One authored moment: the command palette opens with a 160 ms exponential
  ease-out. There are no page-load sequences.
- Hover, focus, active, disabled, empty, missing-SIP, and chart-error states are
  part of the system. A missing optional series renders “Not in this release”
  in muted text; it is never estimated.
- Respect `prefers-reduced-motion: reduce`.

## Accessibility floor

- WCAG 2.2 AA contrast; the muted ink is tested on both `bg` and `surface`.
- One `h1` per page, logical `h2`/`h3` order, skip link, semantic landmarks.
- Every chart has a server-rendered table equivalent. Every wide table gets a
  keyboard-focusable scroll region when it overflows.
- Focus is always a 2 px `accent` ring with offset.
- No autoplaying motion. Charts render their resting state immediately.
- Embed pages are `noindex` and allowed to frame via a scoped CSP rule.

## Data truth in the interface

- `WL` and `ALL` always display as **World Total**, never as a country.
- CIN is nullable. Show “Not published” and state why; never infer one.
- SIP and fund-category series are optional. Show Equity/Hybrid/Sectoral cells
  with em dashes when absent, and say the series is not in the release.
- Unit changes split the volume and price series; never connect KGM to NOS.
- Taxonomy boundaries get an amber callout and a chart marker at the effective
  month. Year-on-year values across the boundary are labelled `n/c` or blocked.
- Zero-baseline charts are used for flows, values, and volumes. Unit-price
  charts use an automatic padded scale.
