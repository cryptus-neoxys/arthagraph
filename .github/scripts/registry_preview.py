#!/usr/bin/env python3
"""Render a deterministic registry preview for a pull request comment.

The preview compares the merge-base tree with the pull-request tree and lists
added, edited, and removed sectors, entities, HSN mappings, and concordance
rows. It never writes registry data and never calls the network.
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import subprocess
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import yaml

REGISTRY = "registry"
SECTOR_FIELDS = (
    "canonical_name",
    "slug",
    "description",
    "parent_sector_id",
    "aliases",
    "nsdl_labels",
    "amfi_labels",
    "sebi_macro_label",
    "review_status",
    "evidence_urls",
)
ENTITY_FIELDS = (
    "legal_name",
    "display_name",
    "isin",
    "nse_symbol",
    "canonical_sector_id",
    "secondary_sector_ids",
    "listing_status",
    "review_status",
)
MAPPING_FIELDS = (
    "is_primary",
    "confidence_tier",
    "evidence_url",
    "evidence_note",
    "review_status",
)
CONCORDANCE_FIELDS = ("change_type", "effective_from", "unit_code_changed", "review_status")
NOTE_LIMIT = 25
VALIDATION_RE = re.compile(r"errors:\s*(\d+)\s+warnings:\s*(\d+)")


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True)


def show(rev: str, path: str) -> str | None:
    try:
        return git("show", f"{rev}:{path}")
    except subprocess.CalledProcessError:
        return None


def tracked_files(rev: str, prefix: str) -> list[str]:
    try:
        output = git("ls-tree", "-r", "--name-only", rev, "--", prefix)
    except subprocess.CalledProcessError:
        return []
    return [line for line in output.splitlines() if line.strip()]


def read_text(rev: str, path: str) -> str | None:
    if rev == "HEAD":
        try:
            return Path(path).read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
    return show(rev, path)


def load_yaml(text: str | None) -> dict[str, Any] | None:
    if text is None:
        return None
    try:
        parsed = yaml.safe_load(text)
    except yaml.YAMLError:
        return None
    return parsed if isinstance(parsed, dict) else None


def load_csv(text: str | None) -> list[dict[str, str]]:
    if text is None:
        return []
    return list(csv.DictReader(io.StringIO(text)))


def normalized(value: Any) -> Any:
    if isinstance(value, list):
        return tuple(sorted(str(item) for item in value))
    return value


def changed_fields(
    old: Mapping[str, Any] | None,
    new: Mapping[str, Any],
    fields: Iterable[str],
) -> list[str]:
    if old is None:
        return []
    return sorted(
        field for field in fields if normalized(old.get(field)) != normalized(new.get(field))
    )


def sector_map(rev: str) -> dict[str, dict[str, Any]]:
    data = load_yaml(read_text(rev, f"{REGISTRY}/sectors.yaml"))
    if data is None:
        return {}
    result: dict[str, dict[str, Any]] = {}
    for item in data.get("sectors") or []:
        if isinstance(item, dict) and isinstance(item.get("sector_id"), str):
            result[item["sector_id"]] = item
    return result


def entity_map(rev: str) -> dict[str, dict[str, str]]:
    rows = load_csv(read_text(rev, f"{REGISTRY}/entities_nifty500.csv"))
    return {row["entity_id"]: row for row in rows if row.get("entity_id")}


def mapping_map(rev: str) -> dict[tuple[str, str, str, str], tuple[str, dict[str, Any]]]:
    result: dict[tuple[str, str, str, str], tuple[str, dict[str, Any]]] = {}
    for path in tracked_files(rev, f"{REGISTRY}/hsn_to_entity"):
        if not path.endswith((".yaml", ".yml")):
            continue
        data = load_yaml(read_text(rev, path))
        if data is None:
            continue
        for item in data.get("mappings") or []:
            if not isinstance(item, dict):
                continue
            key = (
                str(item.get("entity_id") or ""),
                str(item.get("hs_taxonomy") or ""),
                str(item.get("hsn_code") or ""),
                str(item.get("exposure_role") or ""),
            )
            result[key] = (path, item)
    return result


def concordance_map(rev: str) -> dict[tuple[str, str, str, str], dict[str, str]]:
    rows = load_csv(read_text(rev, f"{REGISTRY}/hsn_concordance.csv"))
    result: dict[tuple[str, str, str, str], dict[str, str]] = {}
    for row in rows:
        key = (
            row.get("from_taxonomy", ""),
            row.get("from_hsn_code", ""),
            row.get("to_taxonomy", ""),
            row.get("to_hsn_code", ""),
        )
        result[key] = row
    return result


def compare(
    old: Mapping[Any, Any], new: Mapping[Any, Any]
) -> tuple[list[Any], list[Any], list[Any]]:
    added = sorted(new.keys() - old.keys(), key=str)
    removed = sorted(old.keys() - new.keys(), key=str)
    edited = sorted((key for key in old.keys() & new.keys() if old[key] != new[key]), key=str)
    return added, edited, removed


def render_group(title: str, added: list[str], edited: list[str], removed: list[str]) -> list[str]:
    lines = [f"### {title}", ""]
    if not (added or edited or removed):
        lines.extend(["No changes.", ""])
        return lines
    for label, items in (("Added", added), ("Edited", edited), ("Removed", removed)):
        lines.append(f"**{label}:** {len(items)}")
        for item in items[:NOTE_LIMIT]:
            lines.append(f"- {item}")
        if len(items) > NOTE_LIMIT:
            lines.append(f"- … and {len(items) - NOTE_LIMIT} more")
        lines.append("")
    return lines


def validation_summary(path: Path | None) -> tuple[bool | None, str]:
    if path is None or not path.is_file():
        return None, "_Validation output was not captured._"
    text = path.read_text(encoding="utf-8", errors="replace")
    matches = VALIDATION_RE.findall(text)
    if not matches:
        return None, "_Validation output did not contain a summary line._"
    errors, warnings = (int(value) for value in matches[-1])
    passed = errors == 0
    label = "passed" if passed else "failed"
    return passed, f"**Validation:** strict {label} ({errors} errors, {warnings} warnings)"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, help="Base commit SHA")
    parser.add_argument("--head", required=True, help="Head commit SHA")
    parser.add_argument("--validation", type=Path, help="Captured validate_registry output")
    parser.add_argument("--out", type=Path, required=True, help="Markdown output path")
    args = parser.parse_args(argv)

    old_sectors, new_sectors = sector_map(args.base), sector_map(args.head)
    old_entities, new_entities = entity_map(args.base), entity_map(args.head)
    old_mappings, new_mappings = mapping_map(args.base), mapping_map(args.head)
    old_concordance, new_concordance = concordance_map(args.base), concordance_map(args.head)

    sector_added, sector_edited, sector_removed = compare(old_sectors, new_sectors)
    entity_added, entity_edited, entity_removed = compare(old_entities, new_entities)
    mapping_added, mapping_edited, mapping_removed = compare(old_mappings, new_mappings)
    concordance_added, concordance_edited, concordance_removed = compare(
        old_concordance, new_concordance
    )

    def render_sector(key: str) -> str:
        item = new_sectors.get(key) or old_sectors.get(key) or {}
        return f"`{key}` — {item.get('canonical_name') or 'unknown'}"

    def render_entity(key: str) -> str:
        item = new_entities.get(key) or old_entities.get(key) or {}
        return f"`{item.get('isin') or 'no ISIN'}` — {item.get('display_name') or key}"

    def render_mapping(key: tuple[str, str, str, str]) -> str:
        entity_id, taxonomy, hsn, role = key
        return f"`{entity_id}` · `{hsn}` ({taxonomy}) · {role}"

    def render_concordance(key: tuple[str, str, str, str]) -> str:
        from_taxonomy, from_hsn, to_taxonomy, to_hsn = key
        return f"`{from_taxonomy}:{from_hsn}` → `{to_taxonomy}:{to_hsn}`"

    def concordance_edits(keys: list[tuple[str, str, str, str]]) -> list[str]:
        rendered: list[str] = []
        for key in keys:
            suffix = ""
            if key in old_concordance and key in new_concordance:
                fields = changed_fields(
                    old_concordance[key], new_concordance[key], CONCORDANCE_FIELDS
                )
                if fields:
                    suffix = f" · changed: {', '.join(fields)}"
            rendered.append(render_concordance(key) + suffix)
        return rendered

    def mapping_edits(keys: list[tuple[str, str, str, str]]) -> list[str]:
        rendered: list[str] = []
        for key in keys:
            old = old_mappings.get(key, (None, {}))[1]
            new = new_mappings.get(key, (None, {}))[1]
            fields = changed_fields(old, new, MAPPING_FIELDS)
            suffix = f" · changed: {', '.join(fields)}" if fields else ""
            rendered.append(render_mapping(key) + suffix)
        return rendered

    passed, validation_line = validation_summary(args.validation)
    lines = ["<!-- arthagraph-registry-preview -->", "## ArthaGraph registry preview", ""]
    lines.extend(
        [
            validation_line,
            "",
            "| Change | Added | Edited | Removed |",
            "| --- | ---: | ---: | ---: |",
            f"| Sectors | {len(sector_added)} | {len(sector_edited)} | {len(sector_removed)} |",
            f"| Entities | {len(entity_added)} | {len(entity_edited)} | {len(entity_removed)} |",
            f"| HSN mappings | {len(mapping_added)} | "
            f"{len(mapping_edited)} | {len(mapping_removed)} |",
            f"| HSN concordance | {len(concordance_added)} | "
            f"{len(concordance_edited)} | {len(concordance_removed)} |",
            "",
        ]
    )
    lines.extend(
        render_group(
            "Sectors",
            [render_sector(key) for key in sector_added],
            [render_sector(key) for key in sector_edited],
            [render_sector(key) for key in sector_removed],
        )
    )
    lines.extend(
        render_group(
            "Entities",
            [render_entity(key) for key in entity_added],
            [render_entity(key) for key in entity_edited],
            [render_entity(key) for key in entity_removed],
        )
    )
    lines.extend(
        render_group(
            "HSN mappings",
            [render_mapping(key) for key in mapping_added],
            mapping_edits(mapping_edited),
            [render_mapping(key) for key in mapping_removed],
        )
    )
    lines.extend(
        render_group(
            "HSN concordance",
            [render_concordance(key) for key in concordance_added],
            concordance_edits(concordance_edited),
            [render_concordance(key) for key in concordance_removed],
        )
    )

    if args.validation and args.validation.is_file():
        log = args.validation.read_text(encoding="utf-8", errors="replace").strip()
        if log:
            lines.extend(
                [
                    "<details>",
                    "<summary>Strict validation output</summary>",
                    "",
                    "```",
                    log[-6_000:],
                    "```",
                    "",
                    "</details>",
                    "",
                ]
            )

    lines.extend(
        [
            "---",
            "Registry rows are human-reviewed claims. A maintainer must confirm the evidence URL, "
            "the exact eight-digit HSN, and the exposure role before merge.",
            "",
        ]
    )

    args.out.write_text("\n".join(lines), encoding="utf-8")
    if passed is False:
        print(f"registry preview: strict validation failed; see {args.validation}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
