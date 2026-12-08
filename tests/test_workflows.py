"""Supply-chain and workflow-shape guards.

These tests keep the production upgrades honest: every action stays SHA-pinned,
every workflow declares permissions, Dependabot covers all three ecosystems, and
the R2 pointer flip remains the last upload in the publish job.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"

SHA_ACTION = re.compile(r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$")
VERSION_COMMENT = re.compile(r"#\s*v\d+\.\d+\.\d+")


def _workflows() -> dict[str, Path]:
    return {path.name: path for path in sorted(WORKFLOWS.glob("*.yml"))}


def test_every_action_is_pinned_to_a_full_sha_with_a_version_comment() -> None:
    missing: list[str] = []
    for name, path in _workflows().items():
        for line in path.read_text(encoding="utf-8").splitlines():
            match = re.search(r"\buses:\s*([^\s#]+)", line)
            if not match:
                continue
            action = match.group(1)
            if action.startswith("./"):
                continue
            if not SHA_ACTION.match(action) or not VERSION_COMMENT.search(line):
                missing.append(f"{name}: {line.strip()}")
    assert not missing, "unpinned actions:\n" + "\n".join(missing)


def test_every_workflow_declares_permissions() -> None:
    missing = [
        name
        for name, path in _workflows().items()
        if not re.search(r"(?m)^permissions:", path.read_text(encoding="utf-8"))
    ]
    assert not missing, f"workflows without permissions: {missing}"


def test_dependabot_covers_actions_npm_and_uv_weekly() -> None:
    payload = yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    ecosystems = {update["package-ecosystem"] for update in payload["updates"]}
    assert {"github-actions", "npm", "uv"} <= ecosystems
    assert all(update["schedule"]["interval"] == "weekly" for update in payload["updates"])


def test_registry_bot_has_one_queue_and_a_five_pr_limit() -> None:
    text = (WORKFLOWS / "issue-to-pr.yml").read_text(encoding="utf-8")
    assert "group: registry-mapping-queue" in text
    assert "cancel-in-progress: false" in text
    assert "auto-registry-draft" in text
    assert re.search(r"limit=5", text)


def test_healthcheck_runs_every_six_hours_with_issue_write_scope() -> None:
    text = (WORKFLOWS / "healthcheck.yml").read_text(encoding="utf-8")
    assert 'cron: "15 */6 * * *"' in text
    assert "issues: write" in text
    assert "healthcheck.py" in text


def test_drift_gate_runs_after_a_failed_build() -> None:
    text = (WORKFLOWS / "ingest-and-publish.yml").read_text(encoding="utf-8")
    build_index = text.index("name: Build deterministic Gold and slices")
    check_index = text.index("name: Fail before prod on upstream drift")
    assert "id: build" in text[build_index:check_index]
    check_step = text[check_index : check_index + 900]
    assert "always()" in check_step
    assert "steps.build.outcome != 'skipped'" in check_step
    assert "check_drift.py" in check_step


def test_release_pointers_flip_after_every_data_upload() -> None:
    text = (WORKFLOWS / "ingest-and-publish.yml").read_text(encoding="utf-8")
    assert text.count('--exclude "releases/*"') >= 2, "bulk syncs must exclude pointer files"
    snapshot_upload = text.index('"s3://${R2_BUCKET_NAME}/v1/snapshots/${RELEASE_ID}"')
    snapshot_manifest = text.index(
        '"s3://${R2_BUCKET_NAME}/v1/snapshots/${RELEASE_ID}/manifest.json"'
    )
    wasm_upload = text.index('"s3://${R2_BUCKET_NAME}/wasm/duckdb-mvp.wasm"')
    api_sync = text.index('s3://${R2_BUCKET_NAME}/api/v1"')
    manifest_pointer = text.index('"s3://${R2_BUCKET_NAME}/v1/releases/manifest.json"')
    latest_pointer = text.index('"s3://${R2_BUCKET_NAME}/api/v1/releases/latest.json"')
    assert snapshot_upload < manifest_pointer
    assert snapshot_manifest < manifest_pointer
    assert max(snapshot_upload, snapshot_manifest, wasm_upload, api_sync) < manifest_pointer
    assert latest_pointer > api_sync
    assert latest_pointer > manifest_pointer


def test_wasm_upload_is_explicit_and_refreshes_immutable_headers() -> None:
    text = (WORKFLOWS / "ingest-and-publish.yml").read_text(encoding="utf-8")
    assert "aws s3 sync dist-data/wasm" not in text, (
        "s3 sync can skip a same-size object and preserve stale headers"
    )
    upload_start = text.index("aws s3 cp dist-data/wasm/duckdb-mvp.wasm")
    upload = text[upload_start : text.index("# 5.", upload_start)]
    assert '"s3://${R2_BUCKET_NAME}/wasm/duckdb-mvp.wasm"' in upload
    assert '--endpoint-url "$endpoint"' in upload
    assert '--content-type "application/wasm"' in upload
    assert '--cache-control "public, max-age=31536000, immutable"' in upload
    assert "--metadata-directive REPLACE" in upload

    verify_start = text.index('wasm_headers="$(curl -fsSI')
    verify = text[verify_start : text.index("parquet_path=", verify_start)]
    assert "${R2_PUBLIC_URL}/wasm/duckdb-mvp.wasm" in verify
    assert "-H 'Cache-Control: no-cache'" in verify
    assert "^content-type: application/wasm" in verify
    assert "^accept-ranges: bytes" in verify
    assert 'cache_control="$(awk' in verify
    assert "grep -qi 'immutable' <<<\"$cache_control\"" in verify
    assert "immutable cache-control header" in verify


def test_rollback_is_manual_and_verifies_the_snapshot_release_id() -> None:
    text = (WORKFLOWS / "rollback.yml").read_text(encoding="utf-8")
    assert "workflow_dispatch:" in text
    assert "release_id:" in text
    assert "rollback_worker:" in text
    assert "wrangler rollback" in text
    assert "snapshot manifest belongs to" in text
    # S3 -> S3 pointer copies must replace the immutable snapshot metadata.
    assert "--metadata-directive REPLACE" in text
    assert "for key in v1/releases/manifest.json api/v1/releases/latest.json" in text
    assert '--cache-control "$pointers"' in text
    # Verification reads the S3 API, never a possibly stale CDN pointer.
    assert "Read through the S3 API" in text
    assert "s3://${R2_BUCKET_NAME}/${key}" in text
