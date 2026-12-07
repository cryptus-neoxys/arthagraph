#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# ArthaGraph Modular Infrastructure & Local Hygiene Bootstrap
# Defaults to --local-only. Safe & idempotent to re-run.
# ==============================================================================

GH_OWNER="${GH_OWNER:-cryptus-neoxys}"
GH_REPO_NAME="${GH_REPO_NAME:-arthagraph}"
GH_REPO="${GH_OWNER}/${GH_REPO_NAME}"

CF_R2_BUCKET="${CF_R2_BUCKET:-arthagraph-data}"
CF_R2_PUBLIC_URL="${CF_R2_PUBLIC_URL:-https://pub-0330868ba7d241258cc9e2e95fd51fab.r2.dev}"
CF_WORKER_NAME="${CF_WORKER_NAME:-arthagraph-web}"
CF_R2_LOCATION="${CF_R2_LOCATION:-apac}"

HF_NAMESPACE="${HF_NAMESPACE:-cryptus-neoxys}"
HF_DATASET_NAME="${HF_DATASET_NAME:-arthagraph-india}"

MODE="local"
DRY_RUN=false
FORCE_FILES=false
SKIP_ISSUES=false

usage() {
  cat <<'EOF'
Usage: ./scripts/bootstrap_infra.sh [OPTIONS]

Modes (default: --local-only):
  --local-only    Install missing CLIs, write local hygiene/T3/skill files, wire lefthook.
  --cloud-only    Provision GitHub repo/labels/secrets/issues, Cloudflare R2, and HF dataset.
  --all           Run both --local-only and --cloud-only in sequence.

Modifiers:
  --skip-issues   Skip seeding the 15 starter GitHub issues during cloud provisioning.
  --force         Overwrite existing generated config files (t3.json, justfile, lefthook.yml, etc.).
  --dry-run       Print mutating cloud/install commands without executing them.
  -h, --help      Show this help message.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --local-only)  MODE="local"; shift ;;
    --cloud-only)  MODE="cloud"; shift ;;
    --all)         MODE="all"; shift ;;
    --skip-issues) SKIP_ISSUES=true; shift ;;
    --force)       FORCE_FILES=true; shift ;;
    --dry-run)     DRY_RUN=true; shift ;;
    -h|--help)     usage; exit 0 ;;
    *) echo "Unknown flag: $1" >&2; usage; exit 1 ;;
  esac
done

# Ensure uv tool binaries (like `hf`) and Homebrew are on PATH in this session
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

log()  { printf '\033[1;34m[arthagraph]\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m[ok]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[warn]\033[0m %s\n' "$*" >&2; }
err()  { printf '\033[1;31m[err]\033[0m %s\n' "$*" >&2; }

run_cmd() {
  if $DRY_RUN; then
    printf '\033[0;36m[dry-run]\033[0m %s\n' "$*"
  else
    "$@"
  fi
}

write_file() {
  local target="$1"
  local content="$2"
  mkdir -p "$(dirname "$target")"
  if [[ -f "$target" ]] && ! $FORCE_FILES; then
    log "Keeping existing $target (pass --force to overwrite)"
    return 0
  fi
  if $DRY_RUN; then
    printf '\033[0;36m[dry-run]\033[0m write %s\n' "$target"
  else
    printf '%s' "$content" > "$target"
    ok "Wrote $target"
  fi
}

ensure_gitignore_entries() {
  local gitignore=".gitignore"
  touch "$gitignore"
  local entries=(
    "# --- ArthaGraph Hygiene & Secrets ---"
    ".env"
    ".env.*"
    "!.env.example"
    ".venv/"
    "node_modules/"
    "dist/"
    "dist-data/"
    "raw_cache/"
    ".astro/"
    ".wrangler/"
    "*.pyc"
    "__pycache__/"
    ".pytest_cache/"
    ".ruff_cache/"
    "# Explicitly keep Agent Skills & T3 config tracked for zero-friction worktrees:"
    "!.agents/"
    "!.agents/skills/"
    "!.opencode/"
    "!.opencode/skills/"
    "!t3.json"
  )
  for line in "${entries[@]}"; do
    if ! grep -Fxq "$line" "$gitignore"; then
      if ! $DRY_RUN; then
        printf '%s\n' "$line" >> "$gitignore"
      fi
    fi
  done
  ok "Verified .gitignore (secrets excluded; .agents/skills & .opencode/skills explicitly tracked)"
}

