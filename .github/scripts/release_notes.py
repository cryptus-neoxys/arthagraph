#!/usr/bin/env python3
"""Render deterministic GitHub Release notes from the published release manifest.

The notes only use values inside ``releases/manifest.json`` plus the repository
name passed on the command line. No wall-clock timestamp, random identifier, or
machine path is introduced, so regenerating the same manifest produces the same
Markdown.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def _text(value: Any, fallback: str = "unknown") -> str:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return fallback


def _number(value: Any) -> int:
    return value if isinstance(value, int) and value >= 0 else 0


def _markdown_table(headers: list[str], rows: list[list[str]]) -> list[str]:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(cell.replace("|", "\\|") for cell in row) + " |")
    return lines


def render_notes(manifest: dict[str, Any], repo: str) -> str:
    coverage = manifest.get("coverage") if isinstance(manifest.get("coverage"), dict) else {}
    files = manifest.get("files") if isinstance(manifest.get("files"), list) else []
    reconciliation = (
        manifest.get("reconciliation") if isinstance(manifest.get("reconciliation"), list) else []
    )
    licenses = manifest.get("licenses") if isinstance(manifest.get("licenses"), list) else []
    notes = manifest.get("notes") if isinstance(manifest.get("notes"), list) else []

    release_id = _text(manifest.get("release_id"))
    snapshot_date = _text(manifest.get("snapshot_date"))
    generated_at = _text(manifest.get("generated_at_utc"))
    pipeline_sha = _text(manifest.get("pipeline_git_sha"))
    base_path = _text(manifest.get("api_base_path"), "/api/v1")

    lines = [
        f"# ArthaGraph data release {release_id}",
        "",
        "Deterministic Indian capital-flow and real-trade telemetry for snapshot "
        f"**{snapshot_date}**.",
        "",
        f"- Release ID: `{release_id}`",
        f"- Generated at: `{generated_at}`",
        f"- Pipeline commit: `{pipeline_sha}`",
        f"- API base path: `{base_path}`",
        "",
        "## Coverage",
        "",
    ]

    start_month = _text(coverage.get("start_month"))
    end_month = _text(coverage.get("end_month"))
    month_count = coverage.get("month_count")
    sources = coverage.get("source_ids") if isinstance(coverage.get("source_ids"), list) else []
    lines.extend(
        [
            f"- Months: `{start_month}` to `{end_month}`",
            f"- Month count: {month_count if isinstance(month_count, int) else 'unknown'}",
            f"- Sources: {', '.join(f'`{item}`' for item in sources if isinstance(item, str))}",
            "",
            "## Artifacts",
            "",
        ]
    )

    by_schema: dict[str, dict[str, int]] = {}
    rows: list[list[str]] = []
    for item in files:
        if not isinstance(item, dict):
            continue
        path = _text(item.get("path"))
        schema = _text(item.get("schema_name"))
        records = _number(item.get("records"))
        size = _number(item.get("bytes"))
        gzip_size = _number(item.get("gzip_bytes"))
        digest = _text(item.get("sha256"))
        rows.append(
            [f"`{path}`", schema, str(records), str(size), str(gzip_size), f"`{digest[:12]}`"]
        )
        bucket = by_schema.setdefault(schema, {"files": 0, "records": 0, "gzip": 0})
        bucket["files"] += 1
        bucket["records"] += records
        bucket["gzip"] += gzip_size

    summary_rows = [
        [
            schema,
            str(values["files"]),
            str(values["records"]),
            str(values["gzip"]),
        ]
        for schema, values in sorted(by_schema.items())
    ]
    lines.extend(_markdown_table(["Schema", "Files", "Records", "Gzip bytes"], summary_rows))
    lines.extend(["", "### File checksums", ""])
    lines.extend(_markdown_table(["Path", "Schema", "Records", "Bytes", "Gzip", "SHA-256"], rows))
    lines.extend(["", "## Reconciliation", ""])
    if reconciliation:
        recon_rows = []
        for item in reconciliation:
            if not isinstance(item, dict):
                continue
            recon_rows.append(
                [
                    _text(item.get("dataset")),
                    f"{item.get('delta_pct', 'unknown')}",
                    _text(item.get("status")),
                ]
            )
        lines.extend(_markdown_table(["Dataset", "Delta %", "Status"], recon_rows))
    else:
        lines.append("No reconciliation checks were published.")

    lines.extend(
        [
            "",
            "## Licenses",
            "",
            *(f"- `{license_id}`" for license_id in licenses if isinstance(license_id, str)),
            "",
            "## Notes",
            "",
            *(f"- {note}" for note in notes if isinstance(note, str)),
            "",
            "## Verify",
            "",
            "```bash",
            "uv run pytest contracts/ adapters/ tests/",
            "pnpm --filter mcp test && pnpm --filter mcp build",
            "```",
            "",
        ]
    )
    if repo:
        lines.append(f"Source: https://github.com/{repo}")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest", type=Path, default=Path("dist-data/v1/releases/manifest.json")
    )
    parser.add_argument("--out", type=Path, default=Path("RELEASE_NOTES.md"))
    parser.add_argument("--repo", default="")
    args = parser.parse_args(argv)

    try:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"release notes failed: {exc}", file=sys.stderr)
        return 2
    if not isinstance(manifest, dict):
        print("release notes failed: manifest must be a JSON object", file=sys.stderr)
        return 2

    args.out.write_text(render_notes(manifest, args.repo.strip()), encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
