"""Tests for the adapter-download to Bronze-Parquet staging bridge."""

from __future__ import annotations

import calendar
import hashlib
import json
import re
import shutil
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pytest
from arthagraph_contracts import (
    FACT_INSTITUTIONAL_FLOWS_TABLE,
    FACT_TRADE_HSN_TABLE,
    META_PROVENANCE_TABLE,
    DataStatus,
    FactTradeHsn,
    FlowDirection,
    HsTaxonomy,
    ParseResult,
    TableSpec,
    UnitCode,
)

from scripts.stage_bronze import StageBronzeError, stage_bronze

REPO_ROOT = Path(__file__).resolve().parents[1]
NSDL_FIXTURES = REPO_ROOT / "adapters" / "nsdl_fpi" / "fixtures"
AMFI_FIXTURES = REPO_ROOT / "adapters" / "amfi_monthly" / "fixtures"
TRADESTAT_FIXTURES = REPO_ROOT / "adapters" / "tradestat_meidb" / "fixtures"

SNAPSHOT = date(2026, 11, 30)
RETRIEVED_AT = "2026-12-07T17:39:08+00:00"
UPSTREAM_UPDATED = "2026-11-18"
NSDL_LICENSE = "Upstream-Attributed-NonCommercial-Research"
AMFI_LICENSE = "Upstream-Attributed-NonCommercial-Research"
TRADESTAT_LICENSE = "GODL-India"

EXPECTED_PROVENANCE_IDS = [
    "prov:amfi_live:2026-10-31",
    "prov:nsdl_live:2026-11-30",
    "prov:tradestat_live:2026-04",
]

_DUCKDB_TYPE_NAMES = {
    "DATE": "DATE",
    "VARCHAR": "VARCHAR",
    "DOUBLE": "DOUBLE",
    "TIMESTAMPTZ": "TIMESTAMP WITH TIME ZONE",
}


# ---------------------------------------------------------------------------
# Deterministic temp raw cache builders
# ---------------------------------------------------------------------------


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _write_sidecar(raw_path: Path, metadata: dict[str, Any]) -> None:
    _write_json(raw_path.with_name(raw_path.name + ".meta.json"), metadata)


def _nsdl_html(period_end: str) -> str:
    html = (NSDL_FIXTURES / "nsdl_fortnightly_2026-11-30.html").read_text(encoding="utf-8")
    end = date.fromisoformat(period_end)
    if end == date(2026, 11, 30):
        return html
    month = calendar.month_name[end.month]
    for old, new in {
        "November 15, 2026": f"{month} 15, {end.year}",
        "November 30, 2026": f"{month} {end.day}, {end.year}",
        "November 01-15, 2026": f"{month} 01-15, {end.year}",
        "November 16-30, 2026": f"{month} 16-{end.day}, {end.year}",
    }.items():
        html = html.replace(old, new)
    return html


def _write_nsdl(
    raw_dir: Path,
    *,
    name: str = "FIIInvestSector_Nov302026.html",
    period_end: str = "2026-11-30",
    omit: frozenset[str] = frozenset(),
) -> Path:
    directory = raw_dir / "nsdl_fpi"
    directory.mkdir(parents=True, exist_ok=True)
    raw_path = directory / name
    raw_path.write_text(_nsdl_html(period_end), encoding="utf-8")
    metadata: dict[str, Any] = {
        "adapter_version": "0.1.0",
        "content_type": "text/html",
        "license_spdx_or_id": NSDL_LICENSE,
        "parser_version": "0.1.0",
        "period_end": period_end,
        "raw_payload_sha256": _sha256(raw_path),
        "retrieved_at_utc": RETRIEVED_AT,
        "size_bytes": raw_path.stat().st_size,
        "source_authority": "National Securities Depository Limited",
        "source_url": (
            "https://www.fpi.nsdl.co.in/web/StaticReports/"
            "Fortnightly_Sector_wise_FII_Investment_Data/FIIInvestSector_Nov302026.html"
        ),
        "upstream_updated_date": "2026-12-03",
    }
    for key in omit:
        metadata.pop(key, None)
    _write_sidecar(raw_path, metadata)
    return raw_path


def _write_amfi(
    raw_dir: Path,
    *,
    name: str = "amfi_monthly_2026-10.xlsx",
    period_month: str = "2026-10-01",
    revised: bool = False,
    omit: frozenset[str] = frozenset(),
) -> Path:
    directory = raw_dir / "amfi_monthly"
    directory.mkdir(parents=True, exist_ok=True)
    raw_path = directory / name
    shutil.copyfile(AMFI_FIXTURES / "amfi_monthly_standard.xlsx", raw_path)
    metadata: dict[str, Any] = {
        "adapter_version": "0.1.0",
        "content_type": "application/vnd.ms-excel",
        "index_url": "https://www.amfiindia.com/research-information/amfi-monthly",
        "is_revised": revised,
        "license_spdx_or_id": AMFI_LICENSE,
        "period_month": period_month,
        "retrieved_at_utc": RETRIEVED_AT,
        "sha256": _sha256(raw_path),
        "size_bytes": raw_path.stat().st_size,
        "source_id": "amfi_monthly",
        "source_url": "https://portal.amfiindia.com/spages/amoct2026repo.xls",
        "upstream_updated_date": UPSTREAM_UPDATED,
    }
    for key in omit:
        metadata.pop(key, None)
    _write_sidecar(raw_path, metadata)
    return raw_path


_TRADESTAT_PAGES: dict[str, tuple[tuple[str, str, str], ...]] = {
    "2026-03-01": (
        ("meidb_export_2026-03-01_value_usd_mn_world.html", "export", "value_usd_mn"),
        ("meidb_export_2026-03-01_value_inr_cr_world.html", "export", "value_inr_cr"),
        ("meidb_export_2026-03-01_quantity_world.html", "export", "quantity"),
    ),
    "2026-04-01": (
        ("meidb_export_2026-04-01_value_usd_mn_world.html", "export", "value_usd_mn"),
        ("meidb_export_2026-04-01_value_inr_cr_world.html", "export", "value_inr_cr"),
        ("meidb_export_2026-04-01_quantity_world.html", "export", "quantity"),
        ("meidb_import_2026-04-01_value_usd_mn_world.html", "import", "value_usd_mn"),
        ("meidb_import_2026-04-01_value_inr_cr_world.html", "import", "value_inr_cr"),
        ("meidb_import_2026-04-01_quantity_world.html", "import", "quantity"),
    ),
}


def _write_tradestat(raw_dir: Path, *, period_month: str = "2026-04-01") -> Path:
    directory = raw_dir / "tradestat_meidb"
    directory.mkdir(parents=True, exist_ok=True)
    pages = _TRADESTAT_PAGES[period_month]
    files: list[dict[str, Any]] = []
    for name, flow, report in pages:
        source = TRADESTAT_FIXTURES / name
        target = directory / name
        shutil.copyfile(source, target)
        files.append(
            {
                "path": name,
                "period_month": period_month,
                "flow_direction": flow,
                "report": report,
                "page_kind": "world",
                "hsn_code": None,
                "sha256": _sha256(target),
                "size_bytes": target.stat().st_size,
                "source_url": f"https://tradestat.commerce.gov.in/meidb/{flow}",
                "last_updated": UPSTREAM_UPDATED,
            }
        )
    manifest = {
        "schema": "arthagraph.tradestat_meidb.manifest.v1",
        "source_id": "tradestat_meidb",
        "portal": "https://tradestat.commerce.gov.in/meidb/",
        "license_spdx_or_id": TRADESTAT_LICENSE,
        "retrieved_at_utc": RETRIEVED_AT,
        "upstream_updated_date": UPSTREAM_UPDATED,
        "files": files,
    }
    month = date.fromisoformat(period_month)
    end = date(month.year, month.month, calendar.monthrange(month.year, month.month)[1])
    manifest_path = directory / f"meidb_{period_month}_{end.isoformat()}.json"
    _write_json(manifest_path, manifest)
    return manifest_path


def _write_registry(tmp_path: Path) -> Path:
    registry_dir = tmp_path / "registry"
    registry_dir.mkdir()
    shutil.copyfile(
        NSDL_FIXTURES / "sectors_test.yaml",
        registry_dir / "sectors.yaml",
    )
    return registry_dir


@dataclass(frozen=True, slots=True)
class _RawCache:
    raw_dir: Path
    registry_dir: Path


def _prepare_raw_cache(tmp_path: Path) -> _RawCache:
    raw_dir = tmp_path / "raw_cache"
    _write_nsdl(raw_dir)
    _write_amfi(raw_dir)
    _write_tradestat(raw_dir)
    return _RawCache(raw_dir=raw_dir, registry_dir=_write_registry(tmp_path))


# ---------------------------------------------------------------------------
# Parquet inspection helpers
# ---------------------------------------------------------------------------


def _describe(path: Path) -> list[tuple[str, str]]:
    connection = duckdb.connect()
    try:
        rows = connection.execute(
            "DESCRIBE SELECT * FROM read_parquet(?)",
            [str(path)],
        ).fetchall()
    finally:
        connection.close()
    return [(str(row[0]), str(row[1])) for row in rows]


def _count(path: Path) -> int:
    connection = duckdb.connect()
    try:
        row = connection.execute(
            "SELECT count(*) FROM read_parquet(?)",
            [str(path)],
        ).fetchone()
    finally:
        connection.close()
    assert row is not None
    return int(row[0])


def _assert_schema(path: Path, table: TableSpec) -> None:
    expected = [(column.name, _DUCKDB_TYPE_NAMES[column.duckdb_type]) for column in table.columns]
    assert _describe(path) == expected


def _assert_zstd(path: Path) -> None:
    connection = duckdb.connect()
    try:
        rows = connection.execute(
            "SELECT DISTINCT compression FROM parquet_metadata(?)",
            [str(path)],
        ).fetchall()
    finally:
        connection.close()
    assert rows == [("ZSTD",)]


def _assert_sorted(path: Path, table: TableSpec) -> None:
    connection = duckdb.connect()
    try:
        columns = [
            str(row[0])
            for row in connection.execute(
                "DESCRIBE SELECT * FROM read_parquet(?)",
                [str(path)],
            ).fetchall()
        ]
        selected = ", ".join(f'"{key}"' for key in table.sort_keys)
        rows = connection.execute(
            f"SELECT {selected} FROM read_parquet(?)",  # noqa: S608 - static column names
            [str(path)],
        ).fetchall()
    finally:
        connection.close()
    assert columns
    assert list(rows) == sorted(rows)


def _assert_provenance_joins(out_dir: Path) -> None:
    connection = duckdb.connect()
    try:
        for name in ("fact_institutional_flows", "fact_trade_hsn"):
            fact_path = out_dir / f"{name}.parquet"
            provenance_path = out_dir / "meta_provenance.parquet"
            missing = connection.execute(
                "SELECT count(*) FROM read_parquet(?) AS f "
                "LEFT JOIN read_parquet(?) AS m "
                "ON f._provenance_id = m.provenance_id "
                "WHERE m.provenance_id IS NULL",
                [str(fact_path), str(provenance_path)],
            ).fetchone()
            assert missing is not None
            assert missing[0] == 0
    finally:
        connection.close()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_stage_bronze_writes_contract_tables(tmp_path: Path) -> None:
    raw = _prepare_raw_cache(tmp_path)
    out_dir = tmp_path / "bronze"

    summary = stage_bronze(raw.raw_dir, out_dir, raw.registry_dir, SNAPSHOT)

    assert summary["snapshot"] == SNAPSHOT.isoformat()
    assert summary["provenance_ids"] == EXPECTED_PROVENANCE_IDS
    assert set(summary["sources"]) == {
        "amfi_monthly",
        "nsdl_fpi_sectoral",
        "tradestat_meidb",
    }
    assert summary["counts"] == {
        "fact_institutional_flows": _count(out_dir / "fact_institutional_flows.parquet"),
        "fact_trade_hsn": _count(out_dir / "fact_trade_hsn.parquet"),
        "meta_provenance": 3,
    }
    assert summary["counts"]["fact_institutional_flows"] > 0
    assert summary["counts"]["fact_trade_hsn"] > 0

    for table in (
        FACT_INSTITUTIONAL_FLOWS_TABLE,
        FACT_TRADE_HSN_TABLE,
        META_PROVENANCE_TABLE,
    ):
        path = out_dir / f"{table.name}.parquet"
        assert path.is_file()
        _assert_schema(path, table)
        _assert_zstd(path)
        _assert_sorted(path, table)

    _assert_provenance_joins(out_dir)

    connection = duckdb.connect()
    try:
        provenance_rows = connection.execute(
            "SELECT provenance_id, raw_payload_sha256, parser_git_sha, parser_version, "
            "confidence_flag FROM read_parquet(?) ORDER BY provenance_id",
            [str(out_dir / "meta_provenance.parquet")],
        ).fetchall()
    finally:
        connection.close()
    assert [row[0] for row in provenance_rows] == EXPECTED_PROVENANCE_IDS
    for row in provenance_rows:
        assert re.fullmatch(r"[a-f0-9]{64}", row[1])
        assert re.fullmatch(r"[a-f0-9]{40}", row[2])
        assert re.fullmatch(r"\d+\.\d+\.\d+", row[3])
        assert row[4] in {"reconciled", "high", "medium", "low"}

    totals_path = out_dir / "published_grand_totals.json"
    totals = json.loads(totals_path.read_text(encoding="utf-8"))
    assert isinstance(totals, list)
    assert totals
    assert summary["totals_count"] == len(totals)
    assert {row["source_id"] for row in totals} == set(summary["sources"])
    for row in totals:
        assert {"source_id", "period_end_date", "key", "value"} <= set(row)
        assert set(row) <= {
            "source_id",
            "period_end_date",
            "key",
            "value",
            "provenance_id",
        }
        assert date.fromisoformat(row["period_end_date"]) <= SNAPSHOT
        assert row["provenance_id"] in summary["provenance_ids"]
        assert isinstance(row["value"], float | int)

    assert any(row["key"].startswith("import:fpi_") for row in totals), (
        "NSDL published totals must be staged"
    )
    assert any(row["key"].startswith("export:amfi_") for row in totals), (
        "AMFI published totals must be staged"
    )
    assert any(row["key"].startswith(("export:all:", "import:all:")) for row in totals), (
        "TradeStat published totals must be staged"
    )


def test_stage_bronze_is_deterministic(tmp_path: Path) -> None:
    raw = _prepare_raw_cache(tmp_path)
    first_dir = tmp_path / "first"
    second_dir = tmp_path / "second"

    first = stage_bronze(raw.raw_dir, first_dir, raw.registry_dir, SNAPSHOT)
    second = stage_bronze(raw.raw_dir, second_dir, raw.registry_dir, SNAPSHOT)
    assert first == second

    for name in (
        "fact_institutional_flows.parquet",
        "fact_trade_hsn.parquet",
        "meta_provenance.parquet",
        "published_grand_totals.json",
    ):
        assert (first_dir / name).read_bytes() == (second_dir / name).read_bytes()


def test_all_raw_snapshots_are_aggregated(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw_cache"
    _write_nsdl(raw_dir, name="FIIInvestSector_Sep302026.html", period_end="2026-09-30")
    _write_nsdl(raw_dir, name="FIIInvestSector_Oct312026.html", period_end="2026-10-31")
    _write_nsdl(raw_dir)
    _write_amfi(raw_dir, name="amfi_monthly_2026-08.xlsx", period_month="2026-08-01")
    _write_amfi(raw_dir, name="amfi_monthly_2026-09.xlsx", period_month="2026-09-01")
    _write_amfi(raw_dir, name="amfi_monthly_2026-10.xlsx", period_month="2026-10-01")
    _write_tradestat(raw_dir, period_month="2026-03-01")
    _write_tradestat(raw_dir, period_month="2026-04-01")
    registry_dir = _write_registry(tmp_path)
    out_dir = tmp_path / "bronze"

    summary = stage_bronze(raw_dir, out_dir, registry_dir, SNAPSHOT)

    assert summary["sources"]["nsdl_fpi_sectoral"]["artifact_count"] == 3
    assert summary["sources"]["amfi_monthly"]["artifact_count"] == 3
    assert summary["sources"]["tradestat_meidb"]["artifact_count"] == 2
    assert summary["sources"]["nsdl_fpi_sectoral"]["period_end_dates"] == [
        "2026-09-30",
        "2026-10-31",
        "2026-11-30",
    ]
    assert summary["sources"]["amfi_monthly"]["period_end_dates"] == [
        "2026-08-31",
        "2026-09-30",
        "2026-10-31",
    ]
    assert summary["sources"]["tradestat_meidb"]["period_end_dates"] == [
        "2026-03-31",
        "2026-04-30",
    ]
    assert summary["counts"]["meta_provenance"] == 8
    assert len(summary["provenance_ids"]) == 8
    _assert_provenance_joins(out_dir)

    connection = duckdb.connect()
    try:
        nsdl_periods = connection.execute(
            "SELECT DISTINCT period_end_date FROM read_parquet(?) "
            "WHERE source_id = 'nsdl_fpi_sectoral' ORDER BY 1",
            [str(out_dir / "fact_institutional_flows.parquet")],
        ).fetchall()
        amfi_periods = connection.execute(
            "SELECT DISTINCT period_end_date FROM read_parquet(?) "
            "WHERE source_id = 'amfi_monthly' ORDER BY 1",
            [str(out_dir / "fact_institutional_flows.parquet")],
        ).fetchall()
        trade_months = connection.execute(
            "SELECT DISTINCT period_month FROM read_parquet(?) ORDER BY 1",
            [str(out_dir / "fact_trade_hsn.parquet")],
        ).fetchall()
        duplicate_flows = connection.execute(
            "SELECT count(*) FROM (SELECT period_end_date, source_id, canonical_sector_id, "
            "instrument_class, count(*) AS n FROM read_parquet(?) GROUP BY ALL HAVING n > 1)",
            [str(out_dir / "fact_institutional_flows.parquet")],
        ).fetchone()
        duplicate_trades = connection.execute(
            "SELECT count(*) FROM (SELECT hs_taxonomy, hsn_code, partner_iso2, period_month, "
            "flow_direction, count(*) AS n FROM read_parquet(?) GROUP BY ALL HAVING n > 1)",
            [str(out_dir / "fact_trade_hsn.parquet")],
        ).fetchone()
    finally:
        connection.close()

    assert [row[0].isoformat() for row in nsdl_periods] == [
        "2026-09-30",
        "2026-10-31",
        "2026-11-30",
    ]
    assert [row[0].isoformat() for row in amfi_periods] == [
        "2026-08-31",
        "2026-09-30",
        "2026-10-31",
    ]
    assert [row[0].isoformat() for row in trade_months] == ["2026-03-01", "2026-04-01"]
    assert duplicate_flows == (0,)
    assert duplicate_trades == (0,)


def test_staged_history_builds_multi_period_hive_partitions(tmp_path: Path) -> None:
    from arthagraph_pipeline.export import write_gold_parquet
    from arthagraph_pipeline.inputs import discover_inputs, prepare_connection

    raw_dir = tmp_path / "raw_cache"
    _write_nsdl(raw_dir, name="FIIInvestSector_Oct312026.html", period_end="2026-10-31")
    _write_nsdl(raw_dir)
    _write_amfi(raw_dir, name="amfi_monthly_2026-09.xlsx", period_month="2026-09-01")
    _write_amfi(raw_dir, name="amfi_monthly_2026-10.xlsx", period_month="2026-10-01")
    _write_tradestat(raw_dir, period_month="2026-03-01")
    _write_tradestat(raw_dir, period_month="2026-04-01")
    registry_dir = _write_registry(tmp_path)
    bronze_dir = tmp_path / "bronze"
    summary = stage_bronze(raw_dir, bronze_dir, registry_dir, SNAPSHOT)

    bundle = discover_inputs(bronze_dir, SNAPSHOT)
    connection = prepare_connection(bundle, SNAPSHOT)
    try:
        artifacts = write_gold_parquet(connection, tmp_path / "dist")
    finally:
        connection.close()

    by_path = {
        artifact.path.relative_to(tmp_path / "dist").as_posix(): artifact for artifact in artifacts
    }
    assert (
        by_path["v1/fact_trade_hsn/year=2026/data.parquet"].records
        == (summary["counts"]["fact_trade_hsn"])
    )
    assert (
        by_path["v1/fact_institutional_flows/year=2026/data.parquet"].records
        == (summary["counts"]["fact_institutional_flows"])
    )

    connection = duckdb.connect()
    try:
        trade_months = connection.execute(
            "SELECT count(DISTINCT period_month) FROM read_parquet(?)",
            [str(tmp_path / "dist" / "v1" / "fact_trade_hsn" / "year=2026" / "data.parquet")],
        ).fetchone()
        flow_periods = connection.execute(
            "SELECT source_id, count(DISTINCT period_end_date) FROM read_parquet(?) "
            "GROUP BY 1 ORDER BY 1",
            [
                str(
                    tmp_path
                    / "dist"
                    / "v1"
                    / "fact_institutional_flows"
                    / "year=2026"
                    / "data.parquet"
                )
            ],
        ).fetchall()
    finally:
        connection.close()
    assert trade_months == (2,)
    assert flow_periods == [("amfi_monthly", 2), ("nsdl_fpi_sectoral", 2)]


def test_overlapping_snapshots_resolve_duplicate_keys_deterministically(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw_cache"
    _write_nsdl(raw_dir)
    duplicate = _write_nsdl(raw_dir, name="FIIInvestSector_Nov302026-copy.html")
    sidecar = duplicate.with_name(duplicate.name + ".meta.json")
    metadata = json.loads(sidecar.read_text(encoding="utf-8"))
    metadata["period_end"] = "2026-10-31"
    _write_json(sidecar, metadata)
    _write_amfi(raw_dir)
    _write_tradestat(raw_dir)
    registry_dir = _write_registry(tmp_path)
    out_dir = tmp_path / "bronze"

    summary = stage_bronze(raw_dir, out_dir, registry_dir, SNAPSHOT)

    assert summary["sources"]["nsdl_fpi_sectoral"]["artifact_count"] == 2
    assert any("duplicate primary key" in warning for warning in summary["warnings"])

    connection = duckdb.connect()
    try:
        used_provenance = connection.execute(
            "SELECT DISTINCT _provenance_id FROM read_parquet(?) "
            "WHERE source_id = 'nsdl_fpi_sectoral' ORDER BY 1",
            [str(out_dir / "fact_institutional_flows.parquet")],
        ).fetchall()
    finally:
        connection.close()
    assert used_provenance == [("prov:nsdl_live:2026-11-30",)]

    again = tmp_path / "again"
    second = stage_bronze(raw_dir, again, registry_dir, SNAPSHOT)
    assert second == summary
    for name in (
        "fact_institutional_flows.parquet",
        "fact_trade_hsn.parquet",
        "meta_provenance.parquet",
        "published_grand_totals.json",
    ):
        assert (out_dir / name).read_bytes() == (again / name).read_bytes()


def test_snapshot_excludes_later_artifacts(tmp_path: Path) -> None:
    raw = _prepare_raw_cache(tmp_path)
    out_dir = tmp_path / "bronze"
    cutoff = date(2026, 10, 31)

    summary = stage_bronze(
        raw.raw_dir,
        out_dir,
        raw.registry_dir,
        cutoff,
        allow_missing_source=True,
    )

    assert "nsdl_fpi_sectoral" not in summary["sources"]
    assert set(summary["sources"]) == {"amfi_monthly", "tradestat_meidb"}
    assert any("skipped missing source" in warning for warning in summary["warnings"])

    connection = duckdb.connect()
    try:
        flow_dates = connection.execute(
            "SELECT DISTINCT period_end_date FROM read_parquet(?)",
            [str(out_dir / "fact_institutional_flows.parquet")],
        ).fetchall()
        trade_dates = connection.execute(
            "SELECT DISTINCT period_month FROM read_parquet(?)",
            [str(out_dir / "fact_trade_hsn.parquet")],
        ).fetchall()
    finally:
        connection.close()
    assert flow_dates == [(cutoff,)]
    assert all(value[0] <= cutoff for value in trade_dates)
    totals = json.loads((out_dir / "published_grand_totals.json").read_text(encoding="utf-8"))
    assert all(date.fromisoformat(row["period_end_date"]) <= cutoff for row in totals)


def test_missing_source_fails_loudly_unless_allowed(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw_cache"
    _write_nsdl(raw_dir)
    _write_amfi(raw_dir)
    registry_dir = _write_registry(tmp_path)

    with pytest.raises(StageBronzeError, match="tradestat_meidb"):
        stage_bronze(raw_dir, tmp_path / "strict", registry_dir, SNAPSHOT)

    out_dir = tmp_path / "lenient"
    summary = stage_bronze(
        raw_dir,
        out_dir,
        registry_dir,
        SNAPSHOT,
        allow_missing_source=True,
    )
    assert set(summary["sources"]) == {"amfi_monthly", "nsdl_fpi_sectoral"}
    assert any("skipped missing source" in warning for warning in summary["warnings"])
    assert any("tradestat_meidb" in warning for warning in summary["warnings"])
    assert summary["counts"]["fact_trade_hsn"] == 0
    assert (out_dir / "fact_trade_hsn.parquet").is_file()
    _assert_schema(out_dir / "fact_trade_hsn.parquet", FACT_TRADE_HSN_TABLE)


def test_missing_required_sidecar_field_fails_loudly(tmp_path: Path) -> None:
    raw_cache = tmp_path / "raw_cache"
    _write_nsdl(raw_cache, omit=frozenset({"raw_payload_sha256"}))
    raw_dir = raw_cache
    registry_dir = _write_registry(tmp_path)

    with pytest.raises(StageBronzeError, match="raw_payload_sha256"):
        stage_bronze(
            raw_dir,
            tmp_path / "bronze",
            registry_dir,
            SNAPSHOT,
            allow_missing_source=True,
        )


def test_sidecar_hash_mismatch_fails_loudly(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw_cache"
    raw_path = _write_amfi(raw_dir)
    sidecar = raw_path.with_name(raw_path.name + ".meta.json")
    metadata = json.loads(sidecar.read_text(encoding="utf-8"))
    metadata["sha256"] = "0" * 64
    _write_json(sidecar, metadata)
    registry_dir = _write_registry(tmp_path)

    with pytest.raises(StageBronzeError, match="digest mismatch"):
        stage_bronze(
            raw_dir,
            tmp_path / "bronze",
            registry_dir,
            SNAPSHOT,
            allow_missing_source=True,
        )


def test_revised_amfi_workbook_wins_for_same_month(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw_cache"
    _write_amfi(raw_dir, name="amfi_monthly_2026-10.xlsx", revised=False)
    revised = _write_amfi(
        raw_dir,
        name="amfi_monthly_2026-10-revised.xlsx",
        revised=True,
    )
    registry_dir = _write_registry(tmp_path)

    summary = stage_bronze(
        raw_dir,
        tmp_path / "bronze",
        registry_dir,
        SNAPSHOT,
        allow_missing_source=True,
    )

    assert summary["sources"]["amfi_monthly"]["artifacts"][0]["raw_path"] == str(revised)
    connection = duckdb.connect()
    try:
        statuses = connection.execute(
            "SELECT DISTINCT data_status FROM read_parquet(?)",
            [str(tmp_path / "bronze" / "fact_institutional_flows.parquet")],
        ).fetchall()
    finally:
        connection.close()
    assert statuses == [(DataStatus.REVISED.value,)]


def test_trade_stat_parser_is_patched_through_its_module(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_dir = tmp_path / "raw_cache"
    directory = raw_dir / "tradestat_meidb"
    directory.mkdir(parents=True)
    manifest = {
        "schema": "arthagraph.tradestat_meidb.manifest.v1",
        "source_id": "tradestat_meidb",
        "portal": "https://tradestat.commerce.gov.in/meidb/",
        "license_spdx_or_id": TRADESTAT_LICENSE,
        "retrieved_at_utc": RETRIEVED_AT,
        "upstream_updated_date": UPSTREAM_UPDATED,
        "files": [
            {
                "path": "synthetic.html",
                "period_month": "2026-04-01",
                "flow_direction": "export",
                "report": "value_usd_mn",
                "page_kind": "world",
            }
        ],
    }
    _write_json(directory / "meidb_2026-04-01_2026-04-30.json", manifest)
    registry_dir = _write_registry(tmp_path)

    def fake_parse(raw_path: Path, provenance_id: str) -> ParseResult:
        assert raw_path.name == "meidb_2026-04-01_2026-04-30.json"
        return ParseResult(
            provenance_id=provenance_id,
            rows=(
                FactTradeHsn(
                    period_month=date(2026, 4, 1),
                    flow_direction=FlowDirection.EXPORT,
                    hs_taxonomy=HsTaxonomy.ITC_HS_2026,
                    hsn_code="00005411",
                    partner_iso2="WL",
                    value_usd_mn=1.0,
                    value_inr_cr=83.0,
                    quantity=None,
                    unit_code=UnitCode.KGM,
                    implied_unit_price_usd=None,
                    data_status=DataStatus.PROVISIONAL,
                    provenance_id=provenance_id,
                ),
            ),
            published_grand_totals={"export:all:value_usd_mn": 1.0},
        )

    from adapters.tradestat_meidb import parse as tradestat_parse

    monkeypatch.setattr(tradestat_parse, "parse_artifact", fake_parse)
    out_dir = tmp_path / "bronze"
    summary = stage_bronze(
        raw_dir,
        out_dir,
        registry_dir,
        SNAPSHOT,
        allow_missing_source=True,
    )

    assert summary["counts"]["fact_trade_hsn"] == 1
    assert summary["counts"]["fact_institutional_flows"] == 0
    assert (
        summary["sources"]["tradestat_meidb"]["artifacts"][0]["provenance_id"]
        == "prov:tradestat_live:2026-04"
    )
    assert json.loads((out_dir / "published_grand_totals.json").read_text()) == [
        {
            "source_id": "tradestat_meidb",
            "period_end_date": "2026-04-30",
            "key": "export:all:value_usd_mn",
            "value": 1.0,
            "provenance_id": "prov:tradestat_live:2026-04",
        }
    ]
    _assert_schema(out_dir / "fact_institutional_flows.parquet", FACT_INSTITUTIONAL_FLOWS_TABLE)


def test_revised_trade_rows_beat_final_rows_for_the_same_key() -> None:
    from datetime import UTC, datetime

    from scripts.stage_bronze import _dedupe_rows, _trade_primary_key

    def row(value: float, status: DataStatus, provenance: str) -> FactTradeHsn:
        return FactTradeHsn(
            period_month=date(2026, 9, 1),
            flow_direction=FlowDirection.EXPORT,
            hs_taxonomy=HsTaxonomy.ITC_HS_2026,
            hsn_code="30049099",
            partner_iso2="US",
            value_usd_mn=value,
            value_inr_cr=value * 83.0,
            quantity=None,
            unit_code=UnitCode.KGM,
            implied_unit_price_usd=None,
            data_status=status,
            provenance_id=provenance,
        )

    final = row(1.0, DataStatus.FINAL, "prov:final")
    revised = row(2.0, DataStatus.REVISED, "prov:revised")
    # The final row is deliberately "fresher" by provenance date and retrieval
    # time. Revision status must still win, so the result cannot depend on which
    # file happened to be discovered last.
    freshness = {
        "prov:final": (
            date(2026, 12, 7),
            datetime(2026, 12, 7, 12, tzinfo=UTC),
            "prov:final",
        ),
        "prov:revised": (
            date(2026, 11, 1),
            datetime(2026, 11, 1, 12, tzinfo=UTC),
            "prov:revised",
        ),
    }

    for rows in ([final, revised], [revised, final]):
        winners, duplicates = _dedupe_rows(
            rows,
            key=_trade_primary_key,
            provenance_id=lambda item: item.provenance_id,
            status=lambda item: item.data_status,
            freshness=freshness,
        )
        assert duplicates == [_trade_primary_key(revised)]
        assert len(winners) == 1
        assert winners[0].value_usd_mn == 2.0
        assert winners[0].data_status is DataStatus.REVISED

    # Same-status duplicates still resolve by the freshest provenance.
    newer_final = row(3.0, DataStatus.FINAL, "prov:newer-final")
    freshness_with_newer = {
        **freshness,
        "prov:newer-final": (
            date(2026, 12, 8),
            datetime(2026, 12, 8, 12, tzinfo=UTC),
            "prov:newer-final",
        ),
    }
    winners, _ = _dedupe_rows(
        [final, newer_final],
        key=_trade_primary_key,
        provenance_id=lambda item: item.provenance_id,
        status=lambda item: item.data_status,
        freshness=freshness_with_newer,
    )
    assert winners[0].value_usd_mn == 3.0
