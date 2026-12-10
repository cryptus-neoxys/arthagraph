"""Golden-fixture audit tests for ArthaGraph Step 0.

These tests treat ``contracts/fixtures`` and ``contracts/jsonschema`` as generated
artifacts. They check inventory, schema validity, gzip budgets, Parquet shape and
content, API semantics, release-manifest checksums, and byte-level determinism of
the fixture generator.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pytest
from arthagraph_contracts.models import (
    FACT_INSTITUTIONAL_FLOWS_TABLE,
    FACT_TRADE_HSN_TABLE,
    HS_2026_EFFECTIVE_FROM,
    META_PROVENANCE_TABLE,
    RELEASE_ID_PATTERN,
    TableSpec,
)
from jsonschema import Draft202012Validator

REPO_ROOT = Path(__file__).resolve().parents[3]
CONTRACTS_DIR = REPO_ROOT / "contracts"
FIXTURES_DIR = CONTRACTS_DIR / "fixtures"
API_DIR = FIXTURES_DIR / "api" / "v1"
SCHEMA_DIR = CONTRACTS_DIR / "jsonschema"
GENERATOR_SCRIPT = "contracts/scripts/generate_golden_fixtures.py"

JSON_GZIP_BUDGET = 25_000
SEARCH_INDEX_GZIP_BUDGET = 150_000

REQUIRED_ARTIFACTS = (
    FIXTURES_DIR / "fact_institutional_flows.parquet",
    FIXTURES_DIR / "fact_trade_hsn.parquet",
    FIXTURES_DIR / "meta_provenance.parquet",
    API_DIR / "sectors" / "chemicals.json",
    API_DIR / "entities" / "INE463A01038.json",
    API_DIR / "hsn" / "29339990.json",
    API_DIR / "search-index.json",
    API_DIR / "releases" / "latest.json",
    API_DIR / "divergence" / "chemicals.json",
)

REQUIRED_API_MODELS = (
    "SectorSlice",
    "EntitySlice",
    "HsnSlice",
    "DivergenceCardData",
    "SearchIndexFile",
    "ReleaseManifest",
)

API_DIRECTORY_MODELS = {
    "sectors": "SectorSlice",
    "entities": "EntitySlice",
    "hsn": "HsnSlice",
    "divergence": "DivergenceCardData",
}

TABLE_SPECS: tuple[TableSpec, ...] = (
    FACT_INSTITUTIONAL_FLOWS_TABLE,
    FACT_TRADE_HSN_TABLE,
    META_PROVENANCE_TABLE,
)
TABLE_SPEC_BY_NAME = {spec.name: spec for spec in TABLE_SPECS}
PARQUET_PATHS = {spec.name: FIXTURES_DIR / f"{spec.name}.parquet" for spec in TABLE_SPECS}
EXPECTED_ROW_COUNTS = {
    FACT_INSTITUTIONAL_FLOWS_TABLE.name: 144,
    FACT_TRADE_HSN_TABLE.name: 1_568,
    META_PROVENANCE_TABLE.name: 72,
}

SEARCH_HREF_RE = re.compile(r"^/(sectors|entities|trade/hsn)/([^/]+)/$")
SEARCH_KIND_SECTIONS = {
    "sector": "sectors",
    "entity": "entities",
    "hsn": "trade/hsn",
}
SEARCH_SECTION_DIRECTORIES = {
    "sectors": "sectors",
    "entities": "entities",
    "trade/hsn": "hsn",
}

API_JSON_PATHS = tuple(sorted(path for path in API_DIR.rglob("*.json") if path.is_file()))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _gzip_size(data: bytes) -> int:
    return len(gzip.compress(data, compresslevel=9, mtime=0))


def _contract_relative_id(path: Path) -> str:
    return path.relative_to(CONTRACTS_DIR).as_posix()


def _api_relative_id(path: Path) -> str:
    return path.relative_to(API_DIR).as_posix()


def _expected_model_name(relative_path: Path) -> str | None:
    parts = relative_path.parts
    if len(parts) == 1:
        return "SearchIndexFile" if parts[0] == "search-index.json" else None
    if len(parts) != 2:
        return None
    if parts[0] == "releases":
        return "ReleaseManifest" if parts[1] == "latest.json" else None
    return API_DIRECTORY_MODELS.get(parts[0])


def _schema_index() -> dict[str, Any]:
    return _load_json(SCHEMA_DIR / "index.json")


def _schema(model_name: str) -> dict[str, Any]:
    entries = _schema_index()["schemas"]
    return _load_json(SCHEMA_DIR / entries[model_name]["file"])


@dataclass(frozen=True, slots=True)
class ParquetTable:
    """Columns and rows read from one committed Parquet fixture."""

    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]


def _read_parquet(connection: duckdb.DuckDBPyConnection, path: Path) -> ParquetTable:
    result = connection.execute("SELECT * FROM read_parquet(?)", [str(path)])
    columns = tuple(description[0] for description in result.description)
    return ParquetTable(columns=columns, rows=tuple(result.fetchall()))


@pytest.fixture(scope="module")
def parquet_tables(tmp_path_factory: pytest.TempPathFactory) -> dict[str, ParquetTable]:
    """Read every fixture Parquet through a genuinely read-only DuckDB connection."""
    database_path = tmp_path_factory.mktemp("fixture-audit") / "fixtures.duckdb"
    writer = duckdb.connect(str(database_path))
    writer.close()

    connection = duckdb.connect(str(database_path), read_only=True)
    try:
        return {name: _read_parquet(connection, path) for name, path in PARQUET_PATHS.items()}
    finally:
        connection.close()


def _column(table: ParquetTable, name: str) -> tuple[Any, ...]:
    index = table.columns.index(name)
    return tuple(row[index] for row in table.rows)


def _statuses_in_month(
    month_status_pairs: tuple[tuple[date, str], ...],
    *,
    year: int,
    month: int,
) -> set[str]:
    return {
        status for value, status in month_status_pairs if (value.year, value.month) == (year, month)
    }


def _fixture_hashes() -> dict[str, str]:
    return {
        path.relative_to(FIXTURES_DIR).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(FIXTURES_DIR.rglob("*"))
        if path.is_file()
    }


def _run_fixture_generator() -> None:
    result = subprocess.run(
        [sys.executable, GENERATOR_SCRIPT],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, (
        f"fixture generator exited with {result.returncode}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


# ---------------------------------------------------------------------------
# 1. Required artifacts
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", REQUIRED_ARTIFACTS, ids=_contract_relative_id)
def test_required_artifact_exists_and_is_nonempty(path: Path) -> None:
    assert path.is_file(), f"missing required fixture artifact: {path.relative_to(REPO_ROOT)}"
    assert path.stat().st_size > 0, f"empty fixture artifact: {path.relative_to(REPO_ROOT)}"


# ---------------------------------------------------------------------------
# 2. Schema validation
# ---------------------------------------------------------------------------


def test_schema_index_lists_required_models_and_loads_every_schema() -> None:
    index = _schema_index()
    assert index["schema_version"] == "1.0.0"
    schemas = index["schemas"]

    for model_name in REQUIRED_API_MODELS:
        assert model_name in schemas, f"{model_name} is missing from the schema index"

    for model_name, entry in schemas.items():
        assert entry["title"] == model_name
        schema_path = SCHEMA_DIR / entry["file"]
        assert schema_path.is_file(), f"missing schema file for {model_name}: {schema_path.name}"
        Draft202012Validator.check_schema(_load_json(schema_path))


def test_every_api_fixture_has_a_schema_mapping() -> None:
    unmapped = [
        relative.as_posix()
        for path in API_JSON_PATHS
        if (relative := path.relative_to(API_DIR)) and _expected_model_name(relative) is None
    ]
    assert not unmapped, f"unmapped API fixture JSON files: {unmapped}"


def test_every_api_fixture_validates_against_its_schema() -> None:
    for path in API_JSON_PATHS:
        relative = path.relative_to(API_DIR)
        model_name = _expected_model_name(relative)
        assert model_name is not None, f"unmapped API fixture: {relative.as_posix()}"
        errors = list(Draft202012Validator(_schema(model_name)).iter_errors(_load_json(path)))
        assert not errors, f"{relative.as_posix()} does not validate as {model_name}: " + "; ".join(
            error.message for error in errors
        )


# ---------------------------------------------------------------------------
# 3. Gzip budgets and JSON encoding
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", API_JSON_PATHS, ids=_api_relative_id)
def test_fixture_json_is_utf8_newline_terminated_and_within_gzip_budget(path: Path) -> None:
    data = path.read_bytes()
    text = data.decode("utf-8")
    assert isinstance(json.loads(text), dict)
    assert data.endswith(b"\n"), f"{_api_relative_id(path)} must end with a newline"

    gzip_bytes = _gzip_size(data)
    assert gzip_bytes < JSON_GZIP_BUDGET, (
        f"{_api_relative_id(path)} is {gzip_bytes} gzip bytes; budget is {JSON_GZIP_BUDGET}"
    )
    if path == API_DIR / "search-index.json":
        assert gzip_bytes < SEARCH_INDEX_GZIP_BUDGET


# ---------------------------------------------------------------------------
# 4. Parquet shape and content
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("table_name", tuple(PARQUET_PATHS))
def test_parquet_columns_match_table_spec_in_order(
    parquet_tables: dict[str, ParquetTable], table_name: str
) -> None:
    spec = TABLE_SPEC_BY_NAME[table_name]
    expected_columns = tuple(column.name for column in spec.columns)
    assert parquet_tables[table_name].columns == expected_columns


@pytest.mark.parametrize("table_name", tuple(PARQUET_PATHS))
def test_parquet_row_counts(parquet_tables: dict[str, ParquetTable], table_name: str) -> None:
    assert len(parquet_tables[table_name].rows) == EXPECTED_ROW_COUNTS[table_name]


def test_parquet_month_coverage(parquet_tables: dict[str, ParquetTable]) -> None:
    flows = parquet_tables[FACT_INSTITUTIONAL_FLOWS_TABLE.name]
    trade = parquet_tables[FACT_TRADE_HSN_TABLE.name]
    flow_months = {(value.year, value.month) for value in _column(flows, "period_end_date")}
    trade_months = {(value.year, value.month) for value in _column(trade, "period_month")}

    assert len(flow_months) == 24
    assert len(trade_months) == 24
    assert flow_months == trade_months


@pytest.mark.parametrize("table_name", tuple(PARQUET_PATHS))
def test_parquet_rows_are_sorted_by_table_sort_keys(
    parquet_tables: dict[str, ParquetTable], table_name: str
) -> None:
    spec = TABLE_SPEC_BY_NAME[table_name]
    table = parquet_tables[table_name]
    indexes = tuple(table.columns.index(name) for name in spec.sort_keys)
    projected = [tuple(row[index] for index in indexes) for row in table.rows]
    assert projected == sorted(projected), f"{table_name} is not sorted by {spec.sort_keys}"


def test_trade_rows_exclude_india_totals_and_negative_values(
    parquet_tables: dict[str, ParquetTable],
) -> None:
    trade = parquet_tables[FACT_TRADE_HSN_TABLE.name]
    assert "IN" not in set(_column(trade, "partner_iso2"))

    for column_name in (
        "value_usd_mn",
        "value_inr_cr",
        "quantity",
        "implied_unit_price_usd",
    ):
        for value in _column(trade, column_name):
            assert value is None or value >= 0, f"negative {column_name}: {value}"


def test_implied_unit_price_matches_value_and_quantity(
    parquet_tables: dict[str, ParquetTable],
) -> None:
    trade = parquet_tables[FACT_TRADE_HSN_TABLE.name]
    values = _column(trade, "value_usd_mn")
    quantities = _column(trade, "quantity")
    implied_prices = _column(trade, "implied_unit_price_usd")
    assert values

    for value, quantity, implied_prices_usd in zip(values, quantities, implied_prices, strict=True):
        assert quantity is not None and quantity > 0
        assert implied_prices_usd is not None
        expected = value * 1_000_000.0 / quantity
        tolerance = max(0.01, expected * 0.001)
        assert implied_prices_usd == pytest.approx(expected, rel=0, abs=tolerance)


def test_fact_provenance_ids_exist_and_have_no_orphans(
    parquet_tables: dict[str, ParquetTable],
) -> None:
    flows = parquet_tables[FACT_INSTITUTIONAL_FLOWS_TABLE.name]
    trade = parquet_tables[FACT_TRADE_HSN_TABLE.name]
    provenance = parquet_tables[META_PROVENANCE_TABLE.name]

    fact_ids = set(_column(flows, "_provenance_id")) | set(_column(trade, "_provenance_id"))
    provenance_ids = set(_column(provenance, "provenance_id"))
    assert fact_ids
    assert fact_ids <= provenance_ids, (
        f"facts reference unknown provenance IDs: {sorted(fact_ids - provenance_ids)}"
    )
    assert provenance_ids <= fact_ids, (
        f"orphan provenance rows never referenced by facts: {sorted(provenance_ids - fact_ids)}"
    )


def test_taxonomy_edition_switches_in_april_2026(
    parquet_tables: dict[str, ParquetTable],
) -> None:
    trade = parquet_tables[FACT_TRADE_HSN_TABLE.name]
    pairs = tuple(
        zip(
            _column(trade, "period_month"),
            _column(trade, "hs_taxonomy"),
            strict=True,
        )
    )

    assert {taxonomy for month, taxonomy in pairs if (month.year, month.month) == (2026, 3)} == {
        "itc_hs_2022"
    }
    assert {taxonomy for month, taxonomy in pairs if (month.year, month.month) == (2026, 4)} == {
        "itc_hs_2026"
    }
    assert all(
        taxonomy == "itc_hs_2022" for month, taxonomy in pairs if month < HS_2026_EFFECTIVE_FROM
    )
    assert all(
        taxonomy == "itc_hs_2026" for month, taxonomy in pairs if month >= HS_2026_EFFECTIVE_FROM
    )


def test_hsn_29420090_unit_code_breaks_at_april_2026(
    parquet_tables: dict[str, ParquetTable],
) -> None:
    trade = parquet_tables[FACT_TRADE_HSN_TABLE.name]
    triples = tuple(
        zip(
            _column(trade, "period_month"),
            _column(trade, "hsn_code"),
            _column(trade, "unit_code"),
            strict=True,
        )
    )

    before = {
        unit_code
        for month, hsn_code, unit_code in triples
        if hsn_code == "29420090" and month < HS_2026_EFFECTIVE_FROM
    }
    after = {
        unit_code
        for month, hsn_code, unit_code in triples
        if hsn_code == "29420090" and month >= HS_2026_EFFECTIVE_FROM
    }
    assert before == {"KGM"}
    assert after == {"NOS"}


def test_2026_split_codes_first_appear_in_april_2026(
    parquet_tables: dict[str, ParquetTable],
) -> None:
    trade = parquet_tables[FACT_TRADE_HSN_TABLE.name]
    pairs = tuple(
        zip(
            _column(trade, "period_month"),
            _column(trade, "hsn_code"),
            strict=True,
        )
    )

    for hsn_code in ("29339991", "29339999"):
        months = {month for month, code in pairs if code == hsn_code}
        assert months
        assert min(months) == HS_2026_EFFECTIVE_FROM


def test_april_2026_rows_are_provisional_and_may_2026_revised(
    parquet_tables: dict[str, ParquetTable],
) -> None:
    cases = (
        (FACT_INSTITUTIONAL_FLOWS_TABLE.name, "period_end_date"),
        (FACT_TRADE_HSN_TABLE.name, "period_month"),
    )
    for table_name, period_column in cases:
        table = parquet_tables[table_name]
        pairs = tuple(
            zip(
                _column(table, period_column),
                _column(table, "data_status"),
                strict=True,
            )
        )
        assert _statuses_in_month(pairs, year=2026, month=4) == {"provisional"}
        assert _statuses_in_month(pairs, year=2026, month=5) == {"revised"}


# ---------------------------------------------------------------------------
# 5. API semantics
# ---------------------------------------------------------------------------


def test_chemicals_sector_slice_semantics() -> None:
    sector = _load_json(API_DIR / "sectors" / "chemicals.json")
    assert len(sector["timeseries"]) == 24

    metrics = sector["metrics"]
    assert metrics["fpi_net_12m_inr_cr"] != 0
    assert metrics["amfi_net_12m_inr_cr"] != 0

    divergence = sector["divergence"]
    assert divergence is not None
    assert divergence["window_months"] == 6
    assert len(divergence["monthly"]) == 6
    assert divergence["fpi_direction"] == "outflow"
    assert divergence["absorption_ratio"] is None
    assert "market-wide" in divergence["headline"]
    assert divergence == _load_json(API_DIR / "divergence" / "chemicals.json")


def test_hsn_29339990_split_transition_suppresses_yoy() -> None:
    hsn = _load_json(API_DIR / "hsn" / "29339990.json")
    split_transitions = [
        transition
        for transition in hsn["taxonomy_transitions"]
        if transition["change_type"] == "split"
    ]
    assert len(split_transitions) == 1
    split = split_transitions[0]
    assert split["effective_from"] == "2026-04-01"
    assert split["from_taxonomy"] == "itc_hs_2022"
    assert split["to_taxonomy"] == "itc_hs_2026"
    assert tuple(split["successor_codes"]) == ("29339991", "29339999")
    assert split["unit_code_changed"] is True

    april_points = [point for point in hsn["timeseries"] if point["month"] == "2026-04-01"]
    assert len(april_points) == 1
    april = april_points[0]
    assert april["comparable_yoy"] is False
    assert april["yoy_export_pct"] is None
    assert april["yoy_import_pct"] is None


def test_hsn_29420090_unit_change_transition() -> None:
    hsn = _load_json(API_DIR / "hsn" / "29420090.json")
    unit_change_transitions = [
        transition
        for transition in hsn["taxonomy_transitions"]
        if transition["change_type"] == "unit_change"
    ]
    assert len(unit_change_transitions) == 1
    assert unit_change_transitions[0]["unit_code_changed"] is True

    april_points = [point for point in hsn["timeseries"] if point["month"] == "2026-04-01"]
    assert len(april_points) == 1
    assert april_points[0]["unit_code"] == "NOS"
    assert april_points[0]["comparable_yoy"] is False


def test_entity_slice_matches_hsn_exposures() -> None:
    entity = _load_json(API_DIR / "entities" / "INE463A01038.json")
    exposure_codes = [exposure["hsn_code"] for exposure in entity["exposures"]]
    assert exposure_codes == entity["hsn_codes"]
    assert entity["trade_timeseries"]


def test_search_index_hrefs_resolve_to_fixture_slices() -> None:
    search = _load_json(API_DIR / "search-index.json")
    entries = search["entries"]
    assert entries

    resolved: dict[str, set[str]] = {"sectors": set(), "entities": set(), "hsn": set()}
    for entry in entries:
        href = entry["href"]
        assert href.startswith("/")

        match = SEARCH_HREF_RE.fullmatch(href)
        assert match is not None, f"unexpected search href: {href}"
        section, value = match.groups()
        assert section == SEARCH_KIND_SECTIONS[entry["kind"]]
        directory = SEARCH_SECTION_DIRECTORIES[section]
        assert (API_DIR / directory / f"{value}.json").is_file(), (
            f"search entry points to a missing fixture: {href}"
        )
        resolved[directory].add(value)

    for directory, values in resolved.items():
        fixture_stems = {path.stem for path in (API_DIR / directory).glob("*.json")}
        assert fixture_stems == values

    for entry in entries:
        if entry["kind"] == "hsn":
            assert entry["hsn_code"] is not None
            assert entry["isin"] is None
        elif entry["kind"] == "entity":
            assert entry["isin"] is not None
            assert entry["hsn_code"] is None


# ---------------------------------------------------------------------------
# 6. Release manifest
# ---------------------------------------------------------------------------


def test_release_manifest_checksums_and_inventory() -> None:
    manifest = _load_json(API_DIR / "releases" / "latest.json")
    files = manifest["files"]
    assert files

    listed_paths = {entry["path"] for entry in files}
    expected_paths = {
        path.relative_to(API_DIR).as_posix()
        for path in API_JSON_PATHS
        if path.relative_to(API_DIR) != Path("releases/latest.json")
    }
    assert listed_paths == expected_paths
    assert len(listed_paths) == len(files)

    for entry in files:
        path = API_DIR / entry["path"]
        assert path.is_file(), f"manifest references missing file: {entry['path']}"
        data = path.read_bytes()
        assert entry["sha256"] == hashlib.sha256(data).hexdigest()
        assert entry["bytes"] == len(data)
        assert entry["gzip_bytes"] == _gzip_size(data)
        assert entry["schema_name"] == _expected_model_name(Path(entry["path"]))

    assert manifest["total_gzip_bytes"] == sum(entry["gzip_bytes"] for entry in files)
    assert manifest["checksum_algorithm"] == "sha256"
    assert re.fullmatch(RELEASE_ID_PATTERN, manifest["release_id"]) is not None


def test_release_manifest_reconciliation_passes() -> None:
    manifest = _load_json(API_DIR / "releases" / "latest.json")
    checks = manifest["reconciliation"]
    assert checks
    for check in checks:
        assert check["status"] == "pass"
        assert check["published_total_usd_mn"] == pytest.approx(
            check["computed_total_usd_mn"], rel=0, abs=1e-6
        )


# ---------------------------------------------------------------------------
# 7. Determinism
# ---------------------------------------------------------------------------


def test_fixture_generation_is_byte_deterministic() -> None:
    before = _fixture_hashes()
    assert before

    _run_fixture_generator()
    after_first = _fixture_hashes()

    _run_fixture_generator()
    after_second = _fixture_hashes()

    assert after_first == before, "first generator run changed committed fixture bytes"
    assert after_second == after_first, "second generator run changed fixture bytes"
