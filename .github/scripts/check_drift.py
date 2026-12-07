#!/usr/bin/env python3
"""Fail an ingest run when upstream data drifted, and keep one issue updated.

The pipeline is expected to write ``dist-data/v1/releases/drift_report.json``. A report with
drift opens or updates a single labeled GitHub issue before any production
artifact is overwritten, then exits non-zero. A missing report fails closed so a
pipeline regression cannot silently publish unchecked data.

The script only reads the report and calls the GitHub CLI. It never prints
tokens or environment values.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

MARKER = "<!-- arthagraph-upstream-drift -->"


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def _drift_present(report: dict[str, Any]) -> bool:
    explicit = report.get("has_drift")
    if isinstance(explicit, bool):
        return explicit

    for key in ("deltas", "changes", "mismatches", "drift_findings", "findings"):
        value = report.get(key)
        if isinstance(value, (list, dict)) and value:
            return True

    for key in ("drift", "drifted", "requires_review"):
        value = report.get(key)
        if isinstance(value, bool):
            return value
        if isinstance(value, (list, dict)) and value:
            return True

    if report.get("status") in {"drift", "mismatch", "failed", "fail"}:
        return True
    gates = report.get("gates")
    if isinstance(gates, dict):
        for gate in gates.values():
            if isinstance(gate, dict) and gate.get("status") == "fail":
                return True
    issues = report.get("issues")
    return isinstance(issues, list) and len(issues) > 0


def _excerpt(report: dict[str, Any]) -> str:
    text = json.dumps(report, indent=2, sort_keys=True, default=str)
    if len(text) > 8_000:
        text = f"{text[:8_000]}\n... truncated ..."
    return text.replace("```", "`\u200b``")


def _gh(args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["gh", *args],
        check=check,
        capture_output=True,
        text=True,
    )


def _ensure_label(repo: str, label: str) -> None:
    _gh(
        [
            "label",
            "create",
            label,
            "--repo",
            repo,
            "--color",
            "B60205",
            "--description",
            "Upstream source drift requires a human decision",
        ],
        check=False,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--report", type=Path, default=Path("dist-data/v1/releases/drift_report.json")
    )
    parser.add_argument("--label", default="upstream-drift")
    parser.add_argument("--title", default="Upstream drift detected in scheduled ingest")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    args = parser.parse_args(argv)

    try:
        report = json.loads(args.report.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(
            f"drift check failed: {args.report} is missing; refusing to publish unchecked data",
            file=sys.stderr,
        )
        return 2
    except json.JSONDecodeError as exc:
        print(f"drift check failed: {args.report} is not valid JSON: {exc}", file=sys.stderr)
        return 2

    if not isinstance(report, dict):
        print("drift check failed: report must be a JSON object", file=sys.stderr)
        return 2

    if not _drift_present(report):
        print(f"drift check: no drift in {args.report}")
        return 0

    repo = args.repo.strip()
    if not repo:
        print("drift check failed: GITHUB_REPOSITORY is not set", file=sys.stderr)
        return 2

    run_url = ""
    run_id = _env("GITHUB_RUN_ID")
    server_url = _env("GITHUB_SERVER_URL") or "https://github.com"
    if run_id:
        run_url = f"{server_url}/{repo}/actions/runs/{run_id}"

    snapshot = _env("ARTHAGRAPH_SNAPSHOT") or "unknown"
    summary = report.get("summary")
    body = [
        MARKER,
        "## Upstream drift detected",
        "",
        "The scheduled ingest found a source change that needs a human decision. "
        "Production artifacts were **not** overwritten.",
        "",
        f"- Snapshot: `{snapshot}`",
        f"- Workflow run: {run_url or 'not available'}",
        f"- Report: `{args.report.as_posix()}`",
        "",
    ]
    if isinstance(summary, str) and summary.strip():
        body.extend(["### Summary", "", summary.strip(), ""])
    body.extend(["### Report excerpt", "", "```json", _excerpt(report), "```", ""])
    body_text = "\n".join(body)

    _ensure_label(repo, args.label)

    existing_number: int | None = None
    listing = _gh(
        [
            "issue",
            "list",
            "--repo",
            repo,
            "--label",
            args.label,
            "--state",
            "open",
            "--limit",
            "50",
            "--json",
            "number,body",
        ],
        check=False,
    )
    if listing.returncode == 0 and listing.stdout.strip():
        try:
            issues = json.loads(listing.stdout)
        except json.JSONDecodeError:
            issues = []
        for issue in issues:
            if isinstance(issue, dict) and MARKER in str(issue.get("body") or ""):
                number = issue.get("number")
                if isinstance(number, int):
                    existing_number = number
                    break

    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".md", delete=False) as handle:
        handle.write(body_text)
        body_file = Path(handle.name)

    try:
        if existing_number is not None:
            result = _gh(
                [
                    "issue",
                    "edit",
                    str(existing_number),
                    "--repo",
                    repo,
                    "--title",
                    args.title,
                    "--body-file",
                    str(body_file),
                ]
            )
            print(f"drift check: updated issue #{existing_number}")
        else:
            result = _gh(
                [
                    "issue",
                    "create",
                    "--repo",
                    repo,
                    "--title",
                    args.title,
                    "--body-file",
                    str(body_file),
                    "--label",
                    args.label,
                ]
            )
            print(f"drift check: opened issue {result.stdout.strip()}")
    finally:
        body_file.unlink(missing_ok=True)

    print("drift check: failing before production publication", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
