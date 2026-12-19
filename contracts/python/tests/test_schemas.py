"""JSON Schema export, determinism, and payload validation tests."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from arthagraph_contracts.api_models import (
    EntityRef,
    SearchIndexEntry,
    SearchIndexFile,
    SectorFlowPoint,
    SectorMetrics,
    SectorSlice,
)
from arthagraph_contracts.models import (
    SCHEMA_VERSION,
    DataStatus,
    FactTradeHsn,
    FlowDirection,
    HsTaxonomy,
    LicenseId,
    UnitCode,
)
from arthagraph_contracts.schema_catalog import (
    SCHEMA_DIALECT,
    SCHEMA_MODELS,
    export_schemas,
    schema_file_name,
    schema_id,
)
from jsonschema import Draft202012Validator

REPO_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_DIR = REPO_ROOT / "contracts" / "jsonschema"


def load_schema(model_name: str) -> dict[str, Any]:
    path = SCHEMA_DIR / schema_file_name(model_name)
    return json.loads(path.read_text(encoding="utf-8"))


def make_trade_fact() -> FactTradeHsn:
    return FactTradeHsn(
        period_month=date(2026, 1, 1),
        flow_direction=FlowDirection.EXPORT,
        hs_taxonomy=HsTaxonomy.ITC_HS_2022,
        hsn_code="84713010",
        partner_iso2="US",
        value_usd_mn=100.0,
        value_inr_cr=830.0,
        quantity=200.0,
        unit_code=UnitCode.NOS,
        implied_unit_price_usd=500_000.0,
        data_status=DataStatus.FINAL,
        provenance_id="prov:tradestat-2026-01",
    )


def make_sector_slice() -> SectorSlice:
    return SectorSlice(
        schema_version=SCHEMA_VERSION,
        generated_at_utc=datetime(2026, 1, 2, tzinfo=UTC),
        sector_id="sec:information-technology",
        slug="information-technology",
        canonical_name="Information Technology",
        description="Software, IT services, and hardware.",
        parent_sector_id=None,
        as_of_month=date(2026, 1, 1),
        coverage_months=12,
        metrics=SectorMetrics(
            fpi_net_12m_inr_cr=1.0,
            amfi_net_12m_inr_cr=2.0,
            fpi_auc_latest_inr_cr=3.0,
            amfi_aum_latest_inr_cr=4.0,
            trade_export_12m_usd_mn=5.0,
            trade_import_12m_usd_mn=6.0,
            yoy_export_pct=7.0,
            yoy_import_pct=8.0,
            china_import_share_pct=9.0,
            entity_count=1,
            hsn_count=1,
        ),
        timeseries=(
            SectorFlowPoint(
                month=date(2026, 1, 1),
                fpi_net_inr_cr=1.0,
                amfi_net_inr_cr=2.0,
                fpi_auc_inr_cr=3.0,
                amfi_aum_inr_cr=4.0,
                data_status=DataStatus.FINAL,
            ),
        ),
        top_entities=(
            EntityRef(
                entity_id="ent:infosys",
                display_name="Infosys",
                isin="INE009A01021",
                slug="infosys",
                primary_sector_id="sec:information-technology",
            ),
        ),
        divergence=None,
        provenance_ids=("prov:test-1",),
        licenses=(
            LicenseId.GODL_INDIA,
            LicenseId.UPSTREAM_ATTRIBUTED_NONCOMMERCIAL_RESEARCH,
        ),
        notes=(),
    )


def make_search_index() -> SearchIndexFile:
    return SearchIndexFile(
        schema_version=SCHEMA_VERSION,
        generated_at_utc=datetime(2026, 1, 2, tzinfo=UTC),
        entries=(
            SearchIndexEntry(
                id="sec:information-technology",
                kind="sector",
                label="Information Technology",
                subtitle="Technology",
                href="/sectors/information-technology",
                keywords=("IT", "software"),
                sector_ids=("sec:information-technology",),
                hsn_code=None,
                isin=None,
            ),
            SearchIndexEntry(
                id="ent:infosys",
                kind="entity",
                label="Infosys",
                subtitle="Information Technology",
                href="/entities/infosys",
                keywords=("INFY",),
                sector_ids=("sec:information-technology",),
                hsn_code=None,
                isin="INE009A01021",
            ),
        ),
    )


def test_committed_schemas_exist_with_metadata() -> None:
    for model_name in SCHEMA_MODELS:
        path = SCHEMA_DIR / schema_file_name(model_name)
        assert path.is_file(), f"missing schema file: {path}"
        schema = json.loads(path.read_text(encoding="utf-8"))
        assert schema["$id"] == schema_id(model_name)
        assert schema["$id"].startswith("https://arthagraph.dev/schemas/")
        assert schema["$schema"] == SCHEMA_DIALECT
        assert schema["title"] == model_name


def test_committed_index_covers_every_model() -> None:
    index = json.loads((SCHEMA_DIR / "index.json").read_text(encoding="utf-8"))
    assert index["schema_version"] == SCHEMA_VERSION
    entries = index["schemas"]
    assert set(entries) == set(SCHEMA_MODELS)
    assert entries == dict(sorted(entries.items()))

    for model_name, entry in entries.items():
        file_name = schema_file_name(model_name)
        assert entry["file"] == file_name
        assert entry["title"] == model_name
        payload = (SCHEMA_DIR / file_name).read_bytes()
        assert entry["sha256"] == hashlib.sha256(payload).hexdigest()


def test_export_is_byte_identical_across_runs(tmp_path: Path) -> None:
    first_dir = tmp_path / "first"
    second_dir = tmp_path / "second"
    first_entries = export_schemas(first_dir)
    second_entries = export_schemas(second_dir)

    assert first_entries == second_entries
    assert len(first_entries) == len(SCHEMA_MODELS)

    first_files = sorted(path.name for path in first_dir.iterdir())
    second_files = sorted(path.name for path in second_dir.iterdir())
    assert first_files == second_files
    assert "index.json" in first_files
    for name in first_files:
        assert (first_dir / name).read_bytes() == (second_dir / name).read_bytes()


def test_committed_schemas_match_fresh_export(tmp_path: Path) -> None:
    fresh_dir = tmp_path / "fresh"
    export_schemas(fresh_dir)
    for path in sorted(SCHEMA_DIR.iterdir()):
        if path.is_file() and path.suffix == ".json":
            assert path.read_bytes() == (fresh_dir / path.name).read_bytes(), (
                f"stale generated schema: {path.name}"
            )


def test_schemas_are_valid_draft_2020_12() -> None:
    for model_name in SCHEMA_MODELS:
        Draft202012Validator.check_schema(load_schema(model_name))


def test_fact_model_dump_validates_against_schema() -> None:
    fact = make_trade_fact()
    instance = fact.model_dump(mode="json", by_alias=True)
    schema = load_schema("FactTradeHsn")
    Draft202012Validator(schema).validate(instance)
    assert instance["_provenance_id"] == "prov:tradestat-2026-01"
    assert "provenance_id" not in instance


def test_api_sector_slice_json_validates_against_schema() -> None:
    instance = make_sector_slice().model_dump(mode="json", by_alias=True)
    Draft202012Validator(load_schema("SectorSlice")).validate(instance)


def test_api_search_index_json_validates_against_schema() -> None:
    instance = make_search_index().model_dump(mode="json", by_alias=True)
    Draft202012Validator(load_schema("SearchIndexFile")).validate(instance)


def test_fact_schema_rejects_noncanonical_instances() -> None:
    validator = Draft202012Validator(load_schema("FactTradeHsn"))
    instance = make_trade_fact().model_dump(mode="json", by_alias=True)
    instance["hsn_code"] = "8471301"
    errors = list(validator.iter_errors(instance))
    assert errors


def test_schema_catalog_uses_expected_ids() -> None:
    assert schema_id("FactInstitutionalFlow") == (
        "https://arthagraph.dev/schemas/fact_institutional_flow.schema.json"
    )
    assert schema_id("HsnSlice") == "https://arthagraph.dev/schemas/hsn_slice.schema.json"
    assert schema_file_name("SearchIndexFile") == "search_index_file.schema.json"


def test_dgca_manifest_license_is_distinct_and_preserves_existing_release() -> None:
    from arthagraph_contracts.api_models import ReleaseManifest

    golden = REPO_ROOT / "contracts/fixtures/api/v1/releases/latest.json"
    payload = json.loads(golden.read_text())
    prior = payload["licenses"]
    dgca = LicenseId.DGCA_WEBSITE_ATTRIBUTED_REUSE.value
    assert dgca not in prior
    validator = Draft202012Validator(load_schema("ReleaseManifest"))
    for licenses in ([dgca], [*prior, dgca]):
        candidate = {**payload, "licenses": licenses}
        validator.validate(candidate)
        reloaded = ReleaseManifest.model_validate_json(
            ReleaseManifest.model_validate_json(json.dumps(candidate)).model_dump_json()
        )
        assert reloaded.model_dump(mode="json")["licenses"] == licenses
    assert not validator.is_valid({**payload, "licenses": ["DGCA-unspecified"]})
