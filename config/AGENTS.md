# config/

Canonical, non-secret platform configuration. `config/platform.json` is the single source of
truth for public path prefixes, operational guardrails, and named deployment targets.

## Consumers

- Python: `config/platform.py` (stdlib only, safe before `uv sync`).
- TypeScript/ESM: `config/platform.mjs` (Node 22+; used by web build scripts and tests).
- Wrangler: `wrangler.jsonc` mirrors the production and staging worker names.
- CI: `.github/scripts/healthcheck.py` reads the freshness SLA and R2 warning line.
- Tests: `tests/test_platform_config.py` and `web/test/platform.test.ts`.

## Rules

- Keep the manifest free of secrets, account ids, and tokens.
- `local`, `staging`, and `production` stay present. Production is the default target.
- `PUBLIC_SITE_URL`, `R2_PUBLIC_URL`, and `CF_WORKER_NAME` override a target at runtime.
- Do not hand-edit values in two places. Add a key to the JSON and read it through a helper.
- `platform.mjs` uses `node:fs`; import it only from build scripts, config files, and tests,
  never from browser code.
- `max_worker_asset_bytes` is the Workers Static Assets per-file ceiling (24 MiB).
- `max_slice_gzip_bytes` is 25 KB; `max_search_index_gzip_bytes` is 150 KB;
  `freshness_sla_days` drives the production healthcheck.
