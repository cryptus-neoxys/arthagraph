"""Load the human-verified sector registry and resolve raw NSDL labels.

The adapter never guesses a sector from a label. Every NSDL string must appear
in ``nsdl_labels`` in ``registry/sectors.yaml``; anything else fails loudly so
CI catches upstream taxonomy drift instead of dropping rows.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from arthagraph_contracts.models import CANONICAL_SECTOR_ID_PATTERN

SECTOR_REGISTRY_ENV = "ARTHAGRAPH_SECTOR_REGISTRY"
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SECTOR_REGISTRY_PATH = REPO_ROOT / "registry" / "sectors.yaml"
_SECTOR_ID_RE = re.compile(CANONICAL_SECTOR_ID_PATTERN)


class SectorRegistryError(ValueError):
    """Base error for an unusable or incomplete sector registry."""


class UnmappedSectorError(SectorRegistryError):
    """Raised when NSDL publishes sector labels absent from the registry."""

    def __init__(self, labels: Iterable[str], *, source: Path | None = None) -> None:
        self.labels = tuple(sorted({label for label in labels if label}))
        where = f" ({source})" if source is not None else ""
        joined = ", ".join(repr(label) for label in self.labels)
        super().__init__(
            f"unmapped NSDL sector label(s){where}: {joined}. "
            "Add each raw label to nsdl_labels in registry/sectors.yaml. "
            "The adapter refuses to drop or guess an unmapped sector."
        )


def normalize_label(label: str) -> str:
    """Normalise whitespace and case without weakening the match."""
    return " ".join(label.split()).casefold()


def default_sector_registry_path() -> Path:
    """Return the registry path, honouring the explicit environment override."""
    override = os.environ.get(SECTOR_REGISTRY_ENV)
    if override:
        return Path(override).expanduser()
    if DEFAULT_SECTOR_REGISTRY_PATH.is_file():
        return DEFAULT_SECTOR_REGISTRY_PATH
    working_tree = Path.cwd() / "registry" / "sectors.yaml"
    if working_tree.is_file():
        return working_tree
    return DEFAULT_SECTOR_REGISTRY_PATH


@dataclass(frozen=True, slots=True)
class SectorRegistry:
    """Immutable lookup from published NSDL labels to canonical sector IDs."""

    labels: Mapping[str, str]
    source: Path | None = None

    def __post_init__(self) -> None:
        if not self.labels:
            raise SectorRegistryError("sector registry contains no NSDL labels")
        for label, sector_id in self.labels.items():
            if not isinstance(label, str) or not label.strip():
                raise SectorRegistryError("sector registry contains an empty NSDL label")
            if not isinstance(sector_id, str) or _SECTOR_ID_RE.fullmatch(sector_id) is None:
                raise SectorRegistryError(
                    f"invalid sector_id {sector_id!r} for NSDL label {label!r}"
                )

    @classmethod
    def from_yaml(cls, path: Path | str) -> SectorRegistry:
        """Load a sectors YAML file in any supported registry layout."""
        registry_path = Path(path)
        if not registry_path.is_file():
            raise SectorRegistryError(
                f"sector registry not found: {registry_path}. "
                "Rendering NSDL sectors requires the human-verified "
                "registry/sectors.yaml file."
            )

        try:
            payload = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
        except OSError as exc:  # pragma: no cover - filesystem failure
            raise SectorRegistryError(f"cannot read sector registry {registry_path}") from exc
        except yaml.YAMLError as exc:
            raise SectorRegistryError(f"invalid YAML in sector registry {registry_path}") from exc

        labels: dict[str, str] = {}
        for row in _iter_registry_rows(payload, registry_path):
            sector_id = row.get("sector_id")
            if not isinstance(sector_id, str):
                raise SectorRegistryError(
                    f"sector registry row in {registry_path} is missing a string sector_id"
                )
            raw_labels = row.get("nsdl_labels", ())
            if isinstance(raw_labels, str):
                raw_labels = (raw_labels,)
            if not isinstance(raw_labels, (list, tuple)):
                raise SectorRegistryError(
                    f"sector {sector_id!r} has non-list nsdl_labels in {registry_path}"
                )

            for raw_label in raw_labels:
                if not isinstance(raw_label, str) or not raw_label.strip():
                    raise SectorRegistryError(
                        f"sector {sector_id!r} has an empty nsdl_labels entry in {registry_path}"
                    )
                key = normalize_label(raw_label)
                existing = labels.get(key)
                if existing is not None and existing != sector_id:
                    raise SectorRegistryError(
                        f"NSDL label {raw_label!r} maps to both {existing!r} and "
                        f"{sector_id!r} in {registry_path}"
                    )
                labels[key] = sector_id

        if not labels:
            raise SectorRegistryError(f"sector registry {registry_path} has no nsdl_labels")
        return cls(labels=labels, source=registry_path)

    def resolve(self, label: str) -> str:
        """Resolve one published label or raise :class:`UnmappedSectorError`."""
        sector_id = self.labels.get(normalize_label(label))
        if sector_id is None:
            raise UnmappedSectorError((label,), source=self.source)
        return sector_id

    def resolve_all(self, labels: Iterable[str]) -> dict[str, str]:
        """Resolve every label, reporting all drift in one exception."""
        resolved: dict[str, str] = {}
        missing: list[str] = []
        for label in labels:
            sector_id = self.labels.get(normalize_label(label))
            if sector_id is None:
                missing.append(label)
            else:
                resolved[label] = sector_id
        if missing:
            raise UnmappedSectorError(missing, source=self.source)
        return resolved


def load_sector_registry(path: Path | str | None = None) -> SectorRegistry:
    """Load an explicit registry path or the repository default."""
    return SectorRegistry.from_yaml(path if path is not None else default_sector_registry_path())


def _iter_registry_rows(payload: Any, path: Path) -> Iterator[Mapping[str, Any]]:
    if isinstance(payload, Mapping):
        rows = payload.get("sectors")
        if rows is None:
            # Accept an id-keyed mapping as well as the canonical list form.
            for sector_id, value in payload.items():
                if isinstance(value, Mapping):
                    yield {"sector_id": sector_id, **value}
                else:
                    yield {"sector_id": sector_id, "nsdl_labels": value}
            return
        payload = rows

    if not isinstance(payload, list):
        raise SectorRegistryError(
            f"sector registry {path} must be a list or contain a 'sectors' list"
        )

    for index, row in enumerate(payload):
        if not isinstance(row, Mapping):
            raise SectorRegistryError(f"sector registry entry {index} in {path} is not a mapping")
        yield row


__all__ = [
    "DEFAULT_SECTOR_REGISTRY_PATH",
    "SECTOR_REGISTRY_ENV",
    "SectorRegistry",
    "SectorRegistryError",
    "UnmappedSectorError",
    "default_sector_registry_path",
    "load_sector_registry",
    "normalize_label",
]
