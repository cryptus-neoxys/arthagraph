#!/usr/bin/env python3
"""Deterministic, offline validator for the ArthaGraph human-reviewed registry.

The validator is the gate behind ``uv run python scripts/validate_registry.py
--strict``. It never performs network lookups unless ``--check-urls`` is passed
explicitly; the default run is fully offline and deterministic.

Checks:

* sectors: exactly 23 canonical ``sec:<slug>`` keys, unique aliases, FK integrity,
  HTTPS evidence, human review status;
* entities: ISO 6166 ISIN Luhn checksum, ISO 17442 LEI checksum, CIN shape,
  Wikidata QID shape, unique identifiers, and sector foreign keys;
* concordance: eight-digit HS padding, taxonomy edition rules, unit-code
  consistency, duplicate primary keys, and successor rules;
* HSN mappings: entity foreign keys, exposure roles, confidence tiers, evidence
  URLs, duplicate primary keys, and review status;
* ``--strict`` rejects every ``ai_draft_needs_human_review`` row.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse, urlsplit, urlunsplit

import yaml
from arthagraph_contracts.models import (
    HS_2026_EFFECTIVE_FROM,
    ConcordanceChange,
    ExposureRole,
    HsTaxonomy,
    ListingStatus,
    ReviewStatus,
    UnitCode,
    validate_isin,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REGISTRY_DIR = REPO_ROOT / "registry"

CANONICAL_SECTOR_COUNT = 23
MIN_ENTITY_COUNT = 40
MIN_MAPPING_COUNT = 25

SECTOR_ID_RE = re.compile(r"^sec:[a-z0-9]+(?:-[a-z0-9]+)*$")
ENTITY_ID_RE = re.compile(r"^ent:[a-z0-9]+(?:-[a-z0-9]+)*$")
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
HSN_RE = re.compile(r"^\d{8}$")
ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
LEI_RE = re.compile(r"^[A-Z0-9]{20}$")
QID_RE = re.compile(r"^Q\d+$")
NSE_SYMBOL_RE = re.compile(r"^[A-Z0-9&-]{1,20}$")
BSE_SCRIP_RE = re.compile(r"^\d{6}$")
CIN_RE = re.compile(r"^[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}$")
TAXONOMY_VERSION_RE = re.compile(r"^\d{4}\.\d+$")

SEBI_MACRO_LABELS = frozenset(
    {
        "Communication Services",
        "Consumer Discretionary",
        "Consumer Staples",
        "Energy",
        "Financials",
        "Health Care",
        "Industrials",
        "Information Technology",
        "Materials",
        "Real Estate",
        "Utilities",
    }
)

CONFIDENCE_TIERS = frozenset({"high", "medium", "low"})

# A 403 or 405 is usually bot protection on a live page, not a dead link.
_REACHABLE_HTTP_ERRORS = frozenset({401, 403, 405, 429})

_SECTOR_REQUIRED_FIELDS = (
    "sector_id",
    "canonical_name",
    "slug",
    "description",
    "aliases",
    "nsdl_labels",
    "amfi_labels",
    "sebi_macro_label",
    "evidence_urls",
)

_ENTITY_REQUIRED_FIELDS = (
    "entity_id",
    "isin",
    "legal_name",
    "display_name",
    "slug",
    "nse_symbol",
    "bse_scrip_code",
    "cin",
    "lei",
    "wikidata_qid",
    "canonical_sector_id",
    "secondary_sector_ids",
    "listing_status",
    "website_url",
    "evidence_url",
    "review_status",
    "reviewer",
    "review_date",
)

_CONCORDANCE_REQUIRED_FIELDS = (
    "from_taxonomy",
    "from_hsn_code",
    "to_taxonomy",
    "to_hsn_code",
    "change_type",
    "effective_from",
    "from_unit_code",
    "to_unit_code",
    "unit_code_changed",
    "notes",
    "source_url",
    "review_status",
    "reviewer",
    "review_date",
)

_MAPPING_REQUIRED_FIELDS = (
    "entity_id",
    "hs_taxonomy",
    "hsn_code",
    "exposure_role",
    "is_primary",
    "confidence_tier",
    "evidence_url",
    "evidence_note",
    "review_status",
)

# ---------------------------------------------------------------------------
# Issue model
# ---------------------------------------------------------------------------

Severity = Literal["error", "warning"]


@dataclass(frozen=True, slots=True)
class Issue:
    """One validation finding, addressable by file, row, and field."""

    path: str
    row: str
    field: str
    code: str
    message: str
    severity: Severity = "error"

    def render(self) -> str:
        location = f"{self.path}:{self.row}"
        target = f"{self.field}: " if self.field else ""
        return f"{location}: [{self.code}] {target}{self.message}"


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

UrlProbe = Callable[[str], "str | None"]


def _issue(
    path: Path | str,
    row: str | int,
    field: str,
    code: str,
    message: str,
    *,
    severity: Severity = "error",
) -> Issue:
    return Issue(
        path=str(path),
        row=str(row),
        field=field,
        code=code,
        message=message,
        severity=severity,
    )


def _as_mapping(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    return {str(key): item for key, item in value.items()}


def _as_sequence(value: object) -> list[object] | None:
    if not isinstance(value, list):
        return None
    return value


def _as_text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _as_bool(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "yes", "1"}:
            return True
        if lowered in {"false", "no", "0"}:
            return False
    return None


def _is_https_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme == "https" and bool(parsed.netloc)


def _probe_target(value: str) -> str:
    """Drop the fragment before an HTTP probe; fragments never reach the server."""
    parts = urlsplit(value)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))


def _valid_lei(value: str) -> bool:
    """Validate an ISO 17442 LEI using the mod-97-10 check digit rule."""
    if LEI_RE.fullmatch(value) is None:
        return False
    digits = "".join(str(int(char, 36)) for char in value)
    return int(digits) % 97 == 1


def _padding_hint(value: str) -> str:
    compact = value.replace(" ", "").replace(".", "")
    if compact.isdigit() and 1 <= len(compact) <= 8:
        return f"; padded form is {compact.zfill(8)!r}"
    return ""


def _parse_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _read_csv(
    path: Path,
    *,
    required: Sequence[str],
    issues: list[Issue],
) -> list[tuple[int, dict[str, str]]]:
    if not path.is_file():
        issues.append(_issue(path.name, "-", "", "FILE_MISSING", "required file is missing"))
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        header = reader.fieldnames or []
        missing = [name for name in required if name not in header]
        for name in missing:
            issues.append(
                _issue(path.name, "1", name, "COLUMN_MISSING", "required column is missing")
            )
        if missing:
            return []
        rows: list[tuple[int, dict[str, str]]] = []
        for line_number, raw in enumerate(reader, start=2):
            rows.append((line_number, {key: (raw.get(key) or "") for key in header}))
        return rows


def _load_yaml(path: Path, *, issues: list[Issue]) -> dict[str, object] | None:
    if not path.is_file():
        issues.append(_issue(path.name, "-", "", "FILE_MISSING", "required file is missing"))
        return None
    try:
        parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        issues.append(_issue(path.name, "-", "", "YAML_INVALID", str(exc)))
        return None
    mapping = _as_mapping(parsed)
    if mapping is None:
        issues.append(_issue(path.name, "-", "", "YAML_NOT_MAPPING", "top level must be a mapping"))
    return mapping


def _check_review_status(
    path: Path,
    row: str | int,
    field: str,
    value: object,
    *,
    strict: bool,
    issues: list[Issue],
) -> None:
    text = _as_text(value)
    if text is None:
        issues.append(
            _issue(path.name, row, field, "REVIEW_STATUS_MISSING", "missing review status")
        )
        return
    try:
        status = ReviewStatus(text)
    except ValueError:
        allowed = ", ".join(item.value for item in ReviewStatus)
        issues.append(
            _issue(
                path.name,
                row,
                field,
                "REVIEW_STATUS_INVALID",
                f"unknown value {text!r}; allowed: {allowed}",
            )
        )
        return
    if status is ReviewStatus.AI_DRAFT_NEEDS_HUMAN_REVIEW and strict:
        issues.append(
            _issue(
                path.name,
                row,
                field,
                "REVIEW_NOT_HUMAN_VERIFIED",
                "ai_draft_needs_human_review is rejected in strict mode; "
                "a named human must verify the source",
            )
        )


def _check_text(
    path: Path,
    row: str | int,
    field: str,
    value: object,
    *,
    issues: list[Issue],
    minimum: int = 1,
) -> str | None:
    text = _as_text(value)
    if text is None or len(text.strip()) < minimum:
        issues.append(
            _issue(
                path.name,
                row,
                field,
                "FIELD_INVALID",
                f"expected text of at least {minimum} characters",
            )
        )
        return None
    return text.strip()


def _check_url(
    path: Path,
    row: str | int,
    field: str,
    value: object,
    *,
    issues: list[Issue],
    required: bool = True,
) -> str | None:
    text = _as_text(value) if value is not None else ""
    text = (text or "").strip()
    if not text:
        if required:
            issues.append(_issue(path.name, row, field, "URL_MISSING", "evidence URL is required"))
        return None
    if not _is_https_url(text):
        issues.append(
            _issue(path.name, row, field, "URL_NOT_HTTPS", f"expected an https URL, got {text!r}")
        )
        return None
    return text


def _check_string_list(
    path: Path,
    row: str | int,
    field: str,
    value: object,
    *,
    issues: list[Issue],
    required: bool = False,
) -> list[str]:
    sequence = _as_sequence(value)
    if sequence is None:
        issues.append(_issue(path.name, row, field, "FIELD_INVALID", "expected a YAML list"))
        return []
    items: list[str] = []
    for index, item in enumerate(sequence):
        text = _as_text(item)
        if text is None or not text.strip():
            issues.append(
                _issue(
                    path.name,
                    row,
                    f"{field}[{index}]",
                    "FIELD_INVALID",
                    "expected a non-empty string",
                )
            )
            continue
        items.append(text.strip())
    if required and not items:
        issues.append(
            _issue(path.name, row, field, "FIELD_EMPTY", "at least one value is required")
        )
    if len(set(items)) != len(items):
        issues.append(
            _issue(path.name, row, field, "DUPLICATE_VALUE", "list values must be unique")
        )
    return items


def _check_reviewer_and_date(
    path: Path,
    row: str | int,
    data: dict[str, object],
    *,
    strict: bool,
    issues: list[Issue],
) -> None:
    if not strict:
        return
    reviewer = _as_text(data.get("reviewer"))
    if reviewer is None or not reviewer.strip():
        issues.append(
            _issue(
                path.name,
                row,
                "reviewer",
                "REVIEWER_MISSING",
                "strict mode requires a named reviewer",
            )
        )
    review_date = _as_text(data.get("review_date"))
    if review_date is None or _parse_date(review_date) is None:
        issues.append(
            _issue(
                path.name,
                row,
                "review_date",
                "REVIEW_DATE_INVALID",
                "strict mode requires an ISO 8601 review date",
            )
        )


# ---------------------------------------------------------------------------
# Sectors
# ---------------------------------------------------------------------------


def validate_sectors(registry_dir: Path, *, strict: bool, issues: list[Issue]) -> set[str]:
    path = registry_dir / "sectors.yaml"
    data = _load_yaml(path, issues=issues)
    if data is None:
        return set()

    _check_review_status(
        path, "-", "review_status", data.get("review_status"), strict=strict, issues=issues
    )
    _check_reviewer_and_date(path, "-", data, strict=strict, issues=issues)

    taxonomy_version = _as_text(data.get("taxonomy_version"))
    if taxonomy_version is None or TAXONOMY_VERSION_RE.fullmatch(taxonomy_version) is None:
        issues.append(
            _issue(
                path.name, "-", "taxonomy_version", "TAXONOMY_VERSION_INVALID", "expected YYYY.N"
            )
        )

    raw_sectors = _as_sequence(data.get("sectors"))
    if raw_sectors is None:
        issues.append(_issue(path.name, "-", "sectors", "FIELD_INVALID", "expected a YAML list"))
        return set()

    sector_ids: set[str] = set()
    aliases_seen: dict[str, str] = {}
    parsed: list[tuple[str | int, dict[str, object]]] = []

    for index, raw in enumerate(raw_sectors):
        item = _as_mapping(raw)
        row = f"sectors[{index}]"
        if item is None:
            issues.append(
                _issue(path.name, row, "", "FIELD_INVALID", "sector entry must be a mapping")
            )
            continue
        for field in _SECTOR_REQUIRED_FIELDS:
            if field not in item:
                issues.append(
                    _issue(path.name, row, field, "FIELD_MISSING", "required field is missing")
                )
        parsed.append((row, item))

    for row, item in parsed:
        sector_id = _check_text(path, row, "sector_id", item.get("sector_id"), issues=issues)
        slug = _check_text(path, row, "slug", item.get("slug"), issues=issues)
        if sector_id is not None:
            if SECTOR_ID_RE.fullmatch(sector_id) is None:
                issues.append(
                    _issue(
                        path.name,
                        row,
                        "sector_id",
                        "SECTOR_ID_INVALID",
                        f"invalid canonical id {sector_id!r}",
                    )
                )
            if sector_id in sector_ids:
                issues.append(
                    _issue(
                        path.name,
                        row,
                        "sector_id",
                        "DUPLICATE_ID",
                        f"duplicate sector id {sector_id!r}",
                    )
                )
            sector_ids.add(sector_id)
        if slug is not None:
            if SLUG_RE.fullmatch(slug) is None:
                issues.append(
                    _issue(path.name, row, "slug", "SLUG_INVALID", f"invalid slug {slug!r}")
                )
            if sector_id is not None and sector_id != f"sec:{slug}":
                issues.append(
                    _issue(
                        path.name,
                        row,
                        "slug",
                        "SECTOR_SLUG_MISMATCH",
                        "slug must equal the sector_id suffix",
                    )
                )

        _check_text(path, row, "canonical_name", item.get("canonical_name"), issues=issues)
        _check_text(path, row, "description", item.get("description"), issues=issues, minimum=10)

        aliases = _check_string_list(
            path, row, "aliases", item.get("aliases"), issues=issues, required=True
        )
        _check_string_list(
            path, row, "nsdl_labels", item.get("nsdl_labels"), issues=issues, required=True
        )
        _check_string_list(
            path, row, "amfi_labels", item.get("amfi_labels"), issues=issues, required=True
        )

        macro_label = _check_text(
            path, row, "sebi_macro_label", item.get("sebi_macro_label"), issues=issues
        )
        if macro_label is not None and macro_label not in SEBI_MACRO_LABELS:
            issues.append(
                _issue(
                    path.name,
                    row,
                    "sebi_macro_label",
                    "SEBI_MACRO_INVALID",
                    f"unknown SEBI macro label {macro_label!r}",
                )
            )

        row_taxonomy = _as_text(item.get("taxonomy_version")) or taxonomy_version
        if row_taxonomy is None or TAXONOMY_VERSION_RE.fullmatch(row_taxonomy) is None:
            issues.append(
                _issue(
                    path.name,
                    row,
                    "taxonomy_version",
                    "TAXONOMY_VERSION_INVALID",
                    "expected YYYY.N",
                )
            )

        _check_review_status(
            path,
            row,
            "review_status",
            item.get("review_status", data.get("review_status")),
            strict=strict,
            issues=issues,
        )

        urls = _check_string_list(
            path, row, "evidence_urls", item.get("evidence_urls"), issues=issues, required=True
        )
        for url_index, url in enumerate(urls):
            _check_url(path, row, f"evidence_urls[{url_index}]", url, issues=issues)

        for alias in aliases:
            key = alias.casefold()
            previous = aliases_seen.get(key)
            if previous is not None and previous != sector_id:
                issues.append(
                    _issue(
                        path.name,
                        row,
                        "aliases",
                        "DUPLICATE_ALIAS",
                        f"alias {alias!r} already belongs to {previous!r}",
                    )
                )
            else:
                aliases_seen[key] = sector_id if sector_id is not None else str(row)

    for row, item in parsed:
        parent = item.get("parent_sector_id")
        if parent is not None:
            parent_text = _as_text(parent)
            if parent_text is None:
                issues.append(
                    _issue(
                        path.name,
                        row,
                        "parent_sector_id",
                        "FIELD_INVALID",
                        "expected a sector id or null",
                    )
                )
            elif parent_text not in sector_ids:
                issues.append(
                    _issue(
                        path.name,
                        row,
                        "parent_sector_id",
                        "FK_SECTOR_MISSING",
                        f"unknown parent sector {parent_text!r}",
                    )
                )

    if len(sector_ids) != CANONICAL_SECTOR_COUNT:
        issues.append(
            _issue(
                path.name,
                "-",
                "sectors",
                "SECTOR_COUNT",
                f"expected {CANONICAL_SECTOR_COUNT} canonical sectors, found {len(sector_ids)}",
            )
        )
    return sector_ids


# ---------------------------------------------------------------------------
# Entities
# ---------------------------------------------------------------------------


def _check_unique(
    path: Path,
    row: str | int,
    field: str,
    value: str | None,
    seen: dict[str, str],
    *,
    issues: list[Issue],
) -> None:
    if not value:
        return
    previous = seen.get(value)
    if previous is not None:
        issues.append(
            _issue(
                path.name,
                row,
                field,
                "DUPLICATE_VALUE",
                f"value {value!r} already used at {previous}",
            )
        )
    else:
        seen[value] = str(row)


def validate_entities(
    registry_dir: Path,
    *,
    strict: bool,
    sector_ids: set[str],
    issues: list[Issue],
) -> set[str]:
    path = registry_dir / "entities_nifty500.csv"
    rows = _read_csv(path, required=_ENTITY_REQUIRED_FIELDS, issues=issues)
    entity_ids: set[str] = set()

    seen_ids: dict[str, str] = {}
    seen_isins: dict[str, str] = {}
    seen_slugs: dict[str, str] = {}
    seen_symbols: dict[str, str] = {}
    seen_scrips: dict[str, str] = {}
    seen_cins: dict[str, str] = {}
    seen_leis: dict[str, str] = {}
    seen_qids: dict[str, str] = {}

    for line_number, row in rows:
        entity_id = row["entity_id"].strip()
        isin = row["isin"].strip()
        slug = row["slug"].strip()

        if ENTITY_ID_RE.fullmatch(entity_id) is None:
            issues.append(
                _issue(
                    path.name,
                    line_number,
                    "entity_id",
                    "ENTITY_ID_INVALID",
                    f"invalid entity id {entity_id!r}",
                )
            )
        else:
            _check_unique(path, line_number, "entity_id", entity_id, seen_ids, issues=issues)
            entity_ids.add(entity_id)

        if SLUG_RE.fullmatch(slug) is None:
            issues.append(
                _issue(path.name, line_number, "slug", "SLUG_INVALID", f"invalid slug {slug!r}")
            )
        else:
            _check_unique(path, line_number, "slug", slug, seen_slugs, issues=issues)
            if entity_id and entity_id != f"ent:{slug}":
                issues.append(
                    _issue(
                        path.name,
                        line_number,
                        "slug",
                        "ENTITY_SLUG_MISMATCH",
                        "slug must equal the entity_id suffix",
                    )
                )

        if ISIN_RE.fullmatch(isin) is None:
            issues.append(
                _issue(
                    path.name,
                    line_number,
                    "isin",
                    "ISIN_FORMAT",
                    "expected 12 uppercase characters",
                )
            )
        else:
            try:
                validate_isin(isin)
            except ValueError as exc:
                issues.append(_issue(path.name, line_number, "isin", "ISIN_CHECKSUM", str(exc)))
            else:
                _check_unique(path, line_number, "isin", isin, seen_isins, issues=issues)

        _check_text(path, line_number, "legal_name", row["legal_name"], issues=issues, minimum=2)
        _check_text(
            path, line_number, "display_name", row["display_name"], issues=issues, minimum=1
        )

        symbol = row["nse_symbol"].strip()
        if symbol:
            if NSE_SYMBOL_RE.fullmatch(symbol) is None:
                issues.append(
                    _issue(
                        path.name,
                        line_number,
                        "nse_symbol",
                        "NSE_SYMBOL_INVALID",
                        f"invalid symbol {symbol!r}",
                    )
                )
            else:
                _check_unique(path, line_number, "nse_symbol", symbol, seen_symbols, issues=issues)

        scrip = row["bse_scrip_code"].strip()
        if scrip:
            if BSE_SCRIP_RE.fullmatch(scrip) is None:
                issues.append(
                    _issue(
                        path.name,
                        line_number,
                        "bse_scrip_code",
                        "BSE_SCRIP_INVALID",
                        "expected six digits",
                    )
                )
            else:
                _check_unique(
                    path, line_number, "bse_scrip_code", scrip, seen_scrips, issues=issues
                )

        cin = row["cin"].strip()
        if cin:
            if CIN_RE.fullmatch(cin) is None:
                issues.append(
                    _issue(path.name, line_number, "cin", "CIN_INVALID", f"invalid CIN {cin!r}")
                )
            else:
                _check_unique(path, line_number, "cin", cin, seen_cins, issues=issues)

        lei = row["lei"].strip()
        if lei:
            if LEI_RE.fullmatch(lei) is None:
                issues.append(
                    _issue(
                        path.name,
                        line_number,
                        "lei",
                        "LEI_FORMAT",
                        "expected 20 uppercase alphanumeric characters",
                    )
                )
            elif not _valid_lei(lei):
                issues.append(
                    _issue(
                        path.name,
                        line_number,
                        "lei",
                        "LEI_CHECKSUM",
                        "invalid ISO 17442 check digits",
                    )
                )
            else:
                _check_unique(path, line_number, "lei", lei, seen_leis, issues=issues)

        qid = row["wikidata_qid"].strip()
        if qid:
            if QID_RE.fullmatch(qid) is None:
                issues.append(
                    _issue(
                        path.name,
                        line_number,
                        "wikidata_qid",
                        "QID_INVALID",
                        f"invalid Wikidata QID {qid!r}",
                    )
                )
            else:
                _check_unique(path, line_number, "wikidata_qid", qid, seen_qids, issues=issues)

        primary_sector = row["canonical_sector_id"].strip()
        if primary_sector not in sector_ids:
            issues.append(
                _issue(
                    path.name,
                    line_number,
                    "canonical_sector_id",
                    "FK_SECTOR_MISSING",
                    f"unknown canonical sector {primary_sector!r}",
                )
            )

        secondary = [
            part.strip() for part in row["secondary_sector_ids"].split("|") if part.strip()
        ]
        if len(set(secondary)) != len(secondary):
            issues.append(
                _issue(
                    path.name,
                    line_number,
                    "secondary_sector_ids",
                    "DUPLICATE_VALUE",
                    "secondary sectors repeat",
                )
            )
        for part in secondary:
            if part not in sector_ids:
                issues.append(
                    _issue(
                        path.name,
                        line_number,
                        "secondary_sector_ids",
                        "FK_SECTOR_MISSING",
                        f"unknown secondary sector {part!r}",
                    )
                )
            elif part == primary_sector:
                issues.append(
                    _issue(
                        path.name,
                        line_number,
                        "secondary_sector_ids",
                        "SECTOR_DUPLICATE_PRIMARY",
                        "secondary sector duplicates the canonical sector",
                    )
                )

        status = row["listing_status"].strip()
        try:
            ListingStatus(status)
        except ValueError:
            allowed = ", ".join(item.value for item in ListingStatus)
            issues.append(
                _issue(
                    path.name,
                    line_number,
                    "listing_status",
                    "LISTING_STATUS_INVALID",
                    f"allowed: {allowed}",
                )
            )

        _check_review_status(
            path, line_number, "review_status", row["review_status"], strict=strict, issues=issues
        )
        _check_text(path, line_number, "reviewer", row["reviewer"], issues=issues)
        review_date = row["review_date"].strip()
        if _parse_date(review_date) is None:
            issues.append(
                _issue(
                    path.name,
                    line_number,
                    "review_date",
                    "REVIEW_DATE_INVALID",
                    "expected ISO 8601 date",
                )
            )

        website = row["website_url"].strip()
        if website:
            _check_url(path, line_number, "website_url", website, issues=issues)
        _check_url(path, line_number, "evidence_url", row["evidence_url"], issues=issues)

    if strict and len(entity_ids) < MIN_ENTITY_COUNT:
        issues.append(
            _issue(
                path.name,
                "-",
                "entity_id",
                "ENTITY_COUNT",
                f"strict mode expects at least {MIN_ENTITY_COUNT} verified entities, "
                f"found {len(entity_ids)}",
            )
        )
    return entity_ids


# ---------------------------------------------------------------------------
# Concordance
# ---------------------------------------------------------------------------


def validate_concordance(
    registry_dir: Path,
    *,
    strict: bool,
    issues: list[Issue],
) -> None:
    path = registry_dir / "hsn_concordance.csv"
    rows = _read_csv(path, required=_CONCORDANCE_REQUIRED_FIELDS, issues=issues)
    seen_keys: dict[tuple[str, str, str, str], str] = {}
    successors: dict[tuple[str, str, str], list[tuple[str, str]]] = {}

    for line_number, row in rows:
        from_taxonomy = row["from_taxonomy"].strip()
        to_taxonomy = row["to_taxonomy"].strip()
        from_hsn = row["from_hsn_code"].strip()
        to_hsn = row["to_hsn_code"].strip()

        try:
            HsTaxonomy(from_taxonomy)
        except ValueError:
            issues.append(
                _issue(
                    path.name,
                    line_number,
                    "from_taxonomy",
                    "TAXONOMY_INVALID",
                    f"unknown {from_taxonomy!r}",
                )
            )
        try:
            HsTaxonomy(to_taxonomy)
        except ValueError:
            issues.append(
                _issue(
                    path.name,
                    line_number,
                    "to_taxonomy",
                    "TAXONOMY_INVALID",
                    f"unknown {to_taxonomy!r}",
                )
            )

        if HSN_RE.fullmatch(from_hsn) is None:
            hint = _padding_hint(from_hsn)
            issues.append(
                _issue(
                    path.name,
                    line_number,
                    "from_hsn_code",
                    "HSN_NOT_PADDED",
                    f"expected an eight-digit zero-padded code, got {from_hsn!r}{hint}",
                )
            )
        if to_hsn and HSN_RE.fullmatch(to_hsn) is None:
            hint = _padding_hint(to_hsn)
            issues.append(
                _issue(
                    path.name,
                    line_number,
                    "to_hsn_code",
                    "HSN_NOT_PADDED",
                    f"expected an eight-digit zero-padded code, got {to_hsn!r}{hint}",
                )
            )

        change_text = row["change_type"].strip()
        try:
            change = ConcordanceChange(change_text)
        except ValueError:
            allowed = ", ".join(item.value for item in ConcordanceChange)
            issues.append(
                _issue(
                    path.name,
                    line_number,
                    "change_type",
                    "CHANGE_TYPE_INVALID",
                    f"allowed: {allowed}",
                )
            )
            change = None

        if change is ConcordanceChange.RETIRED and to_hsn:
            issues.append(
                _issue(
                    path.name,
                    line_number,
                    "to_hsn_code",
                    "RETIRED_HAS_SUCCESSOR",
                    "retired concordances must leave the successor code blank",
                )
            )
        if change is not None and change is not ConcordanceChange.RETIRED and not to_hsn:
            issues.append(
                _issue(
                    path.name,
                    line_number,
                    "to_hsn_code",
                    "SUCCESSOR_MISSING",
                    "non-retired concordances require a successor code",
                )
            )

        effective_text = row["effective_from"].strip()
        effective = _parse_date(effective_text)
        if effective is None:
            issues.append(
                _issue(
                    path.name,
                    line_number,
                    "effective_from",
                    "EFFECTIVE_DATE_INVALID",
                    "expected ISO 8601 date",
                )
            )
        elif to_taxonomy == HsTaxonomy.ITC_HS_2026.value and effective < HS_2026_EFFECTIVE_FROM:
            issues.append(
                _issue(
                    path.name,
                    line_number,
                    "effective_from",
                    "TAXONOMY_EFFECTIVE_DATE",
                    f"itc_hs_2026 is valid only from {HS_2026_EFFECTIVE_FROM.isoformat()}",
                )
            )

        from_unit = row["from_unit_code"].strip()
        to_unit = row["to_unit_code"].strip()
        for field, unit in (("from_unit_code", from_unit), ("to_unit_code", to_unit)):
            if unit and unit not in {item.value for item in UnitCode}:
                issues.append(
                    _issue(
                        path.name, line_number, field, "UNIT_CODE_INVALID", f"unknown unit {unit!r}"
                    )
                )

        changed = _as_bool(row["unit_code_changed"])
        if changed is None:
            issues.append(
                _issue(
                    path.name,
                    line_number,
                    "unit_code_changed",
                    "BOOLEAN_INVALID",
                    "expected true or false",
                )
            )
        elif from_unit and to_unit and changed != (from_unit != to_unit):
            issues.append(
                _issue(
                    path.name,
                    line_number,
                    "unit_code_changed",
                    "UNIT_FLAG_MISMATCH",
                    "unit_code_changed must agree with the from/to unit codes",
                )
            )

        _check_text(path, line_number, "notes", row["notes"], issues=issues, minimum=10)
        _check_url(path, line_number, "source_url", row["source_url"], issues=issues)
        _check_review_status(
            path, line_number, "review_status", row["review_status"], strict=strict, issues=issues
        )
        _check_text(path, line_number, "reviewer", row["reviewer"], issues=issues)
        if _parse_date(row["review_date"].strip()) is None:
            issues.append(
                _issue(
                    path.name,
                    line_number,
                    "review_date",
                    "REVIEW_DATE_INVALID",
                    "expected ISO 8601 date",
                )
            )

        key = (from_taxonomy, from_hsn, to_taxonomy, to_hsn)
        previous = seen_keys.get(key)
        if previous is not None:
            issues.append(
                _issue(
                    path.name,
                    line_number,
                    "from_hsn_code",
                    "DUPLICATE_KEY",
                    f"duplicate concordance key already at row {previous}",
                )
            )
        else:
            seen_keys[key] = str(line_number)

        if change is not None:
            successors.setdefault((from_taxonomy, from_hsn, to_taxonomy), []).append(
                (change.value, to_hsn)
            )

    for (from_taxonomy, from_hsn, to_taxonomy), entries in successors.items():
        non_split = [entry for entry in entries if entry[0] != "split"]
        if len(non_split) > 1:
            issues.append(
                _issue(
                    path.name,
                    "-",
                    "from_hsn_code",
                    "MULTIPLE_SUCCESSORS",
                    f"{from_taxonomy}:{from_hsn} -> {to_taxonomy} "
                    "has multiple non-split successors",
                )
            )
        if any(entry[0] == "split" for entry in entries) and len(entries) < 2:
            issues.append(
                _issue(
                    path.name,
                    "-",
                    "change_type",
                    "SPLIT_NEEDS_SUCCESSORS",
                    f"{from_taxonomy}:{from_hsn} -> {to_taxonomy} "
                    "is marked split but has one successor",
                )
            )


# ---------------------------------------------------------------------------
# HSN mappings
# ---------------------------------------------------------------------------


def _mapping_files(registry_dir: Path) -> list[Path]:
    root = registry_dir / "hsn_to_entity"
    if not root.is_dir():
        return []
    files = sorted(root.rglob("*.yaml")) + sorted(root.rglob("*.yml"))
    return sorted(set(files))


def validate_mappings(
    registry_dir: Path,
    *,
    strict: bool,
    entity_ids: set[str],
    issues: list[Issue],
) -> int:
    files = _mapping_files(registry_dir)
    if not files:
        issues.append(
            _issue("hsn_to_entity", "-", "", "FILE_MISSING", "no HSN mapping YAML files found")
        )
        return 0

    seen_keys: dict[tuple[str, str, str, str], str] = {}
    verified_count = 0

    for path in files:
        data = _load_yaml(path, issues=issues)
        if data is None:
            continue
        _check_review_status(
            path, "-", "review_status", data.get("review_status"), strict=strict, issues=issues
        )
        _check_reviewer_and_date(path, "-", data, strict=strict, issues=issues)

        raw_mappings = _as_sequence(data.get("mappings"))
        if raw_mappings is None:
            issues.append(
                _issue(path.name, "-", "mappings", "FIELD_INVALID", "expected a YAML list")
            )
            continue

        for index, raw in enumerate(raw_mappings):
            row = f"mappings[{index}]"
            item = _as_mapping(raw)
            if item is None:
                issues.append(
                    _issue(path.name, row, "", "FIELD_INVALID", "mapping entry must be a mapping")
                )
                continue
            for field in _MAPPING_REQUIRED_FIELDS:
                if field not in item:
                    issues.append(
                        _issue(path.name, row, field, "FIELD_MISSING", "required field is missing")
                    )

            entity_id = _check_text(path, row, "entity_id", item.get("entity_id"), issues=issues)
            if entity_id is not None:
                if ENTITY_ID_RE.fullmatch(entity_id) is None:
                    issues.append(
                        _issue(
                            path.name,
                            row,
                            "entity_id",
                            "ENTITY_ID_INVALID",
                            f"invalid id {entity_id!r}",
                        )
                    )
                elif entity_id not in entity_ids:
                    issues.append(
                        _issue(
                            path.name,
                            row,
                            "entity_id",
                            "FK_ENTITY_MISSING",
                            f"unknown entity {entity_id!r}",
                        )
                    )

            taxonomy_text = _as_text(item.get("hs_taxonomy")) or ""
            if taxonomy_text not in {item.value for item in HsTaxonomy}:
                issues.append(
                    _issue(
                        path.name,
                        row,
                        "hs_taxonomy",
                        "TAXONOMY_INVALID",
                        f"unknown taxonomy {taxonomy_text!r}",
                    )
                )

            hsn = _as_text(item.get("hsn_code")) or ""
            if HSN_RE.fullmatch(hsn) is None:
                hint = _padding_hint(hsn)
                issues.append(
                    _issue(
                        path.name,
                        row,
                        "hsn_code",
                        "HSN_NOT_PADDED",
                        f"expected an eight-digit zero-padded code, got {hsn!r}{hint}",
                    )
                )

            role_text = _as_text(item.get("exposure_role")) or ""
            if role_text not in {item.value for item in ExposureRole}:
                allowed = ", ".join(item.value for item in ExposureRole)
                issues.append(
                    _issue(
                        path.name,
                        row,
                        "exposure_role",
                        "EXPOSURE_ROLE_INVALID",
                        f"allowed: {allowed}",
                    )
                )

            is_primary = _as_bool(item.get("is_primary"))
            if is_primary is None:
                issues.append(
                    _issue(
                        path.name, row, "is_primary", "BOOLEAN_INVALID", "expected true or false"
                    )
                )

            tier = _as_text(item.get("confidence_tier"))
            if tier not in CONFIDENCE_TIERS:
                issues.append(
                    _issue(
                        path.name,
                        row,
                        "confidence_tier",
                        "CONFIDENCE_TIER_INVALID",
                        "allowed: high, medium, low",
                    )
                )

            _check_url(path, row, "evidence_url", item.get("evidence_url"), issues=issues)
            _check_text(
                path, row, "evidence_note", item.get("evidence_note"), issues=issues, minimum=10
            )
            _check_review_status(
                path, row, "review_status", item.get("review_status"), strict=strict, issues=issues
            )

            key = (entity_id or "", taxonomy_text, hsn, role_text)
            previous = seen_keys.get(key)
            if previous is not None:
                issues.append(
                    _issue(
                        path.name,
                        row,
                        "hsn_code",
                        "DUPLICATE_KEY",
                        f"duplicate mapping key already at {previous}",
                    )
                )
            else:
                seen_keys[key] = f"{path.name}:{row}"

            if _as_text(item.get("review_status")) == ReviewStatus.HUMAN_VERIFIED.value:
                verified_count += 1

    if strict and verified_count < MIN_MAPPING_COUNT:
        issues.append(
            _issue(
                "hsn_to_entity",
                "-",
                "mappings",
                "MAPPING_COUNT",
                f"strict mode expects at least {MIN_MAPPING_COUNT} verified mappings, "
                f"found {verified_count}",
            )
        )
    return verified_count


# ---------------------------------------------------------------------------
# URL probing (explicit opt-in)
# ---------------------------------------------------------------------------


def probe_url(url: str) -> str | None:
    """Return a short failure description, or ``None`` when the URL is reachable.

    Only called when the operator passes ``--check-urls``. The rest of the
    validator stays offline.
    """
    request = urllib.request.Request(  # noqa: S310
        url,
        method="HEAD",
        headers={"User-Agent": "ArthaGraph-Registry-Validator/1.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
            status = getattr(response, "status", 200)
            if status >= 400:
                return f"HTTP {status}"
            return None
    except urllib.error.HTTPError as exc:
        if exc.code in _REACHABLE_HTTP_ERRORS:
            return None
        return f"HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return str(exc)


def _collect_urls(registry_dir: Path) -> list[str]:
    urls: set[str] = set()

    sector_path = registry_dir / "sectors.yaml"
    if sector_path.is_file():
        try:
            data = yaml.safe_load(sector_path.read_text(encoding="utf-8"))
        except yaml.YAMLError:
            data = None
        mapping = _as_mapping(data)
        if mapping is not None:
            for raw in _as_sequence(mapping.get("sectors")) or []:
                item = _as_mapping(raw)
                if item is None:
                    continue
                for candidate in _as_sequence(item.get("evidence_urls")) or []:
                    text = _as_text(candidate)
                    if text:
                        urls.add(text.strip())

    for path in _mapping_files(registry_dir):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError:
            continue
        mapping = _as_mapping(data)
        if mapping is None:
            continue
        for raw in _as_sequence(mapping.get("mappings")) or []:
            item = _as_mapping(raw)
            if item is None:
                continue
            text = _as_text(item.get("evidence_url"))
            if text:
                urls.add(text.strip())

    entities_path = registry_dir / "entities_nifty500.csv"
    if entities_path.is_file():
        with entities_path.open(newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                for field in ("website_url", "evidence_url"):
                    text = (row.get(field) or "").strip()
                    if text:
                        urls.add(text)

    concordance_path = registry_dir / "hsn_concordance.csv"
    if concordance_path.is_file():
        with concordance_path.open(newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                text = (row.get("source_url") or "").strip()
                if text:
                    urls.add(text)

    return sorted({_probe_target(url) for url in urls if _is_https_url(url)})


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def validate_registry(
    registry_dir: Path = DEFAULT_REGISTRY_DIR,
    *,
    strict: bool = False,
    check_urls: bool = False,
    url_probe: UrlProbe | None = None,
) -> list[Issue]:
    """Validate a registry tree and return every finding in deterministic order."""
    issues: list[Issue] = []
    root = registry_dir.resolve()

    if strict and not (root / "LICENSE-DATA").is_file():
        issues.append(
            _issue("LICENSE-DATA", "-", "", "FILE_MISSING", "ODbL data license text is required")
        )

    sector_ids = validate_sectors(root, strict=strict, issues=issues)
    entity_ids = validate_entities(root, strict=strict, sector_ids=sector_ids, issues=issues)
    validate_concordance(root, strict=strict, issues=issues)
    validate_mappings(root, strict=strict, entity_ids=entity_ids, issues=issues)

    if check_urls:
        probe = url_probe or probe_url
        for url in _collect_urls(root):
            failure = probe(url)
            if failure is not None:
                # A local trust-store failure is not evidence of a dead link.
                severity: Severity = (
                    "warning" if "CERTIFICATE_VERIFY_FAILED" in failure else "error"
                )
                issues.append(
                    _issue(
                        "registry",
                        "-",
                        "url",
                        "URL_UNREACHABLE",
                        f"{url} is unreachable ({failure})",
                        severity=severity,
                    )
                )

    return sorted(
        issues,
        key=lambda issue: (issue.path, issue.row, issue.field, issue.code, issue.message),
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate the ArthaGraph human-reviewed registry. Offline by default.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="reject ai_draft_needs_human_review rows and require the full verified dataset",
    )
    parser.add_argument(
        "--check-urls",
        action="store_true",
        help="opt in to HTTP reachability checks (network access; not used by just check)",
    )
    parser.add_argument(
        "--registry",
        type=Path,
        default=DEFAULT_REGISTRY_DIR,
        help="registry directory to validate (default: repository registry/)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    issues = validate_registry(
        args.registry,
        strict=args.strict,
        check_urls=args.check_urls,
    )
    errors = [issue for issue in issues if issue.severity == "error"]
    warnings = [issue for issue in issues if issue.severity == "warning"]

    mode = "strict" if args.strict else "advisory"
    print(f"registry: {args.registry.resolve()} ({mode})")
    for issue in issues:
        stream = sys.stderr if issue.severity == "error" else sys.stdout
        print(issue.render(), file=stream)
    print(f"errors: {len(errors)}  warnings: {len(warnings)}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
