# Local energy and aviation preview

This pilot supports comparing PPAC fuel consumption and DGCA scheduled domestic
air traffic by reporting month. It does not change the scheduled ingestion,
public API, or release contracts. The preview is not a publication channel.

## Stage reviewed source files offline

- **PPAC:** Archive the product-wise quantity response and keep the original
  request parameters. The response does not identify the fiscal year. See
  [the PPAC adapter](../adapters/ppac_fuel/README.md). PPAC's copyright policy
  requires prior permission for reproduction; do not commit, deploy, or
  redistribute this output.
- **DGCA:** Archive the original official report, then review a transcription
  using [the DGCA format](../adapters/dgca_aviation/README.md). Retain the report
  URL, vintage, checksum, page, and reviewer alongside the transcription. Do not
  substitute year-to-date figures or average carrier-level load factors.

Example, from the repository root (use your own archived paths and report URL):

```bash
preview_dir="$(mktemp -d)"
uv run python scripts/stage_activity_preview.py ppac raw_cache/ppac_qty.json \
  --fiscal-start-year 2025 > "$preview_dir/ppac.json"
uv run python scripts/stage_activity_preview.py dgca raw_cache/dgca_march.csv \
  --month 2026-03 --source-url "$DGCA_REPORT_URL" > "$preview_dir/dgca.json"
uv run arthagraph preview-activity --input "$preview_dir/ppac.json" \
  --input "$preview_dir/dgca.json" --snapshot 2026-12-19 --out-dir "$preview_dir"
ARTHAGRAPH_ACTIVITY_PREVIEW_DIR="$preview_dir" pnpm --filter web dev --host 127.0.0.1
```

Open the displayed local server URL at `/activity/`. Keep the server bound to
loopback, and keep the preview directory out of `PUBLIC_DATA_DIR`, production
release storage, and Git. The reporting month is not the snapshot date.
Fuel consumption and scheduled domestic air transport have different scopes;
the view does not produce an efficiency or causal estimate.
