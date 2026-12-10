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
- A frontend, OG, or header-only change does not need an ingest. Use section 5.

## 2. Responding to `upstream-drift` and `prod-incident`

### `upstream-drift`

`check_drift.py` blocks the ingest before publication only when a structural check or a gate
issue has `severity: "fail"`. Non-blocking warnings such as `NSDL_TOTAL_ROUNDING` are printed
and written to the run summary; they stay visible but do not stop publication. A blocking
report opens or updates one issue with this label. The issue closes automatically with a
recovery comment on the next run with zero blocking findings.

1. Open `dist-data/v1/releases/drift_report.json` from the failed run artifact.
2. Identify whether the change is a taxonomy revision, a unit change, a partner code change, or a
   reconciliation delta above 0.05 percent.
3. For a mapping problem, fix `registry/` through a reviewed pull request. For a genuine upstream
   revision, update the adapter with a test and note the effective month.
4. Rerun the ingest. The issue closes automatically once the drift report has no blocking failures.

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
4. The build renders `web/dist/_headers` from `config/platform.json`, so there is no checked-in CSP
   to edit. Update `scripts/r2-cors.json` if the allowed origins change.
5. Enable the Cloudflare proxy on the data hostname. Turn on managed WAF rules and one rate
   limiting rule for `/api/v1/*` and `/v1/*` within the free plan.
6. Turn off public access through `r2.dev` for the bucket.
7. Run **Production healthcheck** manually. Confirm a Parquet range request returns `206` with
   `PAR1` from the new origin, and that `/explore/` still loads DuckDB-WASM.
8. Keep the old origin configured in the previous release notes for one cache cycle, then remove
   it from documentation.

## 5. Web-only deploys

`deploy-web.yml` redeploys the static site without fetching any upstream portal. It runs on
pushes to `main` that touch `web/**`, `og-gen/**`, `contracts/**`, `config/platform.json`,
`wrangler.jsonc`, or the workflow itself. Run it by hand when you need to rebuild from the
current live release:

```bash
gh workflow run deploy-web.yml -r main
```

The deploy job uses repository variables `R2_BUCKET_NAME`, `R2_PUBLIC_URL`, `PUBLIC_SITE_URL`,
and `CF_WORKER_NAME`; only `R2_BUCKET_NAME` has no built-in default. It needs secrets
`R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `CLOUDFLARE_ACCOUNT_ID`, and
`CLOUDFLARE_API_TOKEN`. A missing value fails hydration with `<NAME> is not configured; live
slices cannot be hydrated`. `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` in that error map
to the `R2_*` secrets.

The job syncs the current `s3://$R2_BUCKET_NAME/api/v1` slices into `dist-data/api/v1`, fails
if `releases/latest.json` is absent, regenerates OG cards from that release, builds `web`, runs
`verify_og_coverage.py`, runs the web test suite (headers, assets, worker CSP), enforces the
per-file ceiling from `config/platform.json` (24 MiB today; requires `web/dist/_headers` and
`web/dist/.assetsignore`), rejects any `.wasm`, then deploys and smoke-tests `/` and
`/explore/`. It never runs an adapter, `just stage-bronze`, or a fixture build.

If a gate before `wrangler deploy` fails, nothing is deployed; fix the cause and rerun. The
smoke test runs after the deploy, so a smoke failure leaves the new version live: roll back
with section 3 or fix forward. The workflow only reads R2, so reruns are safe.

Same-repo pull requests publish a Worker Preview named `pr-<number>` under `arthagraph-web`
(`https://pr-<number>-arthagraph-web.<subdomain>.workers.dev`) and upsert one sticky comment.
Preview URLs are public; `X-Robots-Tag: noindex` only asks search engines not to index, and the
check covers `/`. The deploy passes `--ignore-base-config`, so `wrangler.jsonc` controls
Preview settings, not the dashboard's Preview Base configuration. Fork and Dependabot pull
requests skip the job because they cannot read R2 secrets. Previews persist after the PR
closes; delete one with:

```bash
pnpm exec wrangler preview delete --name pr-<number> --worker-name arthagraph-web
```

Worker Previews require the pinned Wrangler 4.135.0 or newer and a `workers.dev` Preview URL
for the Worker; the job fails before commenting when Cloudflare returns no URL.

Before the first PR preview run, create a `preview` environment and add preview-scoped
secrets there. Environment secrets override repository secrets. Use an R2 key with read-only
bucket access and a Cloudflare token limited to the `arthagraph-web` Worker. Any same-repo
branch author can run the workflow, so do not leave production write credentials at repository
scope for an untrusted contributor group.

The production run of `deploy-web.yml` and the `publish` job in `ingest-and-publish.yml` share
the `deploy-arthagraph-web` concurrency group: each waits for the other while running. PR
previews use `deploy-web-pr-<number>` and cancel superseded runs. A newer run can replace a
pending run; a running deploy is never canceled.

Cloudflare Dashboard Git Builds (Workers Builds) must remain disconnected. GitHub Actions is
the only deployer. A dashboard build runs without `PUBLIC_DATA_DIR`, so
`web/scripts/publish-data.mjs` falls back to `contracts/fixtures/api/v1` and replaces the live
Worker with fixture-backed data. R2 keeps the live release, so the site and the published data
disagree (split-brain). Verify under Workers & Pages -> arthagraph-web -> Settings -> Builds
that no repository is connected.
