set shell := ["bash", "-euo", "pipefail", "-c"]

max_asset_bytes := `uv run python -c "from config.platform import GUARDRAILS; print(GUARDRAILS.max_worker_asset_bytes)"`

# Show available recipes
default:
    @just --list

# Fast full verification gate (run before opening any PR)
check:
    @if [ -f pyproject.toml ]; then uv run ruff check . && uv run ruff format --check . && uv run ty check; fi
    @if [ -f scripts/check_invariants.py ]; then uv run python scripts/check_invariants.py; fi
    @if [ -f scripts/validate_registry.py ]; then uv run python scripts/validate_registry.py --strict; fi
    @if [ -f package.json ] && [ -d node_modules ]; then pnpm exec biome check .; fi
    @if [ -d .github/workflows ]; then find .github/workflows -maxdepth 1 -type f \( -name '*.yml' -o -name '*.yaml' \) -exec actionlint {} +; fi
    gitleaks dir --redact --no-banner .

# Auto-format Python & JS/TS/JSON
fmt:
    @if [ -f pyproject.toml ]; then uv run ruff check --fix . && uv run ruff format .; fi
    @if [ -f package.json ] && [ -d node_modules ]; then pnpm exec biome check --write .; fi

# Run all offline test suites (Python + Hypothesis + MCP)
test:
    @if [ -f pyproject.toml ]; then uv run pytest; fi
    @if [ -d mcp ]; then pnpm --filter mcp test; fi
    @if [ -f web/package.json ]; then pnpm --filter web test; fi

# Regenerate frozen JSON Schemas from Pydantic models
schemas:
    uv run python contracts/scripts/export_schemas.py

# Regenerate deterministic golden Parquet + JSON fixtures
fixtures:
    uv run python contracts/scripts/generate_golden_fixtures.py

# Verify frozen contracts, schemas, and fixtures
contracts:
    uv run pytest contracts/ -q && uv run python contracts/scripts/export_schemas.py

# Run deterministic local data build from fixtures (or pass snapshot date)
build snapshot="2026-11-30":
    uv run arthagraph build --from-fixtures --out-dir dist-data --snapshot {{snapshot}} --verify-checksums

# Stage downloaded raw_cache artifacts into the pipeline Bronze contract
stage-bronze snapshot="2026-11-30":
    uv run python scripts/stage_bronze.py --raw-dir raw_cache --out-dir raw_cache/bronze --registry-dir registry --snapshot {{snapshot}}

# Build Gold and slices from the staged live Bronze snapshot
build-live snapshot="2026-11-30":
    uv run arthagraph build --bronze-dir raw_cache/bronze --registry-dir registry --out-dir dist-data --snapshot {{snapshot}} --verify-checksums

# Generate static 1200x630 OG PNG cards from fixtures or built slices
og input="contracts/fixtures/api/v1" out="web/public/og":
    pnpm --filter og-gen generate --input {{input}} --out {{out}}

# Build static Astro consumer site and prove every OG image resolves
web-build:
    pnpm --filter web build
    @if [ -n "$(find web/dist -type f -size +{{max_asset_bytes}}c -print)" ]; then echo 'ERROR: web/dist has a file above the configured asset ceiling' >&2; find web/dist -type f -size +{{max_asset_bytes}}c >&2; exit 1; fi
    @if [ -n "$(find web/dist -type f -name '*.wasm' -print)" ]; then echo 'ERROR: web/dist must never contain a .wasm file' >&2; find web/dist -type f -name '*.wasm' >&2; exit 1; fi
    uv run python scripts/verify_og_coverage.py --dist-dir web/dist

# Run Impeccable zero-LLM design slop detector on web/src
slop:
    npx impeccable detect web/src/

# Model-check the TradeStat session and replay both past bugs
verify-model:
    uv run python scripts/verify_tradestat_session.py

# Polite single-request live probe across all 3 upstream govt portals
probe:
    uv run python -m adapters.nsdl_fpi.fetch --probe
    uv run python -m adapters.amfi_monthly.fetch --probe
    uv run python -m adapters.tradestat_meidb.fetch --probe