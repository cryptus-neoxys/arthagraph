# scripts/

Repository bootstrap and registry tooling. These scripts are run by humans, CI, and fresh worktrees.

## Ownership

Bootstrap files are Step 0-owned and shared by every worktree. `wt/registry-rosetta` owns registry tooling such as `ai_draft_pr.py`. Do not edit adapters, pipeline, web, contracts, or root lockfiles. Changes to `scripts/bootstrap_infra.sh` affect every worktree, so keep them backward compatible.

## Bootstrap

- `scripts/bootstrap_infra.sh` defaults to `--local-only`. Cloud resources are provisioned only with an explicit `--cloud-only` or `--all`.
- Support `--dry-run` for every mutating cloud action. Print the command without executing it.
- Support `--force` only for regenerating local config files. Never force-delete remote resources.
- The script is idempotent. Check for an existing repo, bucket, dataset, label, or issue before creating it.
- Do not seed duplicate issues. Compare titles before creating.
- Keep the local install path macOS and Linux friendly. Do not assume Homebrew everywhere.

## Secrets

- Never hardcode tokens. Read them from `.env` or the environment.
- Never echo secret values, not even partially. Do not pass tokens as command-line arguments where process lists can see them.
- Pipe secrets to `gh secret set` through stdin.
- Never commit `.env`, `.env.*` (except `.env.example`), or generated credential files.
- `scripts/setup-worktree.sh` may symlink the main checkout's `.env` into a worktree. It must never copy, print, or commit it.
- Gitleaks runs in pre-commit and CI. Do not add allowlists for real credentials.

## Registry Tooling

- `stage_bronze.py` bridges downloaded adapter raw artifacts into the pipeline's
  Bronze Parquet contract. It aggregates every snapshot at or before the
  requested cutoff, keeps one artifact per period, and resolves duplicate fact
  keys deterministically in favour of the freshest provenance. It is offline and
  never calls a portal.
- `backfill_raw.py` is the operator-facing historical fetch CLI. It walks the
  last `--months` complete calendar months (plus the current month for NSDL),
  or only the explicit `--months-list YYYY-MM,YYYY-MM,...` completed months
  when a strategic comparator extract is needed, reuses each adapter's rate
  limiter and checkpoint, skips files already present in `raw_cache/<source>/`,
  prints `[month i/M]` for TradeStat, and never runs source fetches in parallel.
  `--months-list` takes precedence over `--months`, sorts and de-duplicates
  months, and applies to NSDL, AMFI, and TradeStat selection.
  `--dry-run` makes no network calls and writes nothing. `--sync-r2` uploads
  each selected source to `s3://$R2_BUCKET_NAME/raw/<source>` with the R2
  checksum environment and never passes `--delete`; raw history stays
  append-only. TradeStat and explicit-list AMFI runs sync after every completed
  month, and NSDL syncs when its source finishes, so a later failure never
  strands finished months locally. The final sweep is idempotent. Unit tests in
  `tests/test_backfill_raw.py` are offline.
- `verify_og_coverage.py` checks every emitted `og:image` against `web/dist/og/`.
- `check_invariants.py` is the named-fix gate for mistakes already shipped. It runs in
  `just check`, CI, and pre-commit. Each rule prints the remedy. The replay fixtures in
  `tests/fixtures/regressions/invariants/` come from the commits that fixed the original bug.
  Do not weaken a rule; fix the code or add a new rule with its own replay fixture.
- `restore_static_assets.py` reattaches `.assetsignore` after the publish artifact download and
  fails when the generated `_headers` is missing. The publish workflow calls it instead of
  duplicating the file checks inline.
- `validate_registry.py --strict` is the gate. It rejects `ai_draft_needs_human_review` and malformed ISIN, HSN, sector, or evidence fields.
- Do not add a bypass flag, environment escape, or silent downgrade to the validator.
- Validation errors must name the file, row, and field.
- Keep the validator deterministic and offline. No network lookups during validation.

## Shell Standards

- Use `#!/usr/bin/env bash` and `set -euo pipefail`.
- Quote variables. Prefer arrays over string splitting.
- Run `bash -n script.sh` before handoff. Run `shellcheck` when installed.
- Do not pipe remote content into a shell. Download, inspect, then execute.
- Do not run destructive commands outside a declared build or temp directory.
- No live database servers, no long-running daemons, and no scheduled portal crawls.
- Live portal probes stay single-request and manual.

## Commands

```bash
bash -n scripts/bootstrap_infra.sh
bash -n scripts/setup-worktree.sh
uv run python scripts/validate_registry.py --strict
uv run ruff check scripts
uv run ty check
```

## Handoff

Report the script changed, flags added, dry-run output, idempotency check, and validation output. Call out any behavior that changes a fresh worktree setup or a cloud resource.