# ==============================================================================
# PHASE A: LOCAL SETUP (--local-only / --all)
# ==============================================================================

install_missing_local_tools() {
  log "Checking prerequisite CLIs (git, gh, uv, pnpm)..."
  for req in git gh uv pnpm; do
    if ! command -v "$req" >/dev/null 2>&1; then
      err "Required tool '$req' is missing. Install it first and re-run."
      exit 1
    fi
  done

  local brew_missing=()
  for tool in just lefthook gitleaks actionlint; do
    if ! command -v "$tool" >/dev/null 2>&1; then
      brew_missing+=("$tool")
    fi
  done

  if [[ ${#brew_missing[@]} -gt 0 ]]; then
    if command -v brew >/dev/null 2>&1; then
      log "Installing missing tools via Homebrew: ${brew_missing[*]}"
      run_cmd brew install "${brew_missing[@]}"
    else
      err "Homebrew not found. Please install manually: ${brew_missing[*]}"
      exit 1
    fi
  else
    ok "just, lefthook, gitleaks, actionlint already installed"
  fi

  # Keep this range identical to .github/workflows/ingest-and-publish.yml so a
  # local mirror and CI resolve the same major Hugging Face CLI contract.
  log "Installing Hugging Face CLI ('hf') via uv tool (huggingface_hub>=1,<2)..."
  run_cmd uv tool install --force "huggingface_hub>=1,<2"

  if ! command -v wrangler >/dev/null 2>&1; then
    log "Installing Cloudflare Wrangler v4 globally via pnpm..."
    if ! run_cmd pnpm add -g wrangler; then
      warn "pnpm global bin may not be configured; falling back to npm install -g wrangler"
      run_cmd npm install -g wrangler
    fi
  else
    ok "wrangler already installed ($(wrangler --version 2>/dev/null || echo ok))"
  fi
}

generate_local_workspace_files() {
  log "Generating local skills, T3 Code worktree automation, and hygiene configs..."

  # 1. Bespoke ArthaGraph Domain Invariants Skill
  write_file ".opencode/skills/arthagraph-data-hygiene/SKILL.md" "$(cat <<'EOF'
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
EOF
)"

  # 2. T3 Code Checked-In Project Config (t3.json)
  # Uses plain `bash scripts/setup-worktree.sh` so zsh/bash/fish/nushell never choke on variable syntax.
  write_file "t3.json" "$(cat <<'EOF'
{
  "$schema": "https://t3.codes/schema/t3.json",
  "defaultThreadEnvMode": "worktree",
  "scripts": [
    {
      "name": "Setup Worktree",
      "command": "bash scripts/setup-worktree.sh",
      "icon": "configure",
      "runOnWorktreeCreate": true,
      "async": false
    },
    {
      "name": "Verify (just check)",
      "command": "just check",
      "icon": "test"
    },
    {
      "name": "Web Dev",
      "command": "pnpm --filter web dev",
      "icon": "play",
      "stopOnSettle": true
    }
  ]
}
EOF
)"

  # 3. Fast APFS-Friendly Worktree Setup Script (invoked automatically by T3 Code)
  write_file "scripts/setup-worktree.sh" "$(cat <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

# Runs inside each fresh T3 Code Git worktree.
# Symlinks root .env (never copied into git) and hydrates Python + JS deps from local caches in ~3s.

export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

MAIN_ROOT="${T3CODE_PROJECT_ROOT:-$(git rev-parse --path-format=absolute --git-common-dir | sed 's|/\.git$||')}"
WT_ROOT="${T3CODE_WORKTREE_PATH:-$(pwd)}"

echo "[worktree-setup] Main root: $MAIN_ROOT"
echo "[worktree-setup] Worktree:  $WT_ROOT"

if [[ -f "$MAIN_ROOT/.env" && ! -e "$WT_ROOT/.env" ]]; then
  ln -s "$MAIN_ROOT/.env" "$WT_ROOT/.env"
  echo "[worktree-setup] Symlinked .env from main checkout"
fi

# Hydrate Python workspace if Step 0 pyproject.toml exists
if [[ -f "$WT_ROOT/pyproject.toml" ]]; then
  if [[ -f "$WT_ROOT/uv.lock" ]]; then
    uv sync --frozen --offline 2>/dev/null || uv sync --frozen || uv sync
  else
    uv sync
  fi
fi

# Hydrate JS/TS workspace if Step 0 package.json exists
if [[ -f "$WT_ROOT/package.json" ]]; then
  pnpm install --prefer-offline --frozen-lockfile 2>/dev/null || pnpm install --prefer-offline
fi

echo "[worktree-setup] Ready."
EOF
)"
  if ! $DRY_RUN; then chmod +x scripts/setup-worktree.sh; fi

  # 4. Lefthook Parallel Pre-Commit Hooks (gracefully skips folders until Step 0 creates them)
  write_file "lefthook.yml" "$(cat <<'EOF'
pre-commit:
  parallel: true
  commands:
    gitleaks:
      run: gitleaks protect --staged --redact --no-banner
    ruff-check:
      glob: "*.py"
      run: |
        if [ -f pyproject.toml ]; then uv run ruff check {staged_files}; fi
    ruff-format:
      glob: "*.py"
      run: |
        if [ -f pyproject.toml ]; then uv run ruff format --check {staged_files}; fi
    ty-check:
      glob: "*.py"
      run: |
        if [ -f pyproject.toml ]; then uv run ty check; fi
    biome-check:
      glob: "*.{ts,tsx,js,mjs,json,jsonc,css}"
      run: |
        if [ -f package.json ] && [ -d node_modules ]; then pnpm exec biome check --no-errors-on-unmatched {staged_files}; fi
    registry-validate:
      glob: "registry/**/*.{yaml,yml,csv}"
      run: |
        if [ -f scripts/validate_registry.py ]; then uv run python scripts/validate_registry.py --strict; fi
    actionlint:
      glob: ".github/workflows/*.{yml,yaml}"
      run: actionlint {staged_files}
EOF
)"

  # 5. Root Justfile (uniform 1-word commands for human + OpenCode across every worktree)
  write_file "justfile" "$(cat <<'EOF'
set shell := ["bash", "-euo", "pipefail", "-c"]

# Show available recipes
default:
    @just --list

# Fast full verification gate (run before opening any PR)
check:
    @if [ -f pyproject.toml ]; then uv run ruff check . && uv run ruff format --check . && uv run ty check; fi
    @if [ -f scripts/validate_registry.py ]; then uv run python scripts/validate_registry.py --strict; fi
    @if [ -f package.json ] && [ -d node_modules ]; then pnpm exec biome check .; fi
    @if [ -d .github/workflows ]; then actionlint; fi
    gitleaks dir --redact --no-banner .

# Auto-format Python & JS/TS/JSON
fmt:
    @if [ -f pyproject.toml ]; then uv run ruff check --fix . && uv run ruff format .; fi
    @if [ -f package.json ] && [ -d node_modules ]; then pnpm exec biome check --write .; fi

# Run all offline test suites (Python + Hypothesis + MCP)
test:
    @if [ -f pyproject.toml ]; then uv run pytest; fi
    @if [ -d mcp ]; then pnpm --filter mcp test; fi

# Run deterministic local data build from fixtures (or pass snapshot date)
build snapshot="2026-11-30":
    uv run arthagraph build --from-fixtures --out-dir dist-data --snapshot {{snapshot}} --verify-checksums

# Generate static 1200x630 OG PNG cards from fixtures or built slices
og input="contracts/fixtures/api/v1" out="web/public/og":
    pnpm --filter og-gen generate --input {{input}} --out {{out}}

# Build static Astro consumer site
web-build:
    pnpm --filter web build

# Run Impeccable zero-LLM design slop detector on web/src
slop:
    npx impeccable detect web/src/

# Polite single-request live probe across all 3 upstream govt portals
probe:
    uv run python -m adapters.nsdl_fpi.fetch --probe
    uv run python -m adapters.amfi_monthly.fetch --probe
    uv run python -m adapters.tradestat_meidb.fetch --probe
EOF
)"

  # 6. Gitleaks Custom Secret Guardrails
  write_file ".gitleaks.toml" "$(cat <<'EOF'
title = "ArthaGraph Gitleaks Config"

[extend]
useDefault = true

[[rules]]
id = "google-ai-studio-key"
description = "Google AI Studio / Gemini API Key"
regex = '''AIza[0-9A-Za-z\-_]{35}'''
tags = ["key", "gemini"]

[[rules]]
id = "huggingface-token"
description = "Hugging Face User/Fine-Grained Access Token"
regex = '''hf_[A-Za-z0-9]{30,}'''
tags = ["key", "huggingface"]

[allowlist]
description = "Allow placeholder strings in docs and .env.example"
paths = [
  '''\.env\.example$''',
  '''contracts/fixtures/.*''',
]
EOF
)"

  # 7. Environment Variable Template (.env.example)
  write_file ".env.example" "$(cat <<'EOF'
# Copy to .env (gitignored; automatically symlinked into every T3 Code worktree).
# Never commit .env!

# 1. Cloudflare Scoped API Token (Workers Scripts:Edit + Workers R2 Storage:Edit + Account Settings:Read)
CLOUDFLARE_API_TOKEN=
# Optional: auto-discovered from CLOUDFLARE_API_TOKEN if blank
CLOUDFLARE_ACCOUNT_ID=

# 2. Cloudflare R2 S3-Compatible API Keys (for rclone / DuckDB / S3 uploads in CI)
R2_ACCESS_KEY_ID=
R2_SECRET_ACCESS_KEY=
# Public R2 origin (GitHub Actions variable R2_PUBLIC_URL; not a secret)
R2_PUBLIC_URL=https://pub-0330868ba7d241258cc9e2e95fd51fab.r2.dev

# 3. Hugging Face Fine-Grained Write Token (https://huggingface.co/settings/tokens)
HF_TOKEN=

# 4. Google AI Studio Key ($60 credits — OFFLINE batch registry drafting ONLY, never live traffic)
GEMINI_API_KEY=
EOF
)"

  # 8. Wrangler v4 Exact R2 CORS Policy (enables DuckDB-WASM HTTP Range Requests from browsers)
  write_file "scripts/r2-cors.json" "$(cat <<'EOF'
{
  "rules": [
    {
      "allowed": {
        "origins": ["*"],
        "methods": ["GET", "HEAD"],
        "headers": ["range", "if-match", "if-none-match", "content-type"]
      },
      "exposeHeaders": ["etag", "content-length", "content-range", "accept-ranges"],
      "maxAgeSeconds": 86400
    }
  ]
}
EOF
)"

  ensure_gitignore_entries

  # Install Git hooks (shared across main + all linked T3 Code worktrees automatically)
  if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    run_cmd lefthook install
    ok "Installed lefthook Git hooks (automatically shared with all T3 Code worktrees)"
  else
    warn "Not inside a git repo yet. Run 'git init && lefthook install' once initialized."
  fi

  # Verify installed skills are visible and NOT gitignored
  local skill_count=0
  for dir in .agents/skills .opencode/skills; do
    if [[ -d "$dir" ]]; then
      local found
      found=$(find "$dir" -maxdepth 2 -name "SKILL.md" | wc -l | tr -d ' ')
      skill_count=$((skill_count + found))
      if git rev-parse --is-inside-work-tree >/dev/null 2>&1 && git check-ignore -q "$dir" 2>/dev/null; then
        warn "$dir is currently matched by a gitignore rule — check .gitignore before committing!"
      fi
    fi
  done
  ok "Detected ${skill_count} SKILL.md files ready to commit for zero-friction worktrees"
}

# ==============================================================================
# PHASE B: CLOUD PROVISIONING (--cloud-only / --all)
# ==============================================================================

load_env() {
  if [[ -f ".env" ]]; then
    log "Loading secrets from .env..."
    set -a
    # shellcheck disable=SC1091
    source .env
    set +a
  else
    warn "No .env file found. Copy .env.example to .env and fill your Cloudflare/HF/Gemini tokens."
  fi
}

