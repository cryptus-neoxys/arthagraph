"""End-to-end tests for the deterministic DuckDB pipeline and its gates."""

# ruff: noqa: S608 - test SQL only interpolates temporary, escaped paths.

from __future__ import annotations

import gzip
import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any

import duckdb
import jsonschema
import pytest
from arthagraph_pipeline.build import build_pipeline, default_registry_dir
from arthagraph_pipeline.errors import SliceBudgetError
from arthagraph_pipeline.export import (
    SEARCH_INDEX_LIMIT_GZIP,
    SLICE_LIMIT_GZIP,
    _write_json_slice,
    verify_manifest,
)
from arthagraph_pipeline.gates import GateFailure
from arthagraph_pipeline.registry import load_registry

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = REPO_ROOT / "contracts" / "fixtures"
REGISTRY = REPO_ROOT / "registry"
SCHEMAS = REPO_ROOT / "contracts" / "jsonschema"
SNAPSHOT = "2026-11-30"


def _copy_bronze(tmp_path: Path) -> Path:
    bronze = tmp_path / "bronze"
    shutil.copytree(FIXTURES, bronze)
    return bronze


def _rewrite_parquet(source: Path, target: Path, select_sql: str) -> None:
    connection = duckdb.connect()
    try:
        escaped = str(target).replace("'", "''")
        connection.execute(f"COPY ({select_sql}) TO '{escaped}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    finally:
        connection.close()


def _write_published_totals(bronze: Path, rows: list[dict[str, Any]]) -> None:
    (bronze / "published_grand_totals.json").write_text(
        json.dumps(rows, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def _build(tmp_path: Path, bronze: Path | None = None, out: str = "out"):
    return build_pipeline(
        bronze_dir=bronze or FIXTURES,
        registry_dir=REGISTRY,
        out_dir=tmp_path / out,
        snapshot=SNAPSHOT,
        verify_checksums=True,
    )


def _gate_codes(error: GateFailure) -> set[str]:
    return {issue.code for issue in error.issues}


def _assert_gate_failure(error: GateFailure, *codes: str) -> None:
    found = _gate_codes(error)
    assert found & set(codes), f"expected one of {codes}, found {sorted(found)}"


def _validate_slice(path: Path) -> None:
    schema_by_parent = {
        "sectors": "sector_slice.schema.json",
        "entities": "entity_slice.schema.json",
        "hsn": "hsn_slice.schema.json",
        "divergence": "divergence_card_data.schema.json",
    }
    payload = json.loads(path.read_text(encoding="utf-8"))
    if path.name == "search-index.json":
        schema_name = "search_index_file.schema.json"
    elif path.name == "latest.json" and path.parent.name == "releases":
        schema = json.loads((SCHEMAS / "release_manifest.schema.json").read_text())
        jsonschema.Draft202012Validator(schema).validate(payload)
        return
    elif path.name == "latest.json":
        schema = json.loads((SCHEMAS / "divergence_card_data.schema.json").read_text())
        validator = jsonschema.Draft202012Validator(schema)
        for card in payload["cards"]:
            validator.validate(card)
        return
    else:
        schema_name = schema_by_parent[path.parent.name]
    schema = json.loads((SCHEMAS / schema_name).read_text())
    jsonschema.Draft202012Validator(schema).validate(payload)


# ---------------------------------------------------------------------------
# Determinism and artifact contract
# ---------------------------------------------------------------------------


def test_two_runs_are_byte_identical_and_manifest_checksums_verify(tmp_path: Path) -> None:
    first = _build(tmp_path, out="first")
    second = _build(tmp_path, out="second")

    assert first.manifest_sha256 == second.manifest_sha256
    assert first.manifest.release_id == second.manifest.release_id
    assert [file.path for file in first.manifest.files] == [
        file.path for file in second.manifest.files
    ]
    first_hashes = {file.path: file.sha256 for file in first.manifest.files}
    second_hashes = {file.path: file.sha256 for file in second.manifest.files}
    assert first_hashes == second_hashes
    assert first.manifest_path.read_bytes() == second.manifest_path.read_bytes()
    assert verify_manifest(first.out_dir) == []

    paths = {file.path for file in first.manifest.files}
    assert "v1/fact_trade_hsn/year=2026/data.parquet" in paths
    assert "v1/fact_institutional_flows/year=2026/data.parquet" in paths
    assert "v1/meta_provenance.parquet" in paths
    assert "v1/arthagraph-latest.sqlite" in paths
    assert "v1/diffs/2026-11-30.ndjson" in paths
    assert "v1/releases/manifest.json" not in paths
    assert "sectors/chemicals.json" in paths
    assert "divergence/chemicals.json" in paths
    assert "divergence/total-market-equity.json" in paths
    assert "divergences/latest.json" in paths
    assert "search-index.json" in paths
    assert not any(path.startswith("api/v1/") for path in paths)
    latest_path = first.out_dir / "api" / "v1" / "releases" / "latest.json"
    assert latest_path.is_file()
    assert latest_path.read_bytes() == first.manifest_path.read_bytes()
    assert "releases/latest.json" not in paths
    assert first.manifest.coverage.month_count == 24
    assert first.manifest.checksum_algorithm == "sha256"


def test_built_sqlite_snapshot_opens_and_is_queryable(tmp_path: Path) -> None:
    result = _build(tmp_path)
    database = sqlite3.connect(result.out_dir / "v1" / "arthagraph-latest.sqlite")
    try:
        assert database.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert database.execute("SELECT count(*) FROM fact_trade_hsn").fetchone()[0] > 0
        assert database.execute("SELECT count(*) FROM fact_institutional_flows").fetchone()[0] > 0
    finally:
        database.close()


def test_schema_gate_rejects_dgca_terms_for_non_dgca_bronze(tmp_path: Path) -> None:
    bronze = _copy_bronze(tmp_path)
    table = bronze / "meta_provenance.parquet"
    output = tmp_path / "mislabelled.parquet"
    _rewrite_parquet(
        table,
        output,
        "SELECT * REPLACE ('DGCA-Website-Attributed-Reuse' AS license_spdx_or_id) "
        f"FROM read_parquet('{table}')",
    )
    output.replace(table)

    with pytest.raises(GateFailure) as failure:
        _build(tmp_path, bronze=bronze)
    assert "DGCA_LICENSE_SOURCE_MISMATCH" in _gate_codes(failure.value)


def test_manifest_validates_against_release_schema(tmp_path: Path) -> None:
    result = _build(tmp_path)
    payload = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    schema = json.loads((SCHEMAS / "release_manifest.schema.json").read_text())
    jsonschema.Draft202012Validator(schema).validate(payload)


def test_slices_validate_and_stay_under_gzip_budgets(tmp_path: Path) -> None:
    result = _build(tmp_path)
    api = result.out_dir / "api" / "v1"
    json_files = sorted(api.rglob("*.json"))
    assert json_files
    for path in json_files:
        _validate_slice(path)
        size = len(gzip.compress(path.read_bytes(), compresslevel=9, mtime=0))
        limit = SEARCH_INDEX_LIMIT_GZIP if path.name == "search-index.json" else SLICE_LIMIT_GZIP
        assert size < limit, (path, size, limit)

    hsn = json.loads((api / "hsn" / "29420090.json").read_text(encoding="utf-8"))
    points = {point["month"]: point for point in hsn["timeseries"]}
    assert points["2026-03-01"]["unit_code"] == "KGM"
    assert points["2026-03-01"]["comparable_yoy"] is True
    assert points["2026-04-01"]["unit_code"] == "NOS"
    assert points["2026-04-01"]["comparable_yoy"] is False
    assert points["2026-04-01"]["yoy_export_pct"] is None
    assert points["2026-04-01"]["yoy_import_pct"] is None


def test_divergence_cards_use_market_wide_equity_and_dynamic_windows(tmp_path: Path) -> None:
    result = _build(tmp_path)
    api = result.out_dir / "api" / "v1"
    market = json.loads(
        (api / "divergence" / "total-market-equity.json").read_text(encoding="utf-8")
    )
    assert market["sector_id"] == "sec:total-market-equity"
    assert market["window_months"] == len(market["monthly"]) == 6
    assert market["subhead"].startswith("6-month")
    assert "market-wide" in market["subhead"]
    assert "Six-month" not in market["subhead"]
    assert market["absorption_ratio"] == round(
        market["domestic_net_inr_cr"] / abs(market["fpi_net_inr_cr"]), 4
    )

    market_domestic = {point["month"]: point["domestic_net_inr_cr"] for point in market["monthly"]}
    latest = json.loads((api / "divergences" / "latest.json").read_text(encoding="utf-8"))
    assert latest["domestic_basis"] == "amfi_market_wide_equity"
    assert latest["cards"][0]["sector_id"] == "sec:total-market-equity"

    for card in latest["cards"]:
        if card["sector_id"] == "sec:total-market-equity":
            continue
        assert card["absorption_ratio"] is None
        assert card["window_months"] == len(card["monthly"])
        assert f"{card['window_months']}-month" in card["subhead"]
        assert "market-wide" in card["subhead"]
        assert "not sector-specific" in card["subhead"]
        assert "Six-month" not in card["subhead"]
        for point in card["monthly"]:
            assert point["domestic_net_inr_cr"] == market_domestic[point["month"]], (
                f"{card['sector_id']} must not attribute market-wide AMFI equity to one sector"
            )

    sector = json.loads((api / "sectors" / "chemicals.json").read_text(encoding="utf-8"))
    sector_amfi = {
        point["month"]: point["amfi_net_inr_cr"]
        for point in sector["timeseries"]
        if point["month"] in market_domestic
    }
    assert sector_amfi == market_domestic
    assert sector["metrics"]["amfi_net_12m_inr_cr"] == round(
        sum(
            point["amfi_net_inr_cr"]
            for point in sector["timeseries"][-12:]
            if point["amfi_net_inr_cr"] is not None
        ),
        2,
    )
    assert "market-wide" in " ".join(sector["notes"])


def test_verify_manifest_detects_tampering(tmp_path: Path) -> None:
    result = _build(tmp_path)
    target = result.out_dir / "api" / "v1" / "sectors" / "chemicals.json"
    target.write_text(target.read_text(encoding="utf-8") + " ", encoding="utf-8")
    assert verify_manifest(result.out_dir)


def test_registry_loads_blank_cin_entities() -> None:
    registry = load_registry(REGISTRY)
    blank = [entity for entity in registry.entities.values() if entity.cin is None]
    assert len(blank) >= 1
    assert all(entity.isin for entity in blank)


# ---------------------------------------------------------------------------
# Loud failure on each of the four gates
# ---------------------------------------------------------------------------


def test_schema_gate_fails_loudly_on_negative_quantity(tmp_path: Path) -> None:
    bronze = _copy_bronze(tmp_path)
    source = bronze / "fact_trade_hsn.parquet"
    _rewrite_parquet(
        source,
        source,
        "SELECT * REPLACE (-1.0 AS quantity) FROM read_parquet('"
        + str(source).replace("'", "''")
        + "')",
    )
    with pytest.raises(GateFailure) as error:
        _build(tmp_path, bronze)
    _assert_gate_failure(error.value, "NEGATIVE_MEASURE", "NON_NEGATIVE_QUANTITY")


def test_reconciliation_gate_fails_loudly(tmp_path: Path) -> None:
    bronze = _copy_bronze(tmp_path)
    _write_published_totals(
        bronze,
        [
            {
                "source_id": "tradestat_meidb",
                "period_end_date": "2026-11-30",
                "key": "export:all:value_usd_mn",
                "value": 0.0,
            }
        ],
    )
    with pytest.raises(GateFailure) as error:
        _build(tmp_path, bronze)
    _assert_gate_failure(error.value, "TRADESTAT_TOTAL_MISMATCH")


def test_taxonomy_gate_fails_loudly_on_unknown_amfi_bucket(tmp_path: Path) -> None:
    bronze = _copy_bronze(tmp_path)
    source = bronze / "fact_institutional_flows.parquet"
    _rewrite_parquet(
        source,
        source,
        "SELECT * REPLACE (CASE WHEN source_id = 'amfi_monthly' "
        "THEN 'sec:amfi-crypto' ELSE canonical_sector_id END AS canonical_sector_id) "
        f"FROM read_parquet('{str(source).replace(chr(39), chr(39) * 2)}')",
    )
    with pytest.raises(GateFailure) as error:
        _build(tmp_path, bronze)
    _assert_gate_failure(error.value, "AMFI_UNKNOWN_BUCKET", "SECTOR_ID_PATTERN")


def test_taxonomy_gate_fails_loudly_on_unmapped_nsdl_label(tmp_path: Path) -> None:
    bronze = _copy_bronze(tmp_path)
    labels = duckdb.connect()
    try:
        labels.execute(
            "COPY (SELECT * FROM (VALUES ('Information Technology Renamed')) "
            "AS t(sector_label)) TO '"
            + str(bronze / "nsdl_sector_labels.parquet").replace("'", "''")
            + "' (FORMAT PARQUET)"
        )
    finally:
        labels.close()
    with pytest.raises(GateFailure) as error:
        _build(tmp_path, bronze)
    _assert_gate_failure(error.value, "NSDL_UNMAPPED_LABEL")


def test_unit_price_gate_fails_loudly_on_bad_implied_price(tmp_path: Path) -> None:
    bronze = _copy_bronze(tmp_path)
    source = bronze / "fact_trade_hsn.parquet"
    _rewrite_parquet(
        source,
        source,
        "SELECT * REPLACE (CASE WHEN quantity > 0 "
        "THEN implied_unit_price_usd * 2 ELSE implied_unit_price_usd END "
        "AS implied_unit_price_usd) FROM read_parquet("
        f"'{str(source).replace(chr(39), chr(39) * 2)}')",
    )
    with pytest.raises(GateFailure) as error:
        _build(tmp_path, bronze)
    _assert_gate_failure(error.value, "IMPLIED_UNIT_PRICE_MISMATCH")


# ---------------------------------------------------------------------------
# AMFI bucket + Fund-of-Funds reconciliation
# ---------------------------------------------------------------------------


def _write_amfi_flows(bronze: Path, *, equity_net: float) -> None:
    flows = bronze / "fact_institutional_flows.parquet"
    escaped = str(flows).replace("'", "''")
    query = f"""
        SELECT * FROM read_parquet('{escaped}')
        WHERE source_id <> 'amfi_monthly'
        UNION ALL
        SELECT * FROM (
            VALUES
            (DATE '2026-11-30', 'monthly', 'amfi_monthly', 'sec:amfi-debt',
             'debt', 790.0, 80500.0, 'final', 'prov:amfi_monthly:2026-11-30'),
            (DATE '2026-11-30', 'monthly', 'amfi_monthly', 'sec:amfi-equity',
             'equity', {equity_net}, 160000.0, 'final', 'prov:amfi_monthly:2026-11-30'),
            (DATE '2026-11-30', 'monthly', 'amfi_monthly', 'sec:amfi-hybrid',
             'hybrid', 150.0, 25000.0, 'final', 'prov:amfi_monthly:2026-11-30'),
            (DATE '2026-11-30', 'monthly', 'amfi_monthly', 'sec:amfi-index',
             'equity', 100.0, 20000.0, 'final', 'prov:amfi_monthly:2026-11-30'),
            (DATE '2026-11-30', 'monthly', 'amfi_monthly', 'sec:amfi-etf',
             'equity', 75.0, 15000.0, 'final', 'prov:amfi_monthly:2026-11-30'),
            (DATE '2026-11-30', 'monthly', 'amfi_monthly', 'sec:amfi-etf',
             'money_market', 50.0, 10000.0, 'final', 'prov:amfi_monthly:2026-11-30'),
            (DATE '2026-11-30', 'monthly', 'amfi_monthly', 'sec:amfi-sectoral',
             'equity', 200.0, 40000.0, 'final', 'prov:amfi_monthly:2026-11-30')
        ) AS t(period_end_date, cadence, source_id, canonical_sector_id,
               instrument_class, net_flow_inr_cr, auc_or_aum_inr_cr,
               data_status, _provenance_id)
        """
    _rewrite_parquet(flows, flows, query)


def test_amfi_sec_amfi_buckets_and_domestic_fof_reconcile(tmp_path: Path) -> None:
    bronze = _copy_bronze(tmp_path)
    _write_amfi_flows(bronze, equity_net=800.0)
    _write_published_totals(
        bronze,
        [
            {
                "source_id": "amfi_monthly",
                "period_end_date": "2026-11-30",
                "key": "export:amfi_grand_total_net_inflow:value_inr_cr",
                "value": 2165.0,
            },
            {
                "source_id": "amfi_monthly",
                "period_end_date": "2026-11-30",
                "key": "export:amfi_grand_total_aum:value_inr_cr",
                "value": 350500.0,
            },
            {
                "source_id": "amfi_monthly",
                "period_end_date": "2026-11-30",
                "key": "export:amfi_fund_of_funds_domestic_net_inflow:value_inr_cr",
                "value": 25.0,
            },
            {
                "source_id": "amfi_monthly",
                "period_end_date": "2026-11-30",
                "key": "export:amfi_fund_of_funds_domestic_aum:value_inr_cr",
                "value": 3000.0,
            },
        ],
    )
    result = _build(tmp_path, bronze)
    reconciliation = {check.dataset: check for check in result.manifest.reconciliation}
    assert reconciliation["amfi_net_inflow"].status == "pass"
    assert reconciliation["amfi_aum"].status == "pass"

    latest = json.loads(
        (result.out_dir / "api" / "v1" / "divergences" / "latest.json").read_text(encoding="utf-8")
    )
    assert latest["sip_available"] is False
    assert latest["domestic_basis"] == "amfi_market_wide_equity"
    assert latest["cards"]
    assert latest["cards"][0]["sector_id"] == "sec:total-market-equity"
    assert latest["cards"][0]["domestic_net_inr_cr"] == 800.0
    assert latest["cards"][0]["window_months"] == 1
    assert any(card["sector_id"] == "sec:chemicals" for card in latest["cards"])


def test_amfi_overseas_fund_of_funds_skip_is_accounted_for(tmp_path: Path) -> None:
    bronze = _copy_bronze(tmp_path)
    _write_amfi_flows(bronze, equity_net=700.0)
    _write_published_totals(
        bronze,
        [
            {
                "source_id": "amfi_monthly",
                "period_end_date": "2026-11-30",
                "key": "export:amfi_grand_total_net_inflow:value_inr_cr",
                "value": 2165.0,
            },
            {
                "source_id": "amfi_monthly",
                "period_end_date": "2026-11-30",
                "key": "export:amfi_grand_total_aum:value_inr_cr",
                "value": 350500.0,
            },
            {
                "source_id": "amfi_monthly",
                "period_end_date": "2026-11-30",
                "key": "export:amfi_fund_of_funds_overseas_net_inflow:value_inr_cr",
                "value": 100.0,
            },
        ],
    )
    result = _build(tmp_path, bronze)
    reconciliation = {check.dataset: check for check in result.manifest.reconciliation}
    assert reconciliation["amfi_net_inflow"].status == "pass"
    assert reconciliation["amfi_net_inflow"].computed_total_usd_mn == 2165.0


def test_market_card_skips_absorption_when_domestic_equity_falls(tmp_path: Path) -> None:
    bronze = _copy_bronze(tmp_path)
    _write_amfi_flows(bronze, equity_net=-800.0)
    result = _build(tmp_path, bronze)
    market = json.loads(
        (result.out_dir / "api" / "v1" / "divergence" / "total-market-equity.json").read_text(
            encoding="utf-8"
        )
    )
    assert market["domestic_net_inr_cr"] == -800.0
    assert market["absorption_ratio"] is None
    assert "demand fell" in market["headline"]
    assert "offset" not in market["headline"]


def test_slice_budget_is_enforced(tmp_path: Path) -> None:
    with pytest.raises(SliceBudgetError):
        _write_json_slice(
            tmp_path / "oversized.json",
            {
                "schema_version": "1.0.0",
                "generated_at_utc": "2026-11-30T00:00:00Z",
                "entries": [],
            },
            schema_name="SearchIndexFile",
            contracts_dir=SCHEMAS,
            limit=1,
        )


def test_default_registry_is_the_real_registry() -> None:
    assert default_registry_dir() == REGISTRY


def test_taxonomy_gate_fails_on_unmapped_tradestat_unit_transition(tmp_path: Path) -> None:
    bronze = _copy_bronze(tmp_path)
    source = bronze / "fact_trade_hsn.parquet"
    _rewrite_parquet(
        source,
        source,
        "SELECT * REPLACE (CASE WHEN hsn_code = '38089199' "
        "AND period_month >= DATE '2026-04-01' THEN 'NOS' ELSE unit_code END "
        "AS unit_code) FROM read_parquet("
        f"'{str(source).replace(chr(39), chr(39) * 2)}')",
    )
    with pytest.raises(GateFailure) as error:
        _build(tmp_path, bronze)
    _assert_gate_failure(error.value, "TRADESTAT_UNIT_TRANSITION_UNMAPPED")


def test_taxonomy_gate_fails_on_unmapped_nsdl_sector(tmp_path: Path) -> None:
    bronze = _copy_bronze(tmp_path)
    source = bronze / "fact_institutional_flows.parquet"
    _rewrite_parquet(
        source,
        source,
        "SELECT * REPLACE (CASE WHEN source_id = 'nsdl_fpi_sectoral' "
        "THEN 'sec:not-a-sector' ELSE canonical_sector_id END AS canonical_sector_id) "
        f"FROM read_parquet('{str(source).replace(chr(39), chr(39) * 2)}')",
    )
    with pytest.raises(GateFailure) as error:
        _build(tmp_path, bronze)
    _assert_gate_failure(error.value, "NSDL_UNMAPPED_SECTOR", "DUPLICATE_PRIMARY_KEY")


def test_fortnightly_nsdl_period_end_is_allowed(tmp_path: Path) -> None:
    bronze = _copy_bronze(tmp_path)
    flows = bronze / "fact_institutional_flows.parquet"
    _rewrite_parquet(
        flows,
        flows,
        """
        SELECT
            DATE '2026-11-15' AS period_end_date,
            'fortnightly' AS cadence,
            'nsdl_fpi_sectoral' AS source_id,
            'sec:chemicals' AS canonical_sector_id,
            'equity' AS instrument_class,
            CAST(100.0 AS DOUBLE) AS net_flow_inr_cr,
            CAST(20000.0 AS DOUBLE) AS auc_or_aum_inr_cr,
            'final' AS data_status,
            'prov:nsdl_fpi:2026-11-15' AS _provenance_id
        """,
    )
    result = _build(tmp_path, bronze)
    assert not result.gate_report.failures
