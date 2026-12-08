#!/usr/bin/env python3
"""Block an ingest run only on real upstream drift, and keep one issue updated.

The pipeline writes ``dist-data/v1/releases/drift_report.json``. Production is
blocked only by structural drift (``checks.*.status == "fail"``) or by a gate
issue whose ``severity`` is ``"fail"``. Non-blocking ``severity: "warn"``
findings, such as ``NSDL_TOTAL_ROUNDING`` notes, are always logged to stdout
and ``$GITHUB_STEP_SUMMARY`` so the drift stays observable without stopping a
safe publication.

A blocking report opens or updates a single labeled GitHub issue before any
production artifact is overwritten, then exits non-zero. A clean run closes any
open marker issue with a recovery comment, matching the healthcheck bot. A
missing or malformed report fails closed so a pipeline regression cannot
silently publish unchecked data.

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
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

MARKER = "<!-- arthagraph-upstream-drift -->"
WARNING_PREVIEW_LIMIT = 200
_LEGACY_FINDING_KEYS = ("deltas", "changes", "mismatches", "drift_findings", "findings")


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def _issue_severity(issue: dict[str, Any]) -> str:
    """Return ``fail`` or ``warn``; legacy issues without a severity fail closed."""
    severity = issue.get("severity")
    if isinstance(severity, str):
        normalized = severity.strip().lower()
        if normalized in {"fail", "warn"}:
            return normalized
    return "fail"


def _report_issues(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Collect issue dicts from the top level, gates, and structural checks."""
    collected: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(values: Any) -> None:
        if not isinstance(values, list):
            return
        for value in values:
            if not isinstance(value, dict):
                continue
            key = json.dumps(value, sort_keys=True, default=str)
            if key in seen:
                continue
            seen.add(key)
            collected.append(value)

    add(report.get("issues"))
    for section_name in ("gates", "checks"):
        section = report.get(section_name)
        if not isinstance(section, dict):
            continue
        for entry in section.values():
            if isinstance(entry, dict):
                add(entry.get("issues"))
    return collected


def _issue_findings(issues: Any, *, prefix: str) -> list[str]:
    findings: list[str] = []
    if not isinstance(issues, list):
        return findings
    for issue in issues:
        if not isinstance(issue, dict) or _issue_severity(issue) != "fail":
            continue
        gate = str(issue.get("gate") or prefix)
        code = str(issue.get("code") or "UNKNOWN")
        message = " ".join(str(issue.get("message") or "").split())
        findings.append(f"{gate}/{code}: {message}" if message else f"{gate}/{code}")
    return findings


def _blocking_findings(report: dict[str, Any]) -> list[str]:
    """Return human-readable reasons that must stop production publication.

    Warnings are intentionally absent from this function. For the structured
    report written by the pipeline, only failing structural checks and
    ``severity == "fail"`` issues are blocking. Legacy, unstructured reports
    keep the older fail-closed heuristics because they carry no severity data.
    """
    findings: list[str] = []

    if report.get("has_drift") is True:
        findings.append("report has_drift is true")

    checks = report.get("checks")
    structured = isinstance(checks, dict) and bool(checks)
    if isinstance(checks, dict):
        for name, check in checks.items():
            if not isinstance(check, dict):
                status = str(check).strip().lower()
                if status in {"fail", "failed"}:
                    findings.append(f"checks.{name} is {status}")
                continue
            status = str(check.get("status") or "").strip().lower()
            if status in {"fail", "failed"}:
                findings.append(f"checks.{name}.status is {status}")
            findings.extend(_issue_findings(check.get("issues"), prefix=f"checks.{name}"))

    gates = report.get("gates")
    structured = structured or (isinstance(gates, dict) and bool(gates))
    if isinstance(gates, dict):
        for name, gate in gates.items():
            if not isinstance(gate, dict):
                continue
            gate_issues = gate.get("issues")
            gate_status = str(gate.get("status") or "").strip().lower()
            if gate_status in {"fail", "failed"} and not (
                isinstance(gate_issues, list) and gate_issues
            ):
                # A malformed gate with no issue detail still fails closed.
                findings.append(f"gates.{name}.status is {gate_status}")
            findings.extend(_issue_findings(gate_issues, prefix=f"gates.{name}"))

    findings.extend(_issue_findings(report.get("issues"), prefix="issues"))

    # An explicit ``has_drift: false`` is authoritative for legacy heuristic
    # fields, but structured checks and severity-bearing issues still win.
    has_explicit_no_drift = report.get("has_drift") is False
    if not structured and not has_explicit_no_drift:
        for key in _LEGACY_FINDING_KEYS:
            value = report.get(key)
            if isinstance(value, (list, dict)) and value:
                findings.append(f"{key} is non-empty")
        for key in ("drift", "drifted"):
            if report.get(key) is True:
                findings.append(f"{key} is true")
        if report.get("requires_review") is True:
            findings.append("requires_review is true")

        status = report.get("status")
        failing_statuses = {"drift", "mismatch", "failed", "fail"}
        if isinstance(status, str) and status.strip().lower() in failing_statuses:
            findings.append(f"report status is {status.strip().lower()}")

    return list(dict.fromkeys(findings))


