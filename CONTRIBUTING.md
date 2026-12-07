# Contributing to ArthaGraph

Two tracks, both reviewable in under 15 minutes. Pick the one that matches the
work you want to do.

Before either track, read [AGENTS.md](AGENTS.md). It lists the data invariants,
the worktree ownership map, and the commands that must pass. Do not edit
`contracts/` or root lockfiles without approval from the Step 0 owner.

## Track 1: YAML analysts (15 minutes)

You do not need to write code. You need a public source and the exact eight-digit
ITC-HS code for one company.

### 1. Find the evidence

Use an annual report, an exchange filing, or an official product disclosure.
The source must name both the product and the company's role: manufacturer,
exporter, importer, import-competing, user industry, or proxy. A generic company
description is not evidence. Search-result pages, paywalled mirrors, and guessed
subheadings are rejected.

Record the URL, the page or table, and a short quote or paraphrase that a
reviewer can check.

### 2. Open the structured form

[Map a company to an HSN code](https://github.com/cryptus-neoxys/arthagraph/issues/new?template=map-company-hsn.yml)

Fill every required field:

| Field | What to enter |
| --- | --- |
| Company legal name | The name on the filing |
| ISIN | 12 characters, already present in `registry/entities_nifty500.csv` |
| NSE symbol | Optional |
| HSN code | Up to eight digits; leading zeros matter |
| HS taxonomy | `itc_hs_2026` for periods from 2026-04-01, otherwise `itc_hs_2022` |
| Exposure role | One of the six registry roles |
| Confidence tier | `high` only when the source names the product and role directly |
| Evidence URL | Public https page or PDF |
| Evidence note | Page reference plus the sentence or table that supports the claim |

### 3. Let the bot open a draft

The `registry-mapping` label triggers `.github/workflows/issue-to-pr.yml`. The
bot resolves the ISIN, checks for a duplicate mapping, and opens a draft pull
request under `registry/hsn_to_entity/drafts/`. If the ISIN is not in the entity
master, the bot comments on the issue instead of opening a PR. Add and verify the
entity first.

The draft is marked `ai_draft_needs_human_review`. Strict CI rejects that status
on purpose.

### 4. Review the draft

Open the evidence URL yourself. Confirm four things:

1. The eight-digit code is the most specific published code.
2. The exposure role matches what the source says.
3. The taxonomy edition matches the period.
4. The evidence note points to the right page or table.

Then either move the row into an existing verified mapping file or keep it in the
new file, and change both review fields:

```yaml
review_status: human_verified
reviewer: your-name
review_date: "2026-12-07"
```

### 5. Run the gate locally

```bash
uv sync
uv run python scripts/validate_registry.py --strict
uv run pytest contracts/ adapters/ tests/
just check
```

Never weaken the strict validator to land a row. If a source cannot be verified,
leave the row out and explain why on the issue.

## Track 2: Adapter engineers (15 minutes)

Adapters turn one official portal into typed records. They never invent values
and never make live requests in tests.

### 1. Set up

```bash
uv sync
uv run pytest contracts/ adapters/ tests/
uv run ruff check .
uv run ty check
```

Read the `AGENTS.md` inside the adapter directory you plan to touch. The adapter
worktrees are `adapters/nsdl_fpi`, `adapters/amfi_monthly`, and
`adapters/tradestat_meidb`.

### 2. Probe once, politely

Live probes are manual and single-request:

```bash
uv run python -m adapters.nsdl_fpi.fetch --probe
```

No crawlers, loops, retry storms, or scheduled probes. Tests use committed
fixtures and must pass offline. Store no tokens, cookies, or portal session data
in fixtures or logs.

### 3. Keep the contracts

- `hsn_code` is a zero-padded eight-character string.
- TradeStat row key is `(hs_taxonomy, hsn_code, partner_iso2, period_month, flow_direction)`.
- Use `itc_hs_2026` for periods on or after 2026-04-01.
- Strip India total rows into `published_grand_totals`.
- Block YoY comparisons across mismatched `unit_code` values.
- Facts contain no wall-clock timestamps or random identifiers.

If a source needs a new field, stop. Change the Pydantic model first, regenerate
schemas and fixtures, update the TypeScript mirror, and update every consumer in
the same change. Do not add a private shape in an adapter or in `mcp/`.

### 4. Add tests with the fixture

Unit tests belong next to the adapter and run without network access. Cover the
published header variants, empty or malformed rows, taxonomy boundaries, and the
reconciliation totals. Then run the full gate:

```bash
uv run pytest contracts/ adapters/ tests/
uv run ruff check .
uv run ruff format --check .
uv run ty check
just check
```

### 5. Open the pull request

Use the `adapter` label. State the source URL, the fetch date, the row counts,
the fixture hashes, and the commands you ran. Flag any taxonomy, unit, or
reconciliation anomaly instead of normalizing it away.

## The shared gate

Every pull request runs the same checks in `.github/workflows/ci.yml`:

```bash
uv run ruff check .
uv run ruff format --check .
uv run ty check
uv run python scripts/validate_registry.py --strict
uv run pytest contracts/ adapters/ tests/
pnpm exec biome check .
pnpm --filter mcp test && pnpm --filter mcp build
pnpm --filter web build
npx --yes impeccable detect --github web/src/
actionlint
gitleaks dir --redact --no-banner .
```

## Licensing and attribution

Code is Apache-2.0. Registry data is ODbL-1.0. TradeStat rows carry
`GODL-India`. NSDL and AMFI rows carry
`Upstream-Attributed-NonCommercial-Research`. Keep the source URL and license tag
with any new fixture or slice. Do not add NSE/BSE prices, index levels, bhavcopy
data, IEPF records, or citizen PII.

## Questions

Open a discussion or an issue with the `good first issue` or `registry-mapping`
label. For a suspected secret leak, do not open a public issue. Report it to the
maintainers and rotate the credential.
