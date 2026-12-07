# .github/

CI, release automation, issue forms, and bots. `wt/ci-oss-gravity` owns this directory.

## Workflows

- `ci.yml`: Ruff, format check, `ty`, strict registry validation, explicit full
  pytest (`contracts/ adapters/ tests/`), Biome, MCP tests and build, Astro build,
  Impeccable design detection, actionlint, and gitleaks.
- `pr-registry-preview.yml`: on pull requests touching `registry/**`, runs the
  strict validator and upserts one markdown comment summarizing added, edited,
  and removed sectors, entities, HSN mappings, and concordance rows.
- `ingest-and-publish.yml`: scheduled NSDL (2nd and 17th), AMFI (12th), and
  TradeStat (20th) ingest, plus `workflow_dispatch` and `repository_dispatch`.
  It restores the append-only raw archive from R2 before fetching, honours the
  planned source subset, runs `arthagraph build`, blocks on `drift_report.json`
  before production, generates OG cards and the Astro build, syncs slices and
  Parquet/SQLite/diffs to R2, publishes newly fetched raw artifacts back to R2
  without deleting history, deploys Workers Static Assets, mirrors Parquet to
  Hugging Face, and publishes a GitHub Release with `RELEASE_NOTES.md`. The
  publish artifact upload enables `include-hidden-files` so
  `web/dist/.assetsignore` survives, and the publish job restores that file and
  checks `web/dist/_headers` before Wrangler reads the assets directory.
- `issue-to-pr.yml`: turns a `registry-mapping` Issue Form submission into a
  draft YAML pull request under `registry/hsn_to_entity/drafts/`.
- `probe.yml`: manual-only single-request upstream health check. Never scheduled.

Keep workflow names and job names stable. Other worktrees rely on them as branch
protection checks.

## Permissions

- Default to `permissions: contents: read`.
- Grant write scopes per job, only when required. Never use `write-all`.
- Deploy jobs use the protected `production` environment and the narrowest
  Cloudflare token.
- Do not expose repository secrets to forked pull requests.
- Avoid `pull_request_target` with checkout of untrusted code. If it is
  unavoidable, use no secrets and no write token in that job.
- The issue bot checks out the default branch, never the issue body, and writes
  only under `registry/hsn_to_entity/drafts/`.

## Actions

- Pin third-party actions to a full commit SHA. First-party GitHub actions may
  use a major tag.
- Do not run `@main` or `@latest`.
- Set `timeout-minutes` on every job.
- Use `concurrency` to cancel superseded CI runs on branches, but never cancel a
  deploy mid-flight.
- Cache `uv` and the pnpm store. Install with `uv sync --frozen` and
  `pnpm install --frozen-lockfile`.

## Secrets

Secrets come from GitHub Secrets or OIDC. Never inline them in YAML.

- `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `CLOUDFLARE_ACCOUNT_ID` for R2.
- `CLOUDFLARE_API_TOKEN` for Wrangler.
- `HF_TOKEN` for the Hugging Face dataset mirror.
- `GITHUB_TOKEN` for the drift issue and release.

Never echo secrets or pass them through `set -x`. Mask derived values with
`::add-mask::` before use. Run gitleaks on the working tree. Do not upload raw
environment dumps as artifacts.

## Data and Network

- CI builds from `contracts/fixtures/` and must pass offline.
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
- `.github/scripts/check_drift.py`: opens or updates the `upstream-drift` issue and fails
  the ingest job before publication.
- `.github/scripts/release_notes.py`: deterministic fallback `RELEASE_NOTES.md` from the
  manifest. The ingest workflow prefers `og-gen generate:notes`, which adds the
  ranked outliers on top of checksums and reconciliation.
- `.github/scripts/issue_to_registry_draft.py`: Issue Form parser and draft YAML writer.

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
