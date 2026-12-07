"""Parsing, dynamic-header, and property tests for the AMFI monthly adapter."""

from __future__ import annotations

import re
import shutil
from decimal import Decimal
from pathlib import Path

import pytest
from arthagraph_contracts import Cadence, DataStatus, InstrumentClass
from arthagraph_contracts.models import (
    CANONICAL_SECTOR_ID_PATTERN,
    GRAND_TOTAL_KEY_PATTERN,
)
from hypothesis import given
from hypothesis import strategies as st

from adapters.amfi_monthly.parse import (
    AmfiParseError,
    classify_bucket,
    find_header_layout,
    infer_period_month,
    load_workbook,
    parse_number,
    parse_workbook,
)

PROVENANCE_ID = "prov:amfi_monthly:2025-04-30"


def _fact_map(result_rows: tuple[object, ...]) -> dict[tuple[str, InstrumentClass], object]:
    return {
        (fact.canonical_sector_id, fact.instrument_class): fact  # type: ignore[attr-defined]
        for fact in result_rows
    }


def test_standard_fixture_buckets_and_totals(standard_fixture: Path) -> None:
    result = parse_workbook(standard_fixture, PROVENANCE_ID)
    facts = _fact_map(result.rows)

    expected = {
        ("sec:amfi-debt", InstrumentClass.DEBT): (790.0, 80_500.0),
        ("sec:amfi-equity", InstrumentClass.EQUITY): (800.0, 160_000.0),
        ("sec:amfi-hybrid", InstrumentClass.HYBRID): (150.0, 25_000.0),
        ("sec:amfi-index", InstrumentClass.EQUITY): (100.0, 20_000.0),
        ("sec:amfi-etf", InstrumentClass.EQUITY): (75.0, 15_000.0),
        ("sec:amfi-etf", InstrumentClass.MONEY_MARKET): (50.0, 10_000.0),
        ("sec:amfi-sectoral", InstrumentClass.EQUITY): (200.0, 40_000.0),
    }
    assert set(facts) == set(expected)
    for key, (net_flow, aum) in expected.items():
        fact = facts[key]
        assert fact.net_flow_inr_cr == pytest.approx(net_flow)  # type: ignore[attr-defined]
        assert fact.auc_or_aum_inr_cr == pytest.approx(aum)  # type: ignore[attr-defined]
        assert fact.period_end_date.isoformat() == "2025-04-30"  # type: ignore[attr-defined]
        assert fact.cadence is Cadence.MONTHLY  # type: ignore[attr-defined]
        assert fact.source_id == "amfi_monthly"  # type: ignore[attr-defined]
        assert fact.data_status is DataStatus.FINAL  # type: ignore[attr-defined]
        assert fact.provenance_id == PROVENANCE_ID  # type: ignore[attr-defined]

    assert result.published_grand_totals == {
        "export:amfi_grand_total_net_inflow:value_inr_cr": 2165.0,
        "export:amfi_grand_total_aum:value_inr_cr": 350_500.0,
        "export:amfi_fund_of_funds_domestic_net_inflow:value_inr_cr": 25.0,
        "export:amfi_fund_of_funds_domestic_aum:value_inr_cr": 3000.0,
        "export:amfi_sip_contribution:value_inr_cr": 26_000.0,
    }
    assert result.skipped_row_count == 0
    assert all(
        re.fullmatch(GRAND_TOTAL_KEY_PATTERN, key) is not None
        for key in result.published_grand_totals
    )


def test_shifted_merged_headers_and_multi_class_buckets(shifted_fixture: Path) -> None:
    result = parse_workbook(shifted_fixture, PROVENANCE_ID)
    facts = _fact_map(result.rows)

    expected = {
        ("sec:amfi-debt", InstrumentClass.DEBT): (980.0, 51_000.0),
        ("sec:amfi-equity", InstrumentClass.EQUITY): (700.0, 80_000.0),
        ("sec:amfi-hybrid", InstrumentClass.HYBRID): (300.0, 22_000.0),
        ("sec:amfi-index", InstrumentClass.EQUITY): (150.0, 12_000.0),
        ("sec:amfi-index", InstrumentClass.DEBT): (50.0, 6000.0),
        ("sec:amfi-etf", InstrumentClass.EQUITY): (200.0, 25_000.0),
        ("sec:amfi-etf", InstrumentClass.DEBT): (50.0, 7000.0),
        ("sec:amfi-etf", InstrumentClass.MONEY_MARKET): (80.0, 9000.0),
        ("sec:amfi-sectoral", InstrumentClass.EQUITY): (500.0, 35_000.0),
        ("sec:amfi-sectoral", InstrumentClass.DEBT): (100.0, 5000.0),
    }
    assert set(facts) == set(expected)
    for key, (net_flow, aum) in expected.items():
        assert facts[key].net_flow_inr_cr == pytest.approx(net_flow)  # type: ignore[attr-defined]
        assert facts[key].auc_or_aum_inr_cr == pytest.approx(aum)  # type: ignore[attr-defined]

    assert result.published_grand_totals["export:amfi_sip_contribution:value_inr_cr"] == 31_000.0
    assert all(
        re.fullmatch(GRAND_TOTAL_KEY_PATTERN, key) is not None
        for key in result.published_grand_totals
    )


def test_header_layout_uses_shifted_columns(shifted_fixture: Path) -> None:
    workbook = load_workbook(shifted_fixture)
    rows = [list(row) for row in workbook.get_sheet_by_name("MCR_MonthlyReport").to_python()]
    layout = find_header_layout(rows)
    assert layout is not None
    assert layout.row_index == 2
    assert layout.category_col == 2
    assert layout.net_flow_col == 5
    assert layout.aum_col == 6
    assert layout.average_aum_col == 7


def test_period_inference_from_title(standard_fixture: Path) -> None:
    workbook = load_workbook(standard_fixture)
    rows = [list(row) for row in workbook.get_sheet_by_name("Apr 25").to_python()]
    assert infer_period_month(standard_fixture, "Apr 25", rows).isoformat() == "2025-04-01"


def test_zip_payload_with_xls_extension_is_read(standard_fixture: Path, tmp_path: Path) -> None:
    disguised = tmp_path / "amapr2025repo.xls"
    shutil.copyfile(standard_fixture, disguised)
    result = parse_workbook(disguised, PROVENANCE_ID)
    assert result.rows
    assert result.rows[0].period_end_date.isoformat() == "2025-04-30"


def test_revised_filename_marks_rows_revised(standard_fixture: Path, tmp_path: Path) -> None:
    revised = tmp_path / "amapr2025reporevised.xlsx"
    shutil.copyfile(standard_fixture, revised)
    result = parse_workbook(revised, PROVENANCE_ID)
    assert result.rows
    assert all(fact.data_status is DataStatus.REVISED for fact in result.rows)


def test_parsing_is_deterministic(standard_fixture: Path) -> None:
    first = parse_workbook(standard_fixture, PROVENANCE_ID)
    second = parse_workbook(standard_fixture, PROVENANCE_ID)
    assert first.rows == second.rows
    assert first.published_grand_totals == second.published_grand_totals
    assert first.warnings == second.warnings
    assert first.skipped_row_count == second.skipped_row_count


def test_missing_fixture_raises(tmp_path: Path) -> None:
    with pytest.raises(AmfiParseError):
        parse_workbook(tmp_path / "does-not-exist.xlsx", PROVENANCE_ID)


def test_classify_bucket_priorities() -> None:
    assert classify_bucket("Open ended Schemes", "Hybrid Schemes", "Equity Savings Fund") == (
        "hybrid",
        InstrumentClass.HYBRID,
    )
    assert classify_bucket("Open ended Schemes", "Debt Schemes", "Sectoral Fund") == (
        "sectoral",
        InstrumentClass.DEBT,
    )
    assert classify_bucket("Open ended Schemes", "Equity Schemes", "Thematic Fund") == (
        "sectoral",
        InstrumentClass.EQUITY,
    )
    assert classify_bucket("Open ended Schemes", "Other Schemes", "GOLD ETF") == (
        "etf",
        InstrumentClass.MONEY_MARKET,
    )
    assert classify_bucket("Open ended Schemes", "Index Funds", "Debt Funds") == (
        "index",
        InstrumentClass.DEBT,
    )
    assert classify_bucket("Open ended Schemes", "Other Schemes", "Fund of funds overseas") is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1,234.50", Decimal("1234.50")),
        ("(1,234.50)", Decimal("-1234.50")),
        ("Rs. 1,234.50 crore", Decimal("1234.50")),
        ("-", None),
        ("", None),
        ("n/a", None),
        (None, None),
        (True, None),
        (12.5, Decimal("12.5")),
    ],
)
def test_parse_number_examples(raw: object, expected: Decimal | None) -> None:
    assert parse_number(raw) == expected


@given(st.integers(min_value=-(10**9), max_value=10**9))
def test_parse_number_integer_round_trip(value: int) -> None:
    assert parse_number(str(value)) == Decimal(value)


@given(st.floats(allow_nan=False, allow_infinity=False, width=32))
def test_parse_number_float_round_trip(value: float) -> None:
    parsed = parse_number(repr(value))
    assert parsed is None or parsed == Decimal(repr(value))


@given(
    title_rows=st.integers(min_value=0, max_value=3),
    column_offset=st.integers(min_value=0, max_value=4),
)
def test_header_detection_survives_shifted_columns(
    title_rows: int,
    column_offset: int,
) -> None:
    header = [
        "",
        "",
        "Scheme Category",
        "No. of Schemes",
        "Funds Mobilized",
        "Net Inflow (+ve)/Outflow (-ve) for the month (INR in crore)",
        "Net Assets Under Management as on month end (INR in crore)",
        "Average Net Assets Under Management for the month (INR in crore)",
    ]
    shifted_header = [""] * column_offset + header
    rows = [["Monthly Report for the month of April 2025"] + [""] * 9 for _ in range(title_rows)]
    rows.append(shifted_header)

    layout = find_header_layout(rows)
    assert layout is not None
    assert layout.row_index == title_rows
    assert layout.category_col == column_offset + 2
    assert layout.net_flow_col == column_offset + 5
    assert layout.aum_col == column_offset + 6
    assert layout.average_aum_col == column_offset + 7


@given(
    section=st.sampled_from(
        [
            "Debt Schemes",
            "Equity Schemes",
            "Hybrid Schemes",
            "Index Funds",
            "Exchange Traded Funds (ETFs)",
            "Other Schemes",
            "Life Cycle Funds",
        ]
    ),
    name=st.sampled_from(
        [
            "Liquid Fund",
            "Large Cap Fund",
            "Sectoral Fund",
            "Thematic Fund",
            "Equity ETF",
            "Debt ETF",
            "Gold ETF",
            "Equity Savings Fund",
            "Fund of funds overseas",
        ]
    ),
)
def test_classify_bucket_returns_valid_sector_ids(section: str, name: str) -> None:
    result = classify_bucket("Open ended Schemes", section, name)
    if result is None:
        return
    bucket, instrument = result
    assert re.fullmatch(CANONICAL_SECTOR_ID_PATTERN, f"sec:amfi-{bucket}") is not None
    assert isinstance(instrument, InstrumentClass)
