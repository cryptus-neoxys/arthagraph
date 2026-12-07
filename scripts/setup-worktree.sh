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