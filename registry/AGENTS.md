# registry/

Human-curated mapping layer. Every row here is a claim about the real world and needs evidence.

## Ownership

`wt/registry-rosetta` owns this directory. Do not edit adapters, pipeline, contracts, or web files from this worktree.

Key files:

- `registry/entities_nifty500.csv`: entity master with ISIN, LEI, Wikidata QID, sector key.
- `registry/sectors.yaml`: canonical sectors and historical aliases.
- `registry/hsn_to_entity/*.yaml`: HSN to listed-entity exposure maps.
- `registry/hsn_concordance.csv`: ITC-HS splits, merges, and unit changes.

## Human Verification

- Only human-verified mappings are accepted. `ai_draft_needs_human_review` is rejected by `uv run python scripts/validate_registry.py --strict`.
- Never remove or weaken the strict check to land a row.
- An AI-drafted candidate stays out of the registry until a named human reviews the source and sets the verified status.
- AI drafts live under `registry/hsn_to_entity/drafts/` and must never overwrite a verified file. The drafter refuses to write outside that directory.
- Record reviewer identity and review date in the row metadata where the schema provides fields.

## Evidence

- Every mapping needs a public evidence URL and a page or table reference. Annual report PDFs, exchange filings, and official company disclosures are preferred.
- No dead links, no search-result URLs, and no paywalled sources without an accessible mirror.
- Evidence must support the exact HSN, ISIN, and exposure role claimed. A generic company description is not evidence.
- Keep the source title and access date alongside the URL.

## ISIN Rules

- ISIN is 12 uppercase characters and must pass the ISIN check digit.
- One active ISIN per listed entity. Do not reuse a delisted or merged ISIN.
- Cross-check against NSDL, GLEIF, or the company's exchange filing before adding.
- Store LEI and Wikidata QID only after verification against the authoritative registry.

## HSN Rules

- `hsn_code` is a zero-padded 8-character string. `541` becomes `00000541`; never trim or pad inconsistently.
- Use `itc_hs_2026` for periods from `2026-04-01`.
- Map to the most specific published 8-digit code. Do not invent subheadings.
- When a code splits, add concordance rows for every successor and mark the effective date.
- Do not compare unit prices across different `unit_code` values. Record the unit in the mapping and concordance.

## Sector Rules

- Canonical sector keys use `sec:<slug>`. There are 26 canonical keys; do not add a 27th without Step 0 owner approval. `sec:sovereign`, `sec:forest-materials`, and `sec:diversified` are distinct NSDL 2026 buckets and are never folded into a neighbouring sector.
- Historical NSDL sector renames map deterministically to a canonical key. Put aliases in `registry/sectors.yaml`.
- Never guess a sector from a company name. Use the official classification or a cited filing.

## Scope

No NSE/BSE price data, no citizen PII, no scraped content without a license tag. Registry data is human-reviewed metadata, not a market-data feed.

## Commands

```bash
uv run python scripts/validate_registry.py --strict
uv run pytest
uv run ruff check scripts
uv run ty check
```

`--strict` is the gate and stays offline. `--check-urls` is an explicit opt-in
network reachability check; its certificate warnings do not replace a human
evidence review.

## Handoff

Report rows added or changed, evidence URLs, reviewer, and validation output. List unresolved candidates separately. Do not mix draft rows into a verified change.