discover_cloudflare_account_id() {
  if [[ -n "${CLOUDFLARE_ACCOUNT_ID:-}" ]]; then
    return 0
  fi
  if [[ -z "${CLOUDFLARE_API_TOKEN:-}" ]]; then
    return 1
  fi
  log "Auto-discovering CLOUDFLARE_ACCOUNT_ID via Cloudflare API..."
  local resp acct_id
  resp=$(curl -fsS -H "Authorization: Bearer ${CLOUDFLARE_API_TOKEN}" \
    "https://api.cloudflare.com/client/v4/accounts?per_page=1" 2>/dev/null || true)
  acct_id=$(printf '%s' "$resp" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["result"][0]["id"] if d.get("result") else "")' 2>/dev/null || true)
  if [[ -n "$acct_id" ]]; then
    export CLOUDFLARE_ACCOUNT_ID="$acct_id"
    ok "Discovered CLOUDFLARE_ACCOUNT_ID=${CLOUDFLARE_ACCOUNT_ID}"
    return 0
  fi
  warn "Could not auto-discover CLOUDFLARE_ACCOUNT_ID (token may lack Account Settings:Read). Add CLOUDFLARE_ACCOUNT_ID to .env."
  return 1
}

provision_cloudflare() {
  if [[ -z "${CLOUDFLARE_API_TOKEN:-}" ]]; then
    warn "CLOUDFLARE_API_TOKEN not set in .env — skipping Cloudflare R2 provisioning."
    return 0
  fi

  discover_cloudflare_account_id || true

  log "Provisioning Cloudflare R2 bucket '${CF_R2_BUCKET}' (location hint: ${CF_R2_LOCATION})..."
  if ! $DRY_RUN && wrangler r2 bucket list 2>/dev/null | grep -Fq "name: ${CF_R2_BUCKET}"; then
    ok "R2 bucket '${CF_R2_BUCKET}' already exists"
  else
    run_cmd wrangler r2 bucket create "${CF_R2_BUCKET}" --location "${CF_R2_LOCATION}" || true
  fi

  if [[ -f "scripts/r2-cors.json" ]]; then
    log "Applying DuckDB-WASM HTTP Range-Request CORS policy to '${CF_R2_BUCKET}'..."
    run_cmd wrangler r2 bucket cors set "${CF_R2_BUCKET}" --file scripts/r2-cors.json --force
  else
    warn "scripts/r2-cors.json missing; run --local-only first."
  fi

  log "Enabling public r2.dev development URL for Phase 0/1 testing..."
  run_cmd wrangler r2 bucket dev-url enable "${CF_R2_BUCKET}" --force || true
  if ! $DRY_RUN; then
    wrangler r2 bucket dev-url get "${CF_R2_BUCKET}" || true
  fi
  ok "Cloudflare R2 ready (Worker '${CF_WORKER_NAME}' will be created on first 'wrangler deploy')"
}

provision_huggingface() {
  if [[ -n "${HF_TOKEN:-}" ]]; then
    if ! $DRY_RUN; then
      hf auth login --token "${HF_TOKEN}" >/dev/null 2>&1 || true
    fi
  fi

  local hf_user=""
  hf_user=$(hf auth whoami 2>/dev/null | head -n 1 | awk '{print $NF}' || true)
  if [[ -z "$hf_user" || "$hf_user" == *"Not logged in"* ]]; then
    warn "Hugging Face CLI not authenticated (HF_TOKEN missing). Create a write token at https://huggingface.co/settings/tokens, add HF_TOKEN to .env, and re-run --cloud-only."
    return 0
  fi

  local target_ns="${HF_NAMESPACE:-$hf_user}"
  local hf_repo="${target_ns}/${HF_DATASET_NAME}"
  log "Creating public Hugging Face dataset repo '${hf_repo}'..."
  run_cmd hf repos create "${hf_repo}" --type dataset --exist-ok
  ok "Hugging Face dataset ready: https://huggingface.co/datasets/${hf_repo}"
}

provision_github() {
  if ! gh auth status >/dev/null 2>&1; then
    err "GitHub CLI not authenticated. Run 'gh auth login' first."
    exit 1
  fi

  log "Ensuring GitHub repository '${GH_REPO}' exists..."
  if gh repo view "${GH_REPO}" >/dev/null 2>&1; then
    ok "GitHub repo '${GH_REPO}' already exists"
  else
    run_cmd gh repo create "${GH_REPO}" --public \
      --description "Open Indian Capital-Flow & Real-Trade Telemetry Engine (NSDL FPI + AMFI + MoCI TradeStat)" \
      --source=. --remote=origin
  fi

  log "Setting repository topics..."
  run_cmd gh repo edit "${GH_REPO}" \
    --add-topic india --add-topic open-data --add-topic duckdb \
    --add-topic parquet --add-topic astro --add-topic mcp \
    --add-topic tradestat --add-topic nsdl --add-topic amfi

  log "Creating standardized OSS labels..."
  local labels=(
    "good first issue|7057ff|Ideal 15-minute contribution for analysts or devs"
    "registry-mapping|0e8a16|Rosetta Stone ISIN/HSN/Sector YAML mapping"
    "upstream-drift|d93f0b|Automated alert: govt portal schema, sector, or HS code changed"
    "adapter|1d76db|Upstream government data ingestion adapter"
    "data-quality|fbca04|Reconciliation, unit-price, or provenance verification"
    "design|f9d0c4|Consumer UI, uPlot charts, or 1200x630 OG cards"
  )
  for entry in "${labels[@]}"; do
    IFS='|' read -r name color desc <<< "$entry"
    run_cmd gh label create "$name" --repo "${GH_REPO}" --color "$color" --description "$desc" --force
  done

  log "Syncing non-empty .env secrets to GitHub Actions..."
  local secret_keys=(
    CLOUDFLARE_API_TOKEN
    CLOUDFLARE_ACCOUNT_ID
    R2_ACCESS_KEY_ID
    R2_SECRET_ACCESS_KEY
    HF_TOKEN
    GEMINI_API_KEY
  )
  for key in "${secret_keys[@]}"; do
    local val="${!key:-}"
    if [[ -n "$val" ]]; then
      if $DRY_RUN; then
        printf '\033[0;36m[dry-run]\033[0m gh secret set %s --repo %s\n' "$key" "${GH_REPO}"
      else
        printf '%s' "$val" | gh secret set "$key" --repo "${GH_REPO}"
        ok "Set GitHub secret: $key"
      fi
    else
      warn "Skipping empty secret: $key (fill in .env and re-run --cloud-only later)"
    fi
  done

  if ! $DRY_RUN; then
    gh variable set R2_BUCKET_NAME --repo "${GH_REPO}" --body "${CF_R2_BUCKET}"
    gh variable set R2_PUBLIC_URL --repo "${GH_REPO}" --body "${CF_R2_PUBLIC_URL}"
    gh variable set CF_WORKER_NAME --repo "${GH_REPO}" --body "${CF_WORKER_NAME}"
    gh variable set HF_DATASET_REPO --repo "${GH_REPO}" --body "${HF_NAMESPACE}/${HF_DATASET_NAME}"
  fi

  if ! $SKIP_ISSUES; then
    seed_starter_issues
  fi
}

