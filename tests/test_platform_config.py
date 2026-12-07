"""Keep every consumer synchronized with ``config/platform.json``.

The manifest is intentionally small and non-secret. These tests fail if the
Python helper, the ESM helper, Wrangler, or the documented environment matrix
drifts from the canonical values.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from config.platform import (
    DEFAULT_ENVIRONMENT,
    ENVIRONMENTS,
    GUARDRAILS,
    PATHS,
    PLATFORM,
    resolve_environment,
    snapshot_prefix,
)

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "platform.json"


def _manifest() -> dict:
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def test_paths_match_the_published_layout() -> None:
    assert PATHS.api == "/api/v1"
    assert PATHS.data == "/v1"
    assert PATHS.wasm == "/wasm"
    assert PATHS.raw == "/raw"
    assert PATHS.snapshots == "/v1/snapshots"
    assert snapshot_prefix("rel-2026-11-30-deadbeef") == "/v1/snapshots/rel-2026-11-30-deadbeef"


def test_guardrails_are_the_documented_values() -> None:
    assert GUARDRAILS.max_worker_asset_bytes == 25165824
    assert GUARDRAILS.max_slice_gzip_bytes == 25600
    assert GUARDRAILS.reconciliation_tolerance == 0.0005
    assert GUARDRAILS.freshness_sla_days == 21
    assert GUARDRAILS.r2_free_tier_warn_gb == 7


def test_environment_matrix_covers_local_staging_production() -> None:
    assert set(ENVIRONMENTS) == {"local", "staging", "production"}
    assert DEFAULT_ENVIRONMENT == "production"
    assert ENVIRONMENTS["production"].worker_name == "arthagraph-web"
    assert ENVIRONMENTS["staging"].worker_name == "arthagraph-web-staging"
    assert ENVIRONMENTS["production"].site_origin == "https://arthagraph.dev"


def test_env_overrides_win_over_manifest_values() -> None:
    resolved = resolve_environment(
        "staging",
        {
            "PUBLIC_SITE_URL": "https://preview.example.test/",
            "R2_PUBLIC_URL": "https://cdn.example.test/",
            "CF_WORKER_NAME": "custom-worker",
        },
    )
    assert resolved.name == "staging"
    assert resolved.site_origin == "https://preview.example.test"
    assert resolved.r2_base_url == "https://cdn.example.test"
    assert resolved.worker_name == "custom-worker"
    assert resolve_environment("local", {}).worker_name == "arthagraph-web-local"


def test_python_helper_matches_the_json_manifest() -> None:
    manifest = _manifest()
    assert manifest == PLATFORM
    assert PATHS.api == manifest["paths"]["api"]
    assert GUARDRAILS.freshness_sla_days == manifest["guardrails"]["freshness_sla_days"]
    assert {name: target.worker_name for name, target in ENVIRONMENTS.items()} == {
        name: target["worker_name"] for name, target in manifest["environments"].items()
    }


def test_wrangler_defines_the_manifest_worker_names() -> None:
    raw = (ROOT / "wrangler.jsonc").read_text(encoding="utf-8")
    without_comments = re.sub(r"(?m)^\s*//.*$", "", raw)
    wrangler = json.loads(without_comments)
    assert wrangler["name"] == ENVIRONMENTS["production"].worker_name
    assert wrangler["env"]["staging"]["name"] == ENVIRONMENTS["staging"].worker_name


def test_static_headers_and_mcp_use_the_configured_r2_origin() -> None:
    origin = ENVIRONMENTS["production"].r2_base_url
    headers = (ROOT / "web" / "public" / "_headers").read_text(encoding="utf-8")
    explore_policies = [
        line.strip()
        for line in headers.splitlines()
        if line.strip().startswith("Content-Security-Policy:")
    ]
    explore_policy = next(
        (policy for policy in explore_policies if "wasm-unsafe-eval" in policy),
        "",
    )
    assert origin in explore_policy, "explore CSP connect-src must allow the configured R2 origin"
    assert "connect-src" in explore_policy.split(origin)[0]

    mcp_config = (ROOT / "mcp" / "src" / "config.ts").read_text(encoding="utf-8")
    assert f"{origin}{PATHS.api}" in mcp_config
    explore_config = (ROOT / "web" / "src" / "components" / "explore" / "config.ts").read_text(
        encoding="utf-8"
    )
    assert origin in explore_config


def test_guardrails_match_the_pipeline_gate_constants() -> None:
    export_py = (ROOT / "pipeline" / "src" / "arthagraph_pipeline" / "export.py").read_text(
        encoding="utf-8"
    )
    gates_py = (ROOT / "pipeline" / "src" / "arthagraph_pipeline" / "gates.py").read_text(
        encoding="utf-8"
    )
    assert "SLICE_LIMIT_GZIP = 25 * 1024" in export_py
    assert GUARDRAILS.max_slice_gzip_bytes == 25 * 1024
    assert "TOLERANCE = 0.0005" in gates_py
    assert GUARDRAILS.reconciliation_tolerance == 0.0005


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_typescript_helper_matches_the_json_manifest() -> None:
    script = (
        "import {PLATFORM, PATHS, GUARDRAILS, ENVIRONMENTS, resolveEnvironment} "
        'from "./config/platform.mjs";'
        "console.log(JSON.stringify({PLATFORM, PATHS, GUARDRAILS, ENVIRONMENTS, "
        "resolved: resolveEnvironment('production', {PUBLIC_SITE_URL: 'https://example.test/'})}));"
    )
    output = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    payload = json.loads(output.stdout)
    manifest = _manifest()
    assert payload["PLATFORM"] == manifest
    assert payload["PATHS"] == manifest["paths"]
    assert payload["GUARDRAILS"] == manifest["guardrails"]
    assert payload["ENVIRONMENTS"] == {
        name: {"name": name, **target} for name, target in manifest["environments"].items()
    }
    assert payload["resolved"]["site_origin"] == "https://example.test"
