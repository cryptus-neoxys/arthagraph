#!/usr/bin/env python3
"""Turn a structured "Map a company to an HSN code" issue into a draft YAML.

The issue form is untrusted text. This script parses it, validates every field,
resolves the ISIN against the human-maintained entity master, refuses duplicates,
and writes a new file under ``registry/hsn_to_entity/drafts/``. It never edits a
verified mapping file and never sets a human review status.

Output is a single JSON object on stdout:

    {"ok": true, "path": "...", "pr_title": "...", "pr_body": "..."}
    {"ok": false, "reason": "..."}

The workflow uses that result to open or update a draft pull request.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml
from arthagraph_contracts.models import normalize_hsn_code, validate_isin

SECTION_RE = re.compile(r"^###\s+(.+?)\s*$", re.MULTILINE)
ENTITY_ID_RE = re.compile(r"^ent:[a-z0-9]+(?:-[a-z0-9]+)*$")
TAXONOMIES = {"itc_hs_2022", "itc_hs_2026"}
ROLES = {
    "manufacturer",
    "exporter",
    "importer",
    "import_competing",
    "user_industry",
    "proxy",
}
TIERS = {"high", "medium", "low"}

FIELD_LABELS = {
    "Company legal name": "legal_name",
    "ISIN": "isin",
    "NSE symbol (optional)": "nse_symbol",
    "HSN code (8 digits)": "hsn_code",
    "HS taxonomy": "hs_taxonomy",
    "Exposure role": "exposure_role",
    "Confidence tier": "confidence_tier",
    "Evidence URL": "evidence_url",
    "Evidence note": "evidence_note",
}


def parse_sections(body: str) -> dict[str, str]:
    known = set(FIELD_LABELS) | {"Confirmation"}
    matches = [match for match in SECTION_RE.finditer(body) if match.group(1).strip() in known]
    sections: dict[str, str] = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(body)
        value = body[match.end() : end].strip()
        if value in {"_No response_", "No response"}:
            value = ""
        sections[match.group(1).strip()] = value
    return sections


def read_entities(path: Path) -> dict[str, dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return {
            (row.get("isin") or "").strip().upper(): {
                key: (value or "") for key, value in row.items()
            }
            for row in csv.DictReader(handle)
            if (row.get("isin") or "").strip()
        }


def existing_mapping(path: Path, key: tuple[str, str, str, str]) -> bool:
    if not path.is_dir():
        return False
    for file in sorted(path.glob("*.yaml")):
        try:
            data = yaml.safe_load(file.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            continue
        if not isinstance(data, dict):
            continue
        for item in data.get("mappings") or []:
            if not isinstance(item, dict):
                continue
            candidate = (
                str(item.get("entity_id") or ""),
                str(item.get("hs_taxonomy") or ""),
                str(item.get("hsn_code") or ""),
                str(item.get("exposure_role") or ""),
            )
            if candidate == key:
                return True
    return False


def markdown_table(rows: list[tuple[str, str]]) -> str:
    lines = ["| Field | Value |", "| --- | --- |"]
    for label, value in rows:
        lines.append(f"| {label} | {value.replace('|', '\\|')} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--event-path", type=Path, required=True)
    parser.add_argument("--issue-number", type=int, required=True)
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument("--out-dir", type=Path, default=Path("registry/hsn_to_entity/drafts"))
    parser.add_argument("--pr-body-out", type=Path)
    args = parser.parse_args(argv)

    def fail(reason: str) -> int:
        print(json.dumps({"ok": False, "reason": reason}))
        return 0

    try:
        event = json.loads(args.event_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return fail(f"The issue event could not be read: {exc}")

    issue = event.get("issue") if isinstance(event, dict) else None
    if not isinstance(issue, dict):
        return fail("The issue event has no issue payload.")
    body = issue.get("body") or ""
    title = str(issue.get("title") or f"Mapping request #{args.issue_number}")
    issue_url = str(issue.get("html_url") or "")

    sections = parse_sections(body)
    fields = {name: sections.get(label, "").strip() for label, name in FIELD_LABELS.items()}
    missing = [
        name for name in ("legal_name", "isin", "hsn_code", "evidence_url") if not fields[name]
    ]
    if missing:
        return fail(f"Missing required fields: {', '.join(missing)}.")

    try:
        isin = fields["isin"].strip().upper()
        validate_isin(isin)
    except ValueError as exc:
        return fail(f"ISIN is invalid: {exc}")

    try:
        hsn = normalize_hsn_code(fields["hsn_code"])
    except ValueError as exc:
        return fail(f"HSN code is invalid: {exc}")
    if len(hsn) != 8:
        return fail("HSN code must resolve to exactly eight digits (for example 00000541).")

    taxonomy = fields["hs_taxonomy"].strip().lower()
    if taxonomy not in TAXONOMIES:
        return fail("HS taxonomy must be itc_hs_2022 or itc_hs_2026.")
    role = fields["exposure_role"].strip().lower()
    if role not in ROLES:
        return fail(f"Exposure role must be one of: {', '.join(sorted(ROLES))}.")
    tier = fields["confidence_tier"].strip().lower()
    if tier not in TIERS:
        return fail("Confidence tier must be high, medium, or low.")

    evidence_url = fields["evidence_url"].strip()
    parsed = urlparse(evidence_url)
    if parsed.scheme != "https" or not parsed.netloc:
        return fail("Evidence URL must be a public https URL.")
    note = fields["evidence_note"].strip()
    if len(note) < 20:
        return fail("Evidence note must quote or describe the source in at least 20 characters.")

    entities = read_entities(args.repo_root / "registry" / "entities_nifty500.csv")
    entity = entities.get(isin)
    if entity is None:
        return fail(
            f"ISIN {isin} is not in registry/entities_nifty500.csv. "
            "Add and verify the entity first, then resubmit the mapping."
        )
    entity_id = (entity.get("entity_id") or "").strip()
    if ENTITY_ID_RE.fullmatch(entity_id) is None:
        return fail("The matching entity row has no valid entity_id.")

    key = (entity_id, taxonomy, hsn, role)
    if existing_mapping(args.repo_root / "registry" / "hsn_to_entity", key):
        return fail(f"{entity_id} already has a {role} mapping for {hsn} ({taxonomy}).")

    slug = entity_id.split(":", 1)[1]
    filename = f"issue-{args.issue_number}-{slug}-{hsn}.yaml"
    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    path = (out_dir / filename).resolve()
    if not path.is_relative_to(out_dir):
        return fail("Draft path escapes registry/hsn_to_entity/drafts/.")

    payload: dict[str, Any] = {
        "review_status": "ai_draft_needs_human_review",
        "reviewer": "",
        "review_date": "",
        "source_title": f"GitHub issue #{args.issue_number}: {title}",
        "source_url": issue_url,
        "mappings": [
            {
                "entity_id": entity_id,
                "hs_taxonomy": taxonomy,
                "hsn_code": hsn,
                "exposure_role": role,
                "is_primary": False,
                "confidence_tier": tier,
                "evidence_url": evidence_url,
                "evidence_note": note,
                "review_status": "ai_draft_needs_human_review",
            }
        ],
    }
    header = (
        f"# Draft generated from GitHub issue #{args.issue_number}.\n"
        "# This row is NOT verified. A named human must review the evidence and\n"
        "# change review_status to human_verified before merge.\n"
    )
    path.write_text(
        header + yaml.safe_dump(payload, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )

    pr_title = f"registry: draft {entity.get('display_name') or entity_id} to HSN {hsn}"
    pr_body = "\n".join(
        [
            f"Draft registry mapping generated from #{args.issue_number} by the issue form bot.",
            "",
            markdown_table(
                [
                    ("Company", f"`{entity.get('legal_name') or entity_id}`"),
                    ("ISIN", f"`{isin}`"),
                    ("Entity", f"`{entity_id}`"),
                    ("HSN", f"`{hsn}`"),
                    ("Taxonomy", f"`{taxonomy}`"),
                    ("Exposure role", f"`{role}`"),
                    ("Confidence", f"`{tier}`"),
                    ("Evidence", evidence_url),
                ]
            ),
            "",
            "The draft is intentionally marked `ai_draft_needs_human_review`, "
            "so strict CI fails until review.",
            "It lives under `registry/hsn_to_entity/drafts/` and does not touch "
            "a verified mapping file.",
            "",
            "## Human review",
            "",
            "- [ ] Open the evidence URL and confirm the exact eight-digit HSN and exposure role.",
            "- [ ] Check the taxonomy date: `itc_hs_2026` starts on 2026-04-01.",
            "- [ ] Move or merge the row into a verified mapping file.",
            "- [ ] Replace `ai_draft_needs_human_review` with `human_verified`.",
            "- [ ] Fill `reviewer` and `review_date`.",
            "- [ ] Run `uv run python scripts/validate_registry.py --strict`.",
            "",
            f"Refs #{args.issue_number}",
            "",
        ]
    )
    if args.pr_body_out is not None:
        args.pr_body_out.write_text(pr_body, encoding="utf-8")

    result = {
        "ok": True,
        "path": path.as_posix(),
        "pr_title": pr_title,
        "pr_body": pr_body,
        "entity_id": entity_id,
        "hsn_code": hsn,
    }
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