seed_starter_issues() {
  log "Seeding 15 starter issues idempotently..."
  local existing_titles=""
  if ! $DRY_RUN; then
    existing_titles=$(gh issue list --repo "${GH_REPO}" --state all --limit 200 --json title --jq '.[].title' || true)
  fi

  local issues=(
    "[Mapping] Map top 10 listed Agrochemical & Fluorochemical exporters for HS Chapter 29 & 38|good first issue,registry-mapping|Add verified 8-digit ITC-HS mappings in registry/hsn_to_entity/chemicals.yaml with FY25/FY26 Annual Report page URLs and explicit exposure_role."
    "[Mapping] Map top 10 listed Pharma API & CDMO companies for HS Chapter 29 & 30|good first issue,registry-mapping|Map active pharmaceutical ingredient 8-digit HSN codes to Nifty 500 Pharma ISINs in registry/hsn_to_entity/pharma.yaml with evidence citations."
    "[Mapping] Map Specialty Chemical import-competing stocks exposed to China dumping|good first issue,registry-mapping|Identify 8-digit HSN codes where China accounts for >40% of Indian import volume and link domestic manufacturers with exposure_role: import_competing."
    "[Mapping] Map listed Steel & Aluminium producers to HS Chapters 72 & 76|good first issue,registry-mapping|Add ISIN-to-HSN mappings for flat/long steel and primary aluminium products with Annual Report citations."
    "[Mapping] Map listed Auto Ancillary & Tyre makers to HS Chapter 40 & 87|good first issue,registry-mapping|Link natural rubber/tyre and auto-component 8-digit HSN codes to listed OEM suppliers."
    "[Mapping] Map listed Textile & Apparel exporters to HS Chapters 52, 61 & 62|good first issue,registry-mapping|Map cotton yarn and ready-made garment HSN8 codes to listed Indian exporters."
    "[Mapping] Map listed Solar & Electronics EMS assemblers to HS Chapter 85|good first issue,registry-mapping|Map solar cells/modules (8541) and PCB/mobile sub-assemblies to listed Indian EMS companies."
    "[Mapping] Add LEI (GLEIF) and Wikidata QIDs for first 100 Nifty 500 entities|good first issue,registry-mapping|Enrich registry/entities_nifty500.csv with verified GLEIF LEI codes and Wikidata QIDs so entity permalinks link cleanly to global open graphs."
    "[Data Quality] Audit ITC-HS 2022 -> April 2026 code splits and unit changes in Chapter 29|good first issue,data-quality|Populate registry/hsn_concordance.csv for Chemicals codes reallocated or changed from KGM to NOS starting April 2026."
    "[Data Quality] Verify NSDL historical sector renames (2018-2026) in registry/sectors.yaml|good first issue,data-quality|Ensure older NSDL fortnightly sector labels map deterministically to the 23 canonical sec:<slug> keys."
    "[Design] Add FPI Outflow vs. Domestic SIP Absorption 6-month divergence card layout|good first issue,design|Create a high-contrast 1200x630 Satori OG card variant in og-gen/ highlighting sectors where AMFI inflows offset NSDL FPI selling."
    "[Design] Add 1-click Copy CSV and Copy Markdown Table button on /trade/hsn/[code]|good first issue,design|Allow journalists and Substack writers to paste monthly partner-country unit-price tables cleanly with automatic GODL-India attribution."
    "[Adapter] Add DGCA monthly domestic aviation traffic adapter (Phase 2 prep)|adapter|Implement adapters/dgca_aviation/ following AdapterProtocol using official monthly DGCA passenger load factor PDFs/Excels."
    "[Adapter] Add IRDAI monthly general & life insurer premium adapter (Phase 2 prep)|adapter|Implement adapters/irdai_monthly/ emitting monthly new business premium facts mapped to listed insurers."
    "[Adapter] Add PPAC monthly petroleum product consumption adapter (Phase 2 prep)|adapter|Implement adapters/ppac_fuel/ parsing monthly petrol, diesel, ATF, and LPG consumption Excel releases."
  )

  for item in "${issues[@]}"; do
    IFS='|' read -r title lbls body <<< "$item"
    if [[ -n "$existing_titles" ]] && printf '%s\n' "$existing_titles" | grep -Fxq "$title"; then
      continue
    fi
    run_cmd gh issue create --repo "${GH_REPO}" --title "$title" --label "$lbls" --body "$body" >/dev/null
  done
  ok "Starter issues verified/seeded on ${GH_REPO}"
}

# ==============================================================================
# EXECUTION DISPATCH
# ==============================================================================

case "$MODE" in
  local)
    install_missing_local_tools
    generate_local_workspace_files
    ok "Local setup complete. Next: review .env.example -> .env, commit skills/hygiene files, then run Step 0."
    ;;
  cloud)
    load_env
    provision_cloudflare
    provision_huggingface
    provision_github
    ok "Cloud provisioning complete for ${GH_REPO}, R2:${CF_R2_BUCKET}, HF:${HF_NAMESPACE}/${HF_DATASET_NAME}."
    ;;
  all)
    install_missing_local_tools
    generate_local_workspace_files
    load_env
    provision_cloudflare
    provision_huggingface
    provision_github
    ok "Full local + cloud bootstrap complete."
    ;;
esac