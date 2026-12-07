# Operations runbook

One page for data backfills, incident response, rollback, and the custom-domain cutover.
All commands run from the repository root unless stated otherwise.

## 1. Backfill execution

The scheduled `Ingest and publish` workflow handles the normal NSDL, AMFI, and TradeStat cadence.
Use a manual dispatch when a release was missed or a portal corrected a file.

```bash
gh workflow run ingest-and-publish.yml \
  -f sources=all \
  -f snapshot=2026-11-30 \
  -f publish=false
```

`publish=false` runs fetch, Bronze staging, Gold build, drift checks, OG cards, and the Astro
build without touching R2, the Worker, Hugging Face, or GitHub Releases. Inspect the
`arthagraph-publish` artifact before re-running with `publish=true`.

- `sources` accepts `all`, `nsdl_fpi`, `amfi_monthly`, `tradestat_meidb`, or a comma-separated
  subset. The first ingest into an empty R2 raw archive must use `all`.
- `snapshot` must be `YYYY-MM-DD` and becomes the release id date.
- Local equivalents are `just stage-bronze`, `just build-live`, and `just build`.
- The publish job writes a summary table with row counts, reconciliation deltas, OG card count,
  R2 size, and the deployed URL.
- Never lower a gate to force a backfill through. Fix the registry or the adapter and rerun.

## 2. Responding to `upstream-drift` and `prod-incident`

### `upstream-drift`

`check_drift.py` opens or updates one issue with this label and stops the ingest before
publication. The release is not live.

1. Open `dist-data/v1/releases/drift_report.json` from the failed run artifact.
2. Identify whether the change is a taxonomy revision, a unit change, a partner code change, or a
   reconciliation delta above 0.05 percent.
3. For a mapping problem, fix `registry/` through a reviewed pull request. For a genuine upstream
   revision, update the adapter with a test and note the effective month.
4. Rerun the ingest. Close the issue once the drift report is clean.

### `prod-incident`

The `Production healthcheck` workflow runs every six hours and keeps exactly one open
`prod-incident` issue. The issue table names each failing invariant.

Reproduce by hand:

```bash
curl -sI "$PUBLIC_SITE_URL/explore/" | grep -i content-security-policy
curl -s "$PUBLIC_SITE_URL/api/v1/releases/latest.json" | jq .snapshot_date
curl -sI "$R2_PUBLIC_URL/wasm/duckdb-mvp.wasm"
curl -s -r 0-3 "$R2_PUBLIC_URL/v1/fact_trade_hsn/year=2026/data.parquet" | xxd
```

Common causes: a Worker deploy that dropped the `/explore/` CSP rule, a manifest pointer that
moved before its objects uploaded, a stale release beyond 21 days, or a missing OG card. Redeploy,
repoint with `rollback.yml`, or rerun the ingest. The issue closes automatically on a fully green
run.

## 3. 30-second rollback

Run **Actions → Rollback release → Run workflow**.

- `release_id`: `rel-YYYY-MM-DD-xxxxxxxx`, from the release manifest.
- `rollback_worker`: leave true to roll the Worker back to its previous deployment.

The job verifies `v1/snapshots/<release_id>/manifest.json` exists and belongs to that release,
repoints `/v1/releases/manifest.json` and `/api/v1/releases/latest.json` with short cache TTLs,
then runs `wrangler rollback`. Cloudflare may serve a cached pointer for up to 60 seconds.

Verify:

```bash
curl -fsS "$R2_PUBLIC_URL/api/v1/releases/latest.json" | jq -r .release_id
curl -fsS "$R2_PUBLIC_URL/v1/releases/manifest.json" | jq -r .release_id
```

## 4. Custom-domain cutover checklist

Do this once, during a quiet window. The r2.dev origin stays available until every check passes.

1. In Cloudflare, add a Custom Domain to the R2 bucket, for example `data.arthagraph.dev`, and wait
   for the certificate to become active.
2. Set the repository variables `R2_PUBLIC_URL` to the new origin and `PUBLIC_SITE_URL` to the site
   origin. Set `CF_WORKER_NAME` if the Worker name changes.
3. Update `config/platform.json` (`environments.staging.r2_base_url` and
   `environments.production.r2_base_url`), the default in `mcp/src/config.ts`, and the
   production fallback in `web/src/components/explore/config.ts`.
4. Update the R2 origins in `web/public/_headers` (`connect-src` for `/explore` and the worker) and
   `scripts/r2-cors.json` if the allowed origins change.
5. Enable the Cloudflare proxy on the data hostname. Turn on managed WAF rules and one rate
   limiting rule for `/api/v1/*` and `/v1/*` within the free plan.
6. Turn off public access through `r2.dev` for the bucket.
7. Run **Production healthcheck** manually. Confirm a Parquet range request returns `206` with
   `PAR1` from the new origin, and that `/explore/` still loads DuckDB-WASM.
8. Keep the old origin configured in the previous release notes for one cache cycle, then remove
   it from documentation.