def _drift_present(report: dict[str, Any]) -> bool:
    """Compatibility helper: true only when at least one blocking finding exists."""
    return bool(_blocking_findings(report))


def _warning_issues(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Return every non-blocking warning issue for visible logging."""
    return [issue for issue in _report_issues(report) if _issue_severity(issue) == "warn"]


def _warning_line(issue: dict[str, Any]) -> str:
    gate = str(issue.get("gate") or "report")
    code = str(issue.get("code") or "WARNING")
    message = " ".join(str(issue.get("message") or "").split())
    if len(message) > 300:
        message = f"{message[:297]}..."
    return f"{gate}/{code}: {message}" if message else f"{gate}/{code}"


def _print_warnings(warnings: list[dict[str, Any]]) -> None:
    if not warnings:
        return
    print(f"drift check: {len(warnings)} non-blocking warning(s); publication may continue")
    for issue in warnings:
        print(f"  warn {_warning_line(issue)}")


def _markdown_cell(value: Any) -> str:
    return " ".join(str(value or "").split()).replace("|", "\\|")


def _append_step_summary(
    report_path: Path,
    blocking: list[str],
    warnings: list[dict[str, Any]],
) -> None:
    summary_path = _env("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    lines = ["## ArthaGraph drift check", ""]
    if blocking:
        lines.append(
            f"**BLOCKING**: {len(blocking)} blocking finding(s). Production publication was halted."
        )
    else:
        lines.append("No blocking drift. Publication may continue.")
    if warnings:
        lines.extend(
            [
                "",
                f"### Non-blocking warnings ({len(warnings)})",
                "",
                "| Gate | Code | Message |",
                "| --- | --- | --- |",
            ]
        )
        for issue in warnings[:WARNING_PREVIEW_LIMIT]:
            lines.append(
                "| {gate} | {code} | {message} |".format(
                    gate=_markdown_cell(issue.get("gate") or "report"),
                    code=_markdown_cell(issue.get("code") or "WARNING"),
                    message=_markdown_cell(issue.get("message")),
                )
            )
        remaining = len(warnings) - WARNING_PREVIEW_LIMIT
        if remaining > 0:
            lines.append(f"| ... | ... | {remaining} more warning(s) omitted |")
    try:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    except OSError as exc:  # pragma: no cover - defensive
        print(f"drift check: could not write step summary: {exc}", file=sys.stderr)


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
        timeout=60,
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


def _open_drift_issues(repo: str, label: str) -> list[int] | None:
    """Return open marked issues, or ``None`` when the listing call fails."""
    try:
        listing = _gh(
            [
                "issue",
                "list",
                "--repo",
                repo,
                "--label",
                label,
                "--state",
                "open",
                "--limit",
                "50",
                "--json",
                "number,body",
            ],
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"drift check: cannot run gh issue list: {exc}", file=sys.stderr)
        return None
    if listing.returncode != 0:
        print(
            f"drift check: cannot list open {label} issues: {listing.stderr.strip()}",
            file=sys.stderr,
        )
        return None
    try:
        issues = json.loads(listing.stdout or "[]")
    except json.JSONDecodeError:
        return None
    numbers: list[int] = []
    if isinstance(issues, list):
        for issue in issues:
            if not isinstance(issue, dict) or MARKER not in str(issue.get("body") or ""):
                continue
            number = issue.get("number")
            if isinstance(number, int):
                numbers.append(number)
    return numbers


def _close_recovered_issues(repo: str, label: str, report_path: Path) -> None:
    """Close stale drift issues after a run with zero blocking findings."""
    numbers = _open_drift_issues(repo, label)
    if numbers is None:
        print(
            "drift check: cannot list open issues; skipping recovery close",
            file=sys.stderr,
        )
        return
    if not numbers:
        print("drift check: no open upstream-drift issue to close")
        return
    snapshot = _env("ARTHAGRAPH_SNAPSHOT") or "unknown"
    stamp = datetime.now(UTC).isoformat(timespec="seconds")
    comment = (
        f"Recovered at `{stamp}`: `{report_path.as_posix()}` has no blocking drift "
        f"for snapshot `{snapshot}`. Non-blocking warnings are logged in the ingest "
        "run summary. A later blocking drift run opens a new alert or updates an "
        "open one."
    )
    for number in numbers:
        try:
            _gh(["issue", "close", str(number), "--repo", repo, "--comment", comment])
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            print(
                f"drift check: could not close issue #{number}: {exc}",
                file=sys.stderr,
            )
        else:
            print(f"drift check: closed recovered issue #{number}")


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
    except (OSError, UnicodeDecodeError) as exc:
        print(f"drift check failed: cannot read {args.report}: {exc}", file=sys.stderr)
        return 2

    if not isinstance(report, dict):
        print("drift check failed: report must be a JSON object", file=sys.stderr)
        return 2

    blocking = _blocking_findings(report)
    warnings = _warning_issues(report)
    _print_warnings(warnings)
    _append_step_summary(args.report, blocking, warnings)

    repo = args.repo.strip()
    if not blocking:
        print(f"drift check: no blocking drift in {args.report}")
        if repo:
            _close_recovered_issues(repo, args.label, args.report)
        else:
            print("drift check: GITHUB_REPOSITORY is not set; skipping recovery close")
        return 0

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
        "### Blocking findings",
        "",
    ]
    body.extend(f"- {finding}" for finding in blocking[:20])
    if len(blocking) > 20:
        body.append(f"- ... and {len(blocking) - 20} more blocking finding(s)")
    body.append("")
    if isinstance(summary, str) and summary.strip():
        body.extend(["### Summary", "", summary.strip(), ""])
    if warnings:
        body.extend(
            [
                f"Non-blocking warnings: {len(warnings)} (logged in the ingest run summary).",
                "",
            ]
        )
    body.extend(["### Report excerpt", "", "```json", _excerpt(report), "```", ""])
    body_text = "\n".join(body)

    _ensure_label(repo, args.label)

    existing = _open_drift_issues(repo, args.label)
    if existing is None:
        print(
            "drift check: cannot determine open issues; skipping alert mutation "
            "to avoid a duplicate",
            file=sys.stderr,
        )
        print("drift check: failing before production publication", file=sys.stderr)
        return 1
    existing_number = existing[0] if existing else None

    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".md", delete=False) as handle:
        handle.write(body_text)
        body_file = Path(handle.name)

    try:
        if existing_number is not None:
            _gh(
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
            for duplicate in existing[1:]:
                try:
                    _gh(
                        [
                            "issue",
                            "close",
                            str(duplicate),
                            "--repo",
                            repo,
                            "--comment",
                            f"Duplicate drift alert superseded by #{existing_number}.",
                        ]
                    )
                except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                    print(
                        f"drift check: could not close duplicate issue #{duplicate}: {exc}",
                        file=sys.stderr,
                    )
                else:
                    print(f"drift check: closed duplicate issue #{duplicate}")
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
