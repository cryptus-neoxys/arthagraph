"""Load the human-reviewed registry for pipeline compilation.

The registry is metadata, not a data source. This module only reads CSV and YAML
files; it never rewrites them and it deliberately tolerates a blank ``cin`` column
because several statutory and PAN-only entities legitimately have no CIN.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from arthagraph_contracts.models import (
    HS_2026_EFFECTIVE_FROM,
    ConcordanceChange,
    HsTaxonomy,
    normalize_hsn_code,
)

AMFI_BUCKETS: tuple[str, ...] = (
    "debt",
    "equity",
    "hybrid",
    "index",
    "etf",
    "sectoral",
)
AMFI_SECTOR_IDS: frozenset[str] = frozenset(f"sec:amfi-{bucket}" for bucket in AMFI_BUCKETS)

_HSN_RE = re.compile(r"^\d{8}$")


class RegistryError(ValueError):
    """Raised when the registry cannot be read consistently."""


@dataclass(frozen=True, slots=True)
class SectorRecord:
    sector_id: str
    canonical_name: str
    slug: str
    description: str
    parent_sector_id: str | None
    aliases: tuple[str, ...]
    nsdl_labels: tuple[str, ...]
    amfi_labels: tuple[str, ...]
    taxonomy_version: str
    review_status: str
    evidence_urls: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class EntityRecord:
    entity_id: str
    isin: str
    legal_name: str
    display_name: str
    slug: str
    nse_symbol: str | None
    bse_scrip_code: str | None
    cin: str | None
    lei: str | None
    wikidata_qid: str | None
    sector_ids: tuple[str, ...]
    listing_status: str
    website_url: str | None
    evidence_url: str
    review_status: str
    aliases: tuple[str, ...] = ()

    @property
    def primary_sector_id(self) -> str:
        return self.sector_ids[0]


@dataclass(frozen=True, slots=True)
class ConcordanceRow:
    from_taxonomy: str
    from_hsn_code: str
    to_taxonomy: str
    to_hsn_code: str | None
    change_type: str
    effective_from: str
    from_unit_code: str | None
    to_unit_code: str | None
    unit_code_changed: bool
    notes: str
    source_url: str
    review_status: str


@dataclass(frozen=True, slots=True)
class HsnMapping:
    entity_id: str
    hs_taxonomy: str
    hsn_code: str
    exposure_role: str
    is_primary: bool
    confidence: float
    evidence_url: str
    evidence_note: str
    review_status: str


@dataclass(slots=True)
class Registry:
    sectors: dict[str, SectorRecord] = field(default_factory=dict)
    entities: dict[str, EntityRecord] = field(default_factory=dict)
    concordance: tuple[ConcordanceRow, ...] = ()
    mappings: tuple[HsnMapping, ...] = ()
    sector_hsn_codes: dict[str, tuple[str, ...]] = field(default_factory=dict)
    entity_hsn_codes: dict[str, tuple[str, ...]] = field(default_factory=dict)
    nsdl_label_to_sector: dict[str, str] = field(default_factory=dict)
    amfi_label_to_sector: dict[str, str] = field(default_factory=dict)

    @property
    def sector_ids(self) -> frozenset[str]:
        return frozenset(self.sectors)

    def current_hsn_codes(self, hsn_code: str) -> tuple[str, ...]:
        """Return the 2026 successors for an HS code, or the code itself."""
        successors = {
            row.to_hsn_code
            for row in self.concordance
            if row.from_hsn_code == hsn_code
            and row.to_hsn_code
            and row.to_taxonomy == HsTaxonomy.ITC_HS_2026.value
        }
        return tuple(sorted(successors)) if successors else (hsn_code,)

    def sector_hsns(self, sector_id: str) -> tuple[str, ...]:
        return self.sector_hsn_codes.get(sector_id, ())

    def entities_in_sector(self, sector_id: str) -> tuple[EntityRecord, ...]:
        return tuple(
            sorted(
                (entity for entity in self.entities.values() if sector_id in entity.sector_ids),
                key=lambda entity: (entity.display_name.casefold(), entity.entity_id),
            )
        )


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _optional(value: Any) -> str | None:
    text = _text(value)
    return text or None


def _tuple(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,) if value.strip() else ()
    return tuple(str(item).strip() for item in value if str(item).strip())


def _confidence(tier: str) -> float:
    return {"high": 0.9, "medium": 0.65, "low": 0.4}.get(tier.casefold(), 0.5)


def _read_sectors(path: Path) -> tuple[dict[str, SectorRecord], dict[str, str], dict[str, str]]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    rows = payload.get("sectors") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise RegistryError(f"{path}: expected a 'sectors' list")

    sectors: dict[str, SectorRecord] = {}
    nsdl: dict[str, str] = {}
    amfi: dict[str, str] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise RegistryError(f"{path}: sector rows must be mappings")
        sector_id = _text(row.get("sector_id"))
        if not sector_id.startswith("sec:"):
            raise RegistryError(f"{path}: invalid sector id {sector_id!r}")
        record = SectorRecord(
            sector_id=sector_id,
            canonical_name=_text(row.get("canonical_name")),
            slug=_text(row.get("slug")),
            description=_text(row.get("description")),
            parent_sector_id=_optional(row.get("parent_sector_id")),
            aliases=_tuple(row.get("aliases")),
            nsdl_labels=_tuple(row.get("nsdl_labels")),
            amfi_labels=_tuple(row.get("amfi_labels")),
            taxonomy_version=_text(row.get("taxonomy_version")),
            review_status=_text(row.get("review_status")),
            evidence_urls=_tuple(row.get("evidence_urls")),
        )
        sectors[sector_id] = record
        for label in record.nsdl_labels:
            nsdl[label.casefold().strip()] = sector_id
        for label in record.amfi_labels:
            amfi[label.casefold().strip()] = sector_id
    return sectors, nsdl, amfi


def _read_entities(path: Path) -> dict[str, EntityRecord]:
    entities: dict[str, EntityRecord] = {}
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            entity_id = _text(row.get("entity_id"))
            if not entity_id:
                raise RegistryError(f"{path}: entity row without entity_id")
            secondary = _text(row.get("secondary_sector_ids"))
            extra = [
                part.strip()
                for chunk in secondary.split("|")
                for part in chunk.split(",")
                if part.strip()
            ]
            sector_ids = tuple(
                part for part in (row.get("canonical_sector_id"), *extra) if part and part.strip()
            )
            if not sector_ids:
                raise RegistryError(f"{path}: entity {entity_id} has no sector")
            entities[entity_id] = EntityRecord(
                entity_id=entity_id,
                isin=_text(row.get("isin")),
                legal_name=_text(row.get("legal_name")),
                display_name=_text(row.get("display_name")),
                slug=_text(row.get("slug")),
                nse_symbol=_optional(row.get("nse_symbol")),
                bse_scrip_code=_optional(row.get("bse_scrip_code")),
                cin=_optional(row.get("cin")),
                lei=_optional(row.get("lei")),
                wikidata_qid=_optional(row.get("wikidata_qid")),
                sector_ids=sector_ids,
                listing_status=_text(row.get("listing_status")),
                website_url=_optional(row.get("website_url")),
                evidence_url=_text(row.get("evidence_url")),
                review_status=_text(row.get("review_status")),
            )
    return entities


def _read_concordance(path: Path) -> tuple[ConcordanceRow, ...]:
    if not path.exists():
        return ()
    rows: list[ConcordanceRow] = []
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            from_hsn = _text(row.get("from_hsn_code"))
            to_hsn = _optional(row.get("to_hsn_code"))
            try:
                from_hsn = normalize_hsn_code(from_hsn)
                if to_hsn is not None:
                    to_hsn = normalize_hsn_code(to_hsn)
            except ValueError as exc:
                raise RegistryError(f"{path}: invalid HSN code: {exc}") from exc
            changed = _text(row.get("unit_code_changed")).casefold()
            rows.append(
                ConcordanceRow(
                    from_taxonomy=_text(row.get("from_taxonomy")),
                    from_hsn_code=from_hsn,
                    to_taxonomy=_text(row.get("to_taxonomy")),
                    to_hsn_code=to_hsn,
                    change_type=_text(row.get("change_type")),
                    effective_from=_text(row.get("effective_from")),
                    from_unit_code=_optional(row.get("from_unit_code")),
                    to_unit_code=_optional(row.get("to_unit_code")),
                    unit_code_changed=changed in {"true", "1", "yes"},
                    notes=_text(row.get("notes")),
                    source_url=_text(row.get("source_url")),
                    review_status=_text(row.get("review_status")),
                )
            )
    return tuple(rows)


def _read_mappings(root: Path) -> tuple[HsnMapping, ...]:
    if not root.is_dir():
        return ()
    mappings: list[HsnMapping] = []
    for path in sorted(root.rglob("*.yaml")) + sorted(root.rglob("*.yml")):
        payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        rows = payload.get("mappings") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            hsn_code = _text(row.get("hsn_code"))
            if not _HSN_RE.fullmatch(hsn_code):
                try:
                    hsn_code = normalize_hsn_code(hsn_code)
                except ValueError as exc:
                    raise RegistryError(f"{path}: invalid HSN code {hsn_code!r}") from exc
            mappings.append(
                HsnMapping(
                    entity_id=_text(row.get("entity_id")),
                    hs_taxonomy=_text(row.get("hs_taxonomy")),
                    hsn_code=hsn_code,
                    exposure_role=_text(row.get("exposure_role")),
                    is_primary=bool(row.get("is_primary")),
                    confidence=_confidence(_text(row.get("confidence_tier"))),
                    evidence_url=_text(row.get("evidence_url")),
                    evidence_note=_text(row.get("evidence_note")),
                    review_status=_text(row.get("review_status")),
                )
            )
    return tuple(mappings)


def load_registry(registry_dir: Path | str) -> Registry:
    """Load sectors, entities, concordance, and HSN mappings."""
    root = Path(registry_dir)
    if not root.is_dir():
        raise RegistryError(f"registry directory not found: {root}")

    sectors, nsdl, amfi = _read_sectors(root / "sectors.yaml")
    entities = _read_entities(root / "entities_nifty500.csv")
    concordance = _read_concordance(root / "hsn_concordance.csv")
    mappings = _read_mappings(root / "hsn_to_entity")

    registry = Registry(
        sectors=sectors,
        entities=entities,
        concordance=concordance,
        mappings=mappings,
        nsdl_label_to_sector=nsdl,
        amfi_label_to_sector=amfi,
    )

    sector_hsns: dict[str, set[str]] = {sector_id: set() for sector_id in sectors}
    entity_hsns: dict[str, set[str]] = {entity_id: set() for entity_id in entities}
    for mapping in mappings:
        entity = entities.get(mapping.entity_id)
        if entity is None:
            raise RegistryError(
                f"mapping references unknown entity {mapping.entity_id!r} in {mapping.hsn_code}"
            )
        current = registry.current_hsn_codes(mapping.hsn_code)
        entity_hsns.setdefault(mapping.entity_id, set()).update(current)
        for sector_id in entity.sector_ids:
            sector_hsns.setdefault(sector_id, set()).update(current)

    registry.sector_hsn_codes = {
        sector_id: tuple(sorted(codes)) for sector_id, codes in sector_hsns.items()
    }
    registry.entity_hsn_codes = {
        entity_id: tuple(sorted(codes)) for entity_id, codes in entity_hsns.items()
    }
    return registry


def sector_hsns_for_taxonomy(
    registry: Registry,
    sector_id: str,
    taxonomy: HsTaxonomy = HsTaxonomy.ITC_HS_2026,
) -> tuple[str, ...]:
    """Return sector HSN codes valid for a taxonomy, including 2026 successors."""
    if taxonomy is HsTaxonomy.ITC_HS_2026:
        return registry.sector_hsns(sector_id)
    return tuple(
        code
        for code in registry.sector_hsns(sector_id)
        if any(
            row.from_hsn_code == code and row.from_taxonomy == taxonomy.value
            for row in registry.concordance
        )
        or registry.current_hsn_codes(code) == (code,)
    )


def taxonomy_for_month(month: Any) -> HsTaxonomy:
    """Return the ITC-HS edition for a first-of-month date."""
    return (
        HsTaxonomy.ITC_HS_2026
        if getattr(month, "year", 0) and str(month) >= HS_2026_EFFECTIVE_FROM.isoformat()
        else HsTaxonomy.ITC_HS_2022
    )


def concordance_change_type(row: ConcordanceRow) -> ConcordanceChange:
    """Return a typed change type, defaulting to ``introduced`` for new rows."""
    try:
        return ConcordanceChange(row.change_type)
    except ValueError:
        return ConcordanceChange.INTRODUCED


def is_hsn_code(value: str) -> bool:
    return bool(_HSN_RE.fullmatch(value))


__all__ = [
    "AMFI_BUCKETS",
    "AMFI_SECTOR_IDS",
    "ConcordanceRow",
    "EntityRecord",
    "HsnMapping",
    "Registry",
    "RegistryError",
    "SectorRecord",
    "concordance_change_type",
    "is_hsn_code",
    "load_registry",
    "sector_hsns_for_taxonomy",
    "taxonomy_for_month",
]
