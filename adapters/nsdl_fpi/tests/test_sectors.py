"""Sector registry loading and drift-detection tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from adapters.nsdl_fpi.sectors import (
    SectorRegistry,
    SectorRegistryError,
    UnmappedSectorError,
    load_sector_registry,
    normalize_label,
)

from .conftest import TEST_REGISTRY


def test_registry_resolves_published_labels() -> None:
    registry = load_sector_registry(TEST_REGISTRY)

    assert registry.resolve("Information Technology") == "sec:information-technology"
    assert registry.resolve("  information   technology ") == "sec:information-technology"
    assert registry.resolve("Media, Entertainment & Publication") == (
        "sec:media-entertainment-publication"
    )


def test_registry_reports_every_unmapped_label_at_once() -> None:
    registry = load_sector_registry(TEST_REGISTRY)

    with pytest.raises(UnmappedSectorError) as excinfo:
        registry.resolve_all(["Chemicals", "IT Services & Software", "Crypto & Tokens"])

    message = str(excinfo.value)
    assert "IT Services & Software" in message
    assert "Crypto & Tokens" in message
    assert "Chemicals" not in message
    assert excinfo.value.labels == ("Crypto & Tokens", "IT Services & Software")


def test_duplicate_label_for_two_sectors_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "sectors.yaml"
    path.write_text(
        """
sectors:
  - sector_id: sec:chemicals
    nsdl_labels: [Chemicals]
  - sector_id: sec:healthcare
    nsdl_labels: [Chemicals]
""",
        encoding="utf-8",
    )

    with pytest.raises(SectorRegistryError, match="maps to both"):
        SectorRegistry.from_yaml(path)


def test_id_keyed_registry_layout_is_supported(tmp_path: Path) -> None:
    path = tmp_path / "sectors.yaml"
    path.write_text(
        """
sec:chemicals:
  nsdl_labels: [Chemicals]
sec:healthcare:
  nsdl_labels: [Healthcare]
""",
        encoding="utf-8",
    )

    registry = SectorRegistry.from_yaml(path)
    assert registry.resolve("Healthcare") == "sec:healthcare"


def test_missing_registry_fails_loudly(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist.yaml"

    with pytest.raises(SectorRegistryError, match=r"registry/sectors\.yaml"):
        load_sector_registry(missing)


def test_invalid_sector_id_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "sectors.yaml"
    path.write_text(
        """
sectors:
  - sector_id: chemicals
    nsdl_labels: [Chemicals]
""",
        encoding="utf-8",
    )

    with pytest.raises(SectorRegistryError, match="invalid sector_id"):
        SectorRegistry.from_yaml(path)


def test_normalize_label_is_not_fuzzy() -> None:
    assert normalize_label("  Oil,  Gas & Fuels ") == "oil, gas & fuels"
    assert normalize_label("Oil and Gas") != normalize_label("Oil & Gas")
