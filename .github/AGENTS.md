# .github/

CI, release automation, issue forms, and bots. `wt/ci-oss-gravity` owns this directory.

## Workflows

- `ci.yml`: Ruff, format check, `ty`, strict registry validation, explicit full
  pytest (`contracts/ adapters/ pipeline/ tests/`), Biome, MCP tests and build, Astro build,
  Impeccable design detection, actionlint, and gitleaks.
- `pr-registry-preview.yml`: on pull requests touching `registry/**`, runs the
  strict validator and upserts one markdown comment summarizing added, edited,
  and removed sectors, entities, HSN mappings, and concordance rows.
- `deploy-web.yml`: path-filtered web deploy for `web/**`, `og-gen/**`,
  `contracts/**`, `config/platform.json`, `wrangler.jsonc`, and
  `.github/workflows/deploy-web.yml`. On `main` pushes and manual dispatch from
  `main` it syncs the live `s3://<bucket>/api/v1` slices into `dist-data/api/v1`, refuses to
  build when `releases/latest.json` is absent, generates OG cards, builds Astro,
  runs the OG/header/asset gates, deploys with `wrangler deploy`, and smoke-tests
  `/` and `/explore/`. Same-repo pull requests publish a Worker Preview with
  `wrangler preview` and upsert one sticky comment; fork and Dependabot PRs skip
  it. It never falls back to `contracts/fixtures`. Because it is path-filtered,
  do not add it as a required status check without an always-running companion.
- `ingest-and-publish.yml`: scheduled NSDL (2nd and 17th), AMFI (12th), and
  TradeStat (20th) ingest, plus `workflow_dispatch` and `repository_dispatch`.
  It restores the append-only raw archive from R2 before fetching, honours the
  planned source subset, runs `arthagraph build`, evaluates `drift_report.json`
  even after a failed build and blocks production only when a structural check
  or gate issue fails (warn-only rounding notes are logged and never block),
  generates OG cards and the Astro build, uploads `duckdb-mvp.wasm` with an
  explicit `aws s3 cp` so immutable headers are always refreshed, syncs slices
  and Parquet/SQLite/diffs to R2, publishes newly fetched raw artifacts back to R2
  without deleting history, deploys Workers Static Assets, mirrors Parquet to
  Hugging Face, and publishes a GitHub Release with `RELEASE_NOTES.md`. The
  publish artifact upload enables `include-hidden-files` so
  `web/dist/.assetsignore` survives, and the publish job restores that file and
  checks `web/dist/_headers` before Wrangler reads the assets directory. The
  `publish` job shares the `deploy-arthagraph-web` concurrency group with the
  production run of `deploy-web.yml`.
- `issue-to-pr.yml`: turns a `registry-mapping` Issue Form submission into a
  draft YAML pull request under `registry/hsn_to_entity/drafts/`. One global
  concurrency queue serializes mapping events, and the job stops with a polite
  comment when five `auto-registry-draft` PRs are already open.
- `probe.yml`: manual-only single-request upstream health check. Never scheduled.
- `healthcheck.yml`: every six hours and on manual dispatch, verifies the six
  production invariants (pages and explore CSP, fresh manifests, WASM headers,
  Parquet range bytes, OG card, R2 free-tier headroom) and keeps one
  deduplicated `prod-incident` issue.
- `rollback.yml`: manual dispatch. Verifies an immutable
  `v1/snapshots/<release_id>/manifest.json`, repoints both release pointers, and
  optionally runs `wrangler rollback`.
- `dependabot.yml`: weekly updates for `github-actions`, `npm`, and `uv`.

R2 publish order is part of the contract: data bodies, immutable snapshot
objects, WASM, and slices upload first; `/v1/releases/manifest.json` and
`/api/v1/releases/latest.json` flip strictly last.

Keep workflow names and job names stable. Other worktrees rely on them as branch
protection checks.

## Deployment ownership

GitHub Actions is the only deployer for `arthagraph-web`. Keep Cloudflare Dashboard
Git Builds (Workers Builds) disconnected. A dashboard build runs without
`PUBLIC_DATA_DIR`, so `web/scripts/publish-data.mjs` falls back to
`contracts/fixtures/api/v1` and replaces the live Worker with fixture-backed data.
R2 keeps the live release, so the site and the published data disagree (split-brain).

## Permissions

