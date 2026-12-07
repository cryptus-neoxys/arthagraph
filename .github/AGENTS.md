# .github/

CI, release automation, issue forms, and bots. `wt/ci-oss-gravity` owns this directory.

## Workflows

Expected workflow families:

- `ci.yml`: lint, typecheck, tests, builds, actionlint, gitleaks.
- `data.yml`: deterministic fixture build and checksum verification.
- `deploy.yml`: Cloudflare Workers Static Assets and R2 publication.
- `release.yml`: tagged artifacts with checksums.
- `probe.yml`: manual-only single-request upstream health check.

Keep workflow names and job names stable. Other worktrees rely on them as branch protection checks.

## Permissions

- Default to `permissions: contents: read`.
- Grant write scopes per job, only when required. Never use `write-all`.
- Deploy jobs use a protected environment and the narrowest Cloudflare token.
- Do not expose repository secrets to forked pull requests.
- Avoid `pull_request_target` with checkout of untrusted code. If it is unavoidable, use no secrets and no write token in that job.

## Actions

- Pin third-party actions to a full commit SHA. First-party GitHub actions may use a major tag.
- Do not run `@main` or `@latest`.
- Set `timeout-minutes` on every job.
- Use `concurrency` to cancel superseded CI runs on branches, but never cancel a deploy mid-flight.
- Cache `uv` and the pnpm store. Install with `uv sync --frozen` and `pnpm install --frozen-lockfile`.

## Secrets

- Secrets come from GitHub Secrets or OIDC. Never inline them in YAML.
- Never echo secrets or pass them through `set -x`.
- Mask derived values with `::add-mask::` before use.
- Run gitleaks on the working tree. Do not upload raw environment dumps as artifacts.
- No live database credentials exist because no live database is part of the system.

## Data and Network

- CI builds from `contracts/fixtures/` and must pass offline.
- No Postgres, MySQL, Redis, or hosted DuckDB service containers.
- No live portal fetches on push or pull request.
- `probe.yml` is `workflow_dispatch` only, makes one polite request per portal, and never runs on a schedule.
- No NSE/BSE price, OHLCV, bhavcopy, Nifty index, IEPF, or citizen PII data in artifacts.

## Issue Forms and Bots

- Issue forms require a clear reproduction, expected behavior, and affected area.
- Never ask for tokens, `.env` contents, or personal data in an issue.
- Apply labels consistently: `adapter`, `data-quality`, `registry-mapping`, `upstream-drift`, `design`, `good first issue`.
- Dependency bots may update lockfiles, but never auto-merge changes under `contracts/`.
- Bot pull requests run the same CI gate as human pull requests.

## Verification

```bash
actionlint
just check
gitleaks dir --redact --no-banner .
```

## Handoff

Report workflows changed, permissions added, secrets referenced by name only, and the actionlint output. Flag any new cloud resource or deploy permission to the Step 0 owner before merging.
