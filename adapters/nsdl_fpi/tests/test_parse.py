"""Parser tests for NSDL fortnightly sector-wise FPI reports."""

from __future__ import annotations

import string
from pathlib import Path

import pytest
import yaml
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from adapters.nsdl_fpi.constants import LICENSE_TAG, SOURCE_ID
from adapters.nsdl_fpi.parse import (
    RECONCILIATION_TOLERANCE,
    ParseError,
    UnmappedSectorError,
    parse_report,
    parse_report_html,
    reconciliation_errors,
)
from adapters.nsdl_fpi.sectors import normalize_label

from .conftest import (
    DRIFT_FIXTURE,
    REPORT_PERIOD_END,
    STANDARD_FIXTURE,
    TEST_REGISTRY,
    auc_components,
    build_report_html,
    net_components,
)

PROVENANCE_ID = "prov:nsdl_fpi_sectoral:2026-11-30"
INSTRUMENT_CLASSES = {"equity", "debt", "hybrid"}
KNOWN_LABELS = (
    "Automobile and Auto Components",
    "Capital Goods",
    "Chemicals",
    "Construction",
    "Information Technology",
    "Financial Services",
)


def test_standard_fixture_produces_typed_facts() -> None:
    result = parse_report(STANDARD_FIXTURE, PROVENANCE_ID, sector_registry=TEST_REGISTRY)

    assert len(result.rows) == 24 * 3
    assert result.skipped_row_count == 0
    assert {row.instrument_class.value for row in result.rows} == INSTRUMENT_CLASSES
    assert {row.source_id for row in result.rows} == {SOURCE_ID}
    assert {row.period_end_date for row in result.rows} == {REPORT_PERIOD_END}
    assert {row.data_status.value for row in result.rows} == {"provisional"}
    assert {row.cadence.value for row in result.rows} == {"fortnightly"}
    assert {row.provenance_id for row in result.rows} == {PROVENANCE_ID}
    assert all(row.auc_or_aum_inr_cr is not None for row in result.rows)
    assert "Grand Total" not in {row.canonical_sector_id for row in result.rows}


def test_grand_total_is_stripped_from_facts_and_published_as_totals() -> None:
    result = parse_report(STANDARD_FIXTURE, PROVENANCE_ID, sector_registry=TEST_REGISTRY)

    assert len(result.published_grand_totals) == 8
    assert result.published_grand_totals[
        "import:fpi_equity_net_flow_2026_11_30:value_inr_cr"
    ] == pytest.approx(72_198.0)
    assert result.published_grand_totals[
        "import:fpi_debt_net_flow_2026_11_30:value_inr_cr"
    ] == pytest.approx(168.0)
    assert result.published_grand_totals[
        "import:fpi_hybrid_net_flow_2026_11_30:value_inr_cr"
    ] == pytest.approx(29.0)
    assert result.published_grand_totals[
        "import:fpi_reported_auc_2026_11_30:value_inr_cr"
    ] == pytest.approx(8_159_402.0)
    assert all(
        key.startswith("import:fpi_") and key.endswith(":value_inr_cr")
        for key in result.published_grand_totals
    )
    assert result.warnings and "mutual-fund or AIF" in result.warnings[0]


def test_reconciliation_stays_within_five_basis_points() -> None:
    result = parse_report(STANDARD_FIXTURE, PROVENANCE_ID, sector_registry=TEST_REGISTRY)

    errors = reconciliation_errors(result)
    assert errors, "expected modelled class totals to be checked"
    assert max(errors.values()) <= RECONCILIATION_TOLERANCE
    assert not any("reconciliation drift" in warning for warning in result.warnings)


def test_parsing_is_deterministic() -> None:
    first = parse_report(STANDARD_FIXTURE, PROVENANCE_ID, sector_registry=TEST_REGISTRY)
    second = parse_report(STANDARD_FIXTURE, PROVENANCE_ID, sector_registry=TEST_REGISTRY)

    assert first == second
    assert [row.model_dump_json() for row in first.rows] == [
        row.model_dump_json() for row in second.rows
    ]
    assert dict(first.published_grand_totals) == dict(second.published_grand_totals)


def test_renamed_sector_fails_loudly() -> None:
    with pytest.raises(UnmappedSectorError) as excinfo:
        parse_report(DRIFT_FIXTURE, PROVENANCE_ID, sector_registry=TEST_REGISTRY)

    message = str(excinfo.value)
    assert "IT Services & Software" in message
    assert "registry/sectors.yaml" in message
    assert "refuses to drop or guess" in message


def test_renamed_sector_is_accepted_once_registry_has_the_label(tmp_path: Path) -> None:
    payload = yaml.safe_load(TEST_REGISTRY.read_text(encoding="utf-8"))
    for row in payload["sectors"]:
        if row["sector_id"] == "sec:information-technology":
            row["nsdl_labels"].append("IT Services & Software")
    registry = tmp_path / "sectors.yaml"
    registry.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")

    result = parse_report(DRIFT_FIXTURE, PROVENANCE_ID, sector_registry=registry)

    assert len(result.rows) == 72
    assert "sec:information-technology" in {row.canonical_sector_id for row in result.rows}


def test_license_tag_matches_contract() -> None:
    assert LICENSE_TAG == "Upstream-Attributed-NonCommercial-Research"


def test_missing_grand_total_is_an_error() -> None:
    html = STANDARD_FIXTURE.read_text(encoding="utf-8").replace("Grand Total", "Total")
    with pytest.raises(ParseError, match="Grand Total"):
        parse_report_html(html, PROVENANCE_ID, sector_registry=TEST_REGISTRY)


@st.composite
def report_cases(draw: st.DrawFn) -> list[tuple[str, tuple[int, ...], tuple[int, ...]]]:
    labels = draw(
        st.lists(
            st.sampled_from(KNOWN_LABELS),
            min_size=1,
            max_size=5,
            unique=True,
        )
    )
    cases: list[tuple[str, tuple[int, ...], tuple[int, ...]]] = []
    for label in labels:
        net = net_components(
            draw(st.integers(min_value=-1_000_000, max_value=1_000_000)),
            (
                draw(st.integers(min_value=-500_000, max_value=500_000)),
                draw(st.integers(min_value=-500_000, max_value=500_000)),
                draw(st.integers(min_value=-500_000, max_value=500_000)),
            ),
            draw(st.integers(min_value=-500_000, max_value=500_000)),
        )
        auc = auc_components(
            draw(st.integers(min_value=0, max_value=10_000_000)),
            (
                draw(st.integers(min_value=0, max_value=5_000_000)),
                draw(st.integers(min_value=0, max_value=5_000_000)),
                draw(st.integers(min_value=0, max_value=5_000_000)),
            ),
            draw(st.integers(min_value=0, max_value=5_000_000)),
        )
        cases.append((label, net, auc))
    return cases


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(rows=report_cases())
def test_hypothesis_reconciliation_and_determinism(
    rows: list[tuple[str, tuple[int, ...], tuple[int, ...]]],
) -> None:
    html = build_report_html(rows)

    first = parse_report_html(html, PROVENANCE_ID, sector_registry=TEST_REGISTRY)
    second = parse_report_html(html, PROVENANCE_ID, sector_registry=TEST_REGISTRY)

    assert first == second
    assert len(first.rows) == len(rows) * 3
    errors = reconciliation_errors(first)
    assert errors
    assert max(errors.values()) <= RECONCILIATION_TOLERANCE
    assert all(row.period_end_date == REPORT_PERIOD_END for row in first.rows)
    assert {row.instrument_class.value for row in first.rows} == INSTRUMENT_CLASSES


@settings(max_examples=25, deadline=None)
@given(
    label=st.text(alphabet=string.ascii_letters + " &,.-/", min_size=1, max_size=24).filter(
        lambda value: bool(value.strip())
    )
)
def test_hypothesis_unknown_sector_fails_loudly(label: str) -> None:
    if normalize_label(label) in {normalize_label(candidate) for candidate in KNOWN_LABELS}:
        return
    html = build_report_html(
        [
            (
                label,
                net_components(1, (2, 3, 4), 5),
                auc_components(10, (20, 30, 40), 50),
            )
        ]
    )

    with pytest.raises(UnmappedSectorError) as excinfo:
        parse_report_html(html, PROVENANCE_ID, sector_registry=TEST_REGISTRY)
    assert " ".join(label.split()) in str(excinfo.value)