- Default to `permissions: contents: read`.
- Grant write scopes per job, only when required. Never use `write-all`.
- Production deploy jobs use the `production` environment; add protection rules
  there if production deploys need approval. PR previews use the `preview`
  environment. Put a read-only R2 key and a preview-only Cloudflare token in
  that environment so environment secrets override the repository's production
  write credentials.
- Do not expose repository secrets to forked or Dependabot pull requests.
- Avoid `pull_request_target` with checkout of untrusted code. If it is
  unavoidable, use no secrets and no write token in that job.
- The issue bot checks out the default branch, never the issue body, and writes
  only under `registry/hsn_to_entity/drafts/`.

## Actions

- Pin every third-party action to a full 40-character commit SHA with a
  `# vX.Y.Z` comment. First-party GitHub actions use the same full SHA plus a
  version comment so Dependabot can move both.
- Do not run `@main` or `@latest`.
- Set `timeout-minutes` on every job.
- Use `concurrency` to cancel superseded CI runs and PR previews on branches.
  Never cancel a production deploy or data publish mid-flight. The registry bot
  uses one non-cancelling queue.
- Cache `uv` and the pnpm store. Install with `uv sync --frozen` and
  `pnpm install --frozen-lockfile`.

## Secrets

Secrets come from GitHub Secrets or OIDC. Never inline them in YAML.

- `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `CLOUDFLARE_ACCOUNT_ID` for R2.
- `CLOUDFLARE_API_TOKEN` for Wrangler.
- `HF_TOKEN` for the Hugging Face dataset mirror.
- `GITHUB_TOKEN` for the drift issue and release.

Repository variables: `R2_BUCKET_NAME`, `R2_PUBLIC_URL`, `PUBLIC_SITE_URL`, and
`CF_WORKER_NAME`. `deploy-web.yml` fails hydration when `R2_BUCKET_NAME` is unset.

Never echo secrets or pass them through `set -x`. Mask derived values with
`::add-mask::` before use. Run gitleaks on the working tree. Do not upload raw
environment dumps as artifacts.

## Data and Network

- `ci.yml` builds from `contracts/fixtures/` and must pass offline.
- `deploy-web.yml` hydrates compiled slices from R2 and never contacts an upstream portal.
- No Postgres, MySQL, Redis, or hosted DuckDB service containers.
- No live portal fetches on push or pull request.
- `probe.yml` is `workflow_dispatch` only and makes one polite request per portal.
- No NSE/BSE price, OHLCV, bhavcopy, Nifty index, IEPF, or citizen PII data in
  artifacts.

## Issue Forms and Bots

- Issue forms require a clear reproduction, expected behavior, and affected area.
- Never ask for tokens, `.env` contents, or personal data in an issue.
- Apply labels consistently: `adapter`, `data-quality`, `registry-mapping`,
  `upstream-drift`, `design`, `good first issue`.
- `map-company-hsn.yml` is the zero-code mapping form for analysts.
- Dependency bots may update lockfiles, but never auto-merge changes under
  `contracts/`.
- Bot pull requests run the same CI gate as human pull requests.

## Helper scripts

- `.github/scripts/registry_preview.py`: deterministic PR comment renderer.
- `.github/scripts/check_drift.py`: fails the ingest job before publication only on
  structural `checks.*.status == "fail"` or gate issues with `severity: "fail"`.
  Non-blocking `severity: "warn"` issues such as `NSDL_TOTAL_ROUNDING` are printed
  and written to `$GITHUB_STEP_SUMMARY`. A clean run closes any open marker issue
  with a recovery comment. Tests live in `tests/test_check_drift.py`.
- `.github/scripts/release_notes.py`: deterministic fallback `RELEASE_NOTES.md` from the
  manifest. The ingest workflow prefers `og-gen generate:notes`, which adds the
  ranked outliers on top of checksums and reconciliation.
- `.github/scripts/issue_to_registry_draft.py`: Issue Form parser and draft YAML writer.
- `.github/scripts/healthcheck.py`: six production invariants plus the
  deduplicated `prod-incident` issue state machine. Tests live in
  `tests/test_healthcheck.py` and run offline with an injected fetcher.

## Verification

```bash
actionlint
just check
gitleaks dir --redact --no-banner .
```

## Handoff

Report workflows changed, permissions added, secrets referenced by name only,
and the actionlint output. Flag any new cloud resource or deploy permission to
the Step 0 owner before merging.
