---
name: arthagraph-data-hygiene
description: Non-negotiable data engineering, legal, and static-scale invariants for ArthaGraph. Always follow when editing adapters, registry, pipeline, web, og-gen, or mcp.
---

# ArthaGraph Invariants
1. **Zero Exchange Redistribution:** Never scrape, store, or redistribute NSE/BSE OHLCV prices, bhavcopies, or Nifty Index values. Zero citizen PII (no IEPF).
2. **TradeStat Guards:** Always strip `"India's Total Export/Import"` rows into `published_grand_totals` only. Never key joins on commodity descriptions—use `(hs_taxonomy, hsn_code, partner_iso2, period_month, flow_direction)`. Zero-pad `hsn_code` as 8-char strings. Version `itc_hs_2026` from `2026-04-01` onward and block YoY unit-price math across mismatched `unit_code`s.
3. **Strict Determinism:** Sort Parquet outputs by `(period_date, primary_id)` with ZSTD compression; no random UUIDs or wall-clock timestamps inside fact rows so identical Bronze inputs produce identical `sha256` Gold hashes.
4. **Static Zero-Bill Budgets:** Every compiled consumer JSON slice must be under 25 KB gzipped; `search-index.json` under 150 KB gzipped; **0 KB DuckDB-WASM** imported outside `web/src/pages/explore.astro` and `web/src/components/explore/`.
5. **Licensing Segregation:** Tag TradeStat rows `GODL-India`; tag NSDL/AMFI rows `Upstream-Attributed-NonCommercial-Research`; keep `registry/` strictly human-verified (`validate_registry.py --strict` rejects `ai_draft_needs_human_review`).