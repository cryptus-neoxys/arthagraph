"""Parser tests for the TradeStat MEIDB adapter."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from arthagraph_contracts.models import DataStatus, FlowDirection, HsTaxonomy, UnitCode

from adapters.tradestat_meidb.parse import (
    ReportKind,
    implied_unit_price_usd,
    parse_artifact,
    parse_decimal,
    parse_portal_stamp,
    taxonomy_for_period,
)

from .conftest import FIXTURES, fixture_path


def parse_manifest(name: str, provenance_id: str = "prov:tradestat-2026-03"):
    return parse_artifact(FIXTURES / name, provenance_id)


def fact_by_key(result, hsn_code: str, partner: str, flow: FlowDirection = FlowDirection.EXPORT):
    for row in result.rows:
        if row.hsn_code == hsn_code and row.partner_iso2 == partner and row.flow_direction is flow:
            return row
    raise AssertionError(f"missing fact {hsn_code}/{partner}/{flow.value}")


# ---------------------------------------------------------------------------
# Manifest parsing
# ---------------------------------------------------------------------------


def test_export_march_manifest_emits_world_facts_and_totals() -> None:
    result = parse_manifest("manifest_export_2026-03.json")

    assert len(result.rows) == 7
    assert result.published_grand_totals == {
        "export:all:quantity": 1500.0,
        "export:all:value_inr_cr": 1670.0,
        "export:all:value_usd_mn": 200.0,
        "export:hsn_29420090:value_inr_cr": 668.0,
        "export:hsn_29420090:value_usd_mn": 80.0,
    }
    assert result.skipped_row_count == 2  # UNSPECIFIED rows on both partner pages

    world = fact_by_key(result, "29339990", "WL")
    assert world.period_month == date(2026, 3, 1)
    assert world.hs_taxonomy is HsTaxonomy.ITC_HS_2022
    assert world.value_usd_mn == 100.0
    assert world.value_inr_cr == 835.0
    assert world.quantity == 1000.0
    assert world.unit_code is UnitCode.KGM
    assert world.implied_unit_price_usd == 100_000.0
    assert world.data_status is DataStatus.REVISED
    assert world.provenance_id == "prov:tradestat-2026-03"


def test_duplicate_commodity_descriptions_remain_distinct_codes() -> None:
    result = parse_manifest("manifest_export_2026-04.json")
    first = fact_by_key(result, "29339990", "WL")
    second = fact_by_key(result, "29339991", "WL")

    assert first.hsn_code != second.hsn_code
    assert first.value_usd_mn == 130.0
    assert second.value_usd_mn == 60.0
    keys = {
        (row.period_month, row.hs_taxonomy, row.hsn_code, row.flow_direction, row.partner_iso2)
        for row in result.rows
    }
    assert len(keys) == len(result.rows)


def test_grand_total_rows_never_become_facts() -> None:
    result = parse_manifest("manifest_export_2026-03.json")

    assert all(row.partner_iso2 != "IN" for row in result.rows)
    assert all(row.hsn_code for row in result.rows)
    assert all(row.value_usd_mn is not None for row in result.rows)
    assert "export:all:value_usd_mn" in result.published_grand_totals
    assert not any("india" in row.hsn_code.casefold() for row in result.rows)


def test_zero_quantity_rows_keep_zero_and_no_implied_price() -> None:
    march = parse_manifest("manifest_export_2026-03.json")
    april = parse_manifest("manifest_export_2026-04.json")

    march_zero = fact_by_key(march, "84713010", "WL")
    april_zero = fact_by_key(april, "29339991", "WL")
    assert march_zero.quantity == 0.0
    assert march_zero.implied_unit_price_usd is None
    assert april_zero.quantity == 0.0
    assert april_zero.implied_unit_price_usd is None


def test_march_to_april_unit_and_taxonomy_transition() -> None:
    march = fact_by_key(parse_manifest("manifest_export_2026-03.json"), "29420090", "WL")
    april = fact_by_key(parse_manifest("manifest_export_2026-04.json"), "29420090", "WL")

    assert march.unit_code is UnitCode.KGM
    assert april.unit_code is UnitCode.NOS
    assert march.hs_taxonomy is HsTaxonomy.ITC_HS_2022
    assert april.hs_taxonomy is HsTaxonomy.ITC_HS_2026
    assert march.implied_unit_price_usd == 160_000.0
    assert april.implied_unit_price_usd == pytest.approx(95.0 * 1_000_000.0 / 600.0)
    assert march.data_status is DataStatus.REVISED
    assert april.data_status is DataStatus.FINAL


def test_partner_page_maps_countries_and_skips_unspecified() -> None:
    result = parse_manifest("manifest_export_2026-03.json")

    partners = {row.partner_iso2 for row in result.rows if row.hsn_code == "29420090"}
    assert partners == {"WL", "US", "CN", "DE", "JP"}
    assert "UNSPECIFIED" not in partners
    assert any("unknown or non-country partner" in warning for warning in result.warnings)

    usa = fact_by_key(result, "29420090", "US")
    assert usa.value_usd_mn == 30.0
    assert usa.value_inr_cr == 250.5
    assert usa.quantity is None
    assert usa.implied_unit_price_usd is None
    assert usa.unit_code is UnitCode.KGM


def test_import_flow_is_preserved() -> None:
    result = parse_manifest("manifest_import_2026-04.json")
    assert len(result.rows) == 2
    assert {row.flow_direction for row in result.rows} == {FlowDirection.IMPORT}
    assert result.published_grand_totals == {
        "import:all:quantity": 1500.0,
        "import:all:value_inr_cr": 1252.5,
        "import:all:value_usd_mn": 150.0,
    }
    assert fact_by_key(result, "29420090", "WL", FlowDirection.IMPORT).unit_code is UnitCode.NOS


def test_provenance_id_is_applied_to_every_fact() -> None:
    result = parse_manifest("manifest_export_2026-04.json", "prov:tradestat-2026-04:itc_hs_2026")
    assert result.rows
    assert {row.provenance_id for row in result.rows} == {"prov:tradestat-2026-04:itc_hs_2026"}


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


def _page(unit: bool, rows: list[str], total: str, total_label: str) -> str:
    unit_header = "<th>Unit</th>" if unit else ""
    body = "\n".join(rows)
    return (
        "<!DOCTYPE html><html><body>"
        "<p>Data available:Jan 2018 to Sep 2026 ((R) Revised Final upto Mar 2026, "
        "(F) Final upto Sep 2026)</p>"
        "<p>Data last updated on: 18/11/2026</p>"
        '<table id="example1"><tr><th>S.</th><th>HS Code</th><th>Commodity</th>'
        f"{unit_header}<th>Mar-2025 (R)</th><th>Mar-2026 (R)</th>"
        "<th>% Growth</th><th>Jan-Mar 2025 (R)</th><th>Jan-Mar 2026 (R)</th></tr>"
        f"{body}"
        f"<tr><td></td><td></td><td>{total_label}</td>"
        f"{'<td></td>' if unit else ''}<td>0</td><td>{total}</td>"
        "<td>-</td><td>0</td><td>0</td></tr>"
        "</table></body></html>"
    )


def _row(hsn_code: str, unit: str | None, values: list[str]) -> str:
    unit_cell = f"<td>{unit}</td>" if unit is not None else ""
    cells = "".join(f"<td>{value}</td>" for value in values)
    return f"<tr><td>1</td><td>{hsn_code}</td><td>Test</td>{unit_cell}{cells}</tr>"


def test_four_digit_hsn_is_zero_padded(tmp_path: Path) -> None:
    value = _page(
        False,
        [_row("5411", None, ["0", "10", "-", "0", "10"])],
        "10",
        "India's Total Export",
    )
    inr = _page(
        False,
        [_row("5411", None, ["0", "83.5", "-", "0", "83.5"])],
        "83.5",
        "India's Total Export",
    )
    qty = _page(
        True,
        [_row("5411", "KGS", ["0", "100", "-", "0", "100"])],
        "100",
        "India's Total Export",
    )
    files = []
    for name, text, report in (
        ("meidb_export_2026-03-01_value_usd_mn_world.html", value, "value_usd_mn"),
        ("meidb_export_2026-03-01_value_inr_cr_world.html", inr, "value_inr_cr"),
        ("meidb_export_2026-03-01_quantity_world.html", qty, "quantity"),
    ):
        (tmp_path / name).write_text(text, encoding="utf-8")
        files.append(
            {
                "path": name,
                "period_month": "2026-03-01",
                "flow_direction": "export",
                "page_kind": "world",
                "report": report,
            }
        )
    manifest = {"schema": "x", "files": files}
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    result = parse_artifact(manifest_path, "prov:tradestat-2026-03")
    assert len(result.rows) == 1
    assert result.rows[0].hsn_code == "00005411"
    assert result.rows[0].quantity == 100.0
    assert result.rows[0].unit_code is UnitCode.KGM


def test_missing_report_pages_skip_facts(tmp_path: Path) -> None:
    value = _page(
        False,
        [_row("29339990", None, ["0", "10", "-", "0", "10"])],
        "10",
        "India's Total Export",
    )
    page = tmp_path / "meidb_export_2026-03-01_value_usd_mn_world.html"
    page.write_text(value, encoding="utf-8")
    manifest = {
        "files": [
            {
                "path": page.name,
                "period_month": "2026-03-01",
                "flow_direction": "export",
                "report": "value_usd_mn",
                "page_kind": "world",
            }
        ]
    }
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    result = parse_artifact(manifest_path, "prov:tradestat-2026-03")
    assert result.rows == ()
    assert result.skipped_row_count == 1
    assert any("missing value metrics" in warning for warning in result.warnings)


def test_missing_artifact_returns_warning(tmp_path: Path) -> None:
    result = parse_artifact(tmp_path / "nope.html", "prov:tradestat-2026-03")
    assert result.rows == ()
    assert result.published_grand_totals == {}
    assert result.warnings and "missing raw artifact" in result.warnings[0]


def test_invalid_manifest_returns_warning(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    path.write_text("{", encoding="utf-8")
    result = parse_artifact(path, "prov:tradestat-2026-03")
    assert result.rows == ()
    assert any("invalid manifest" in warning for warning in result.warnings)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def test_portal_stamp_parses_last_updated_and_windows() -> None:
    stamp = parse_portal_stamp(
        "Data available:Jan 2018 to Sep 2026 ((R) Revised Final upto Mar 2026, "
        "(F) Final upto Sep 2026) Data last updated on: 18/11/2026"
    )
    assert stamp.last_updated == date(2026, 11, 18)
    assert stamp.available_from == date(2018, 1, 1)
    assert stamp.available_to == date(2026, 9, 1)
    assert stamp.revised_final_through == date(2026, 3, 1)
    assert stamp.final_through == date(2026, 9, 1)
    assert stamp.status_for(date(2026, 3, 1)) is DataStatus.REVISED
    assert stamp.status_for(date(2026, 4, 1)) is DataStatus.FINAL
    assert stamp.status_for(date(2026, 10, 1)) is DataStatus.PROVISIONAL


def test_taxonomy_boundary() -> None:
    assert taxonomy_for_period(date(2026, 3, 1)) is HsTaxonomy.ITC_HS_2022
    assert taxonomy_for_period(date(2026, 4, 1)) is HsTaxonomy.ITC_HS_2026


def test_parse_decimal_handles_portal_formatting() -> None:
    assert parse_decimal("1,234.50") == 1234.5
    assert parse_decimal("₹ 1,234.50") == 1234.5
    assert parse_decimal("(12.5)") == -12.5
    assert parse_decimal("-") is None
    assert parse_decimal("") is None


def test_implied_price_requires_positive_quantity() -> None:
    assert implied_unit_price_usd(10.0, 2.0) == 5_000_000.0
    assert implied_unit_price_usd(10.0, 0.0) is None
    assert implied_unit_price_usd(10.0, None) is None
    assert implied_unit_price_usd(None, 2.0) is None


def test_report_kind_values_match_contract_totals() -> None:
    assert ReportKind.VALUE_USD_MN.value == "value_usd_mn"
    assert ReportKind.VALUE_INR_CR.value == "value_inr_cr"
    assert ReportKind.QUANTITY.value == "quantity"
    assert fixture_path("manifest_export_2026-04.json").exists()


def test_country_mapping_prefers_known_aliases() -> None:
    from adapters.tradestat_meidb.partners import country_to_iso2

    assert country_to_iso2("U S A") == "US"
    assert country_to_iso2("CHINA P RP") == "CN"
    assert country_to_iso2("UK") == "GB"
    assert country_to_iso2("UNSPECIFIED") is None
    assert country_to_iso2("IN") is None
