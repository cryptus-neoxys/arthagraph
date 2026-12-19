"""Contract tests for strict models, helpers, and table specifications."""

from __future__ import annotations

import string
from dataclasses import FrozenInstanceError
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from arthagraph_contracts.api_models import (
    TOTAL_MARKET_EQUITY_SECTOR_ID,
    DivergenceCardData,
    DivergencePoint,
    SectorFlowPoint,
)
from arthagraph_contracts.models import (
    FACT_INSTITUTIONAL_FLOWS_TABLE,
    FACT_TRADE_HSN_TABLE,
    META_PROVENANCE_TABLE,
    REGISTRY_ENTITIES_TABLE,
    REGISTRY_HSN_CONCORDANCE_TABLE,
    REGISTRY_HSN_MAPPING_TABLE,
    REGISTRY_SECTORS_TABLE,
    AdapterProtocol,
    Cadence,
    ConcordanceChange,
    ConfidenceFlag,
    DataStatus,
    ExposureRole,
    FactInstitutionalFlow,
    FactTradeHsn,
    FetchPeriod,
    FlowDirection,
    HsnCode,
    HsTaxonomy,
    InstrumentClass,
    LicenseId,
    ListingStatus,
    MetaProvenance,
    ParseResult,
    RawArtifact,
    RegistryEntity,
    RegistryHsnConcordance,
    RegistryHsnMapping,
    RegistrySector,
    ReviewStatus,
    UnitCode,
    compute_isin_check_digit,
    normalize_hsn_code,
    validate_isin,
)
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def make_flow(**overrides: object) -> FactInstitutionalFlow:
    values: dict[str, object] = {
        "period_end_date": date(2026, 1, 31),
        "cadence": Cadence.MONTHLY,
        "source_id": "nsdl_fpi",
        "canonical_sector_id": "sec:financial-services",
        "instrument_class": InstrumentClass.EQUITY,
        "net_flow_inr_cr": 123.45,
        "auc_or_aum_inr_cr": 678.9,
        "data_status": DataStatus.FINAL,
        "provenance_id": "prov:nsdl-2026-01",
    }
    values.update(overrides)
    return FactInstitutionalFlow.model_validate(values)


def make_trade(**overrides: object) -> FactTradeHsn:
    values: dict[str, object] = {
        "period_month": date(2026, 1, 1),
        "flow_direction": FlowDirection.EXPORT,
        "hs_taxonomy": HsTaxonomy.ITC_HS_2022,
        "hsn_code": "84713010",
        "partner_iso2": "US",
        "value_usd_mn": 100.0,
        "value_inr_cr": 830.0,
        "quantity": 200.0,
        "unit_code": UnitCode.NOS,
        "implied_unit_price_usd": 500_000.0,
        "data_status": DataStatus.FINAL,
        "provenance_id": "prov:tradestat-2026-01",
    }
    values.update(overrides)
    return FactTradeHsn.model_validate(values)


def make_meta(**overrides: object) -> MetaProvenance:
    values: dict[str, object] = {
        "provenance_id": "prov:nsdl-2026-01",
        "source_authority": "National Securities Depository Limited",
        "source_portal": "https://www.fpi.nsdl.co.in/",
        "license_spdx_or_id": LicenseId.UPSTREAM_ATTRIBUTED_NONCOMMERCIAL_RESEARCH,
        "retrieved_at_utc": datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
        "upstream_updated_date": date(2026, 1, 1),
        "raw_payload_sha256": "a" * 64,
        "parser_git_sha": "b" * 40,
        "parser_version": "1.2.3",
        "confidence_flag": ConfidenceFlag.HIGH,
    }
    values.update(overrides)
    return MetaProvenance.model_validate(values)


def make_sector(**overrides: object) -> RegistrySector:
    values: dict[str, object] = {
        "sector_id": "sec:information-technology",
        "canonical_name": "Information Technology",
        "slug": "information-technology",
        "description": "Software, IT services, and hardware.",
        "parent_sector_id": None,
        "aliases": ("IT",),
        "nsdl_labels": ("Information Technology",),
        "amfi_labels": ("IT - Software",),
        "taxonomy_version": "2026.1",
        "review_status": ReviewStatus.HUMAN_VERIFIED,
        "evidence_urls": ("https://example.com/sector",),
    }
    values.update(overrides)
    return RegistrySector.model_validate(values)


def make_entity(**overrides: object) -> RegistryEntity:
    values: dict[str, object] = {
        "entity_id": "ent:infosys",
        "isin": "INE009A01021",
        "legal_name": "Infosys Limited",
        "display_name": "Infosys",
        "slug": "infosys",
        "nse_symbol": "INFY",
        "bse_scrip_code": "500209",
        "sector_ids": ("sec:information-technology",),
        "hsn_codes": ("84713010",),
        "listing_status": ListingStatus.LISTED,
        "lei": None,
        "wikidata_qid": "Q201006",
        "website_url": "https://www.infosys.com",
        "aliases": ("Infosys Technologies",),
        "review_status": ReviewStatus.HUMAN_VERIFIED,
        "evidence_urls": ("https://example.com/entity",),
    }
    values.update(overrides)
    return RegistryEntity.model_validate(values)


def make_mapping(**overrides: object) -> RegistryHsnMapping:
    values: dict[str, object] = {
        "entity_id": "ent:infosys",
        "hs_taxonomy": HsTaxonomy.ITC_HS_2022,
        "hsn_code": "84713010",
        "exposure_role": ExposureRole.EXPORTER,
        "is_primary": True,
        "evidence_url": "https://example.com/mapping",
        "evidence_note": "Annual report segment disclosure.",
        "confidence": 0.9,
        "review_status": ReviewStatus.HUMAN_VERIFIED,
    }
    values.update(overrides)
    return RegistryHsnMapping.model_validate(values)


def make_concordance(**overrides: object) -> RegistryHsnConcordance:
    values: dict[str, object] = {
        "from_taxonomy": HsTaxonomy.ITC_HS_2022,
        "from_hsn_code": "84713010",
        "to_taxonomy": HsTaxonomy.ITC_HS_2026,
        "to_hsn_code": "84713090",
        "change_type": ConcordanceChange.RENUMBERED,
        "effective_from": date(2026, 4, 1),
        "unit_code_changed": False,
        "notes": "Renumbered in the 2026 edition.",
        "source_url": "https://example.com/concordance",
        "review_status": ReviewStatus.HUMAN_VERIFIED,
    }
    values.update(overrides)
    return RegistryHsnConcordance.model_validate(values)


# ---------------------------------------------------------------------------
# Table specifications
# ---------------------------------------------------------------------------

TABLE_MODEL_PAIRS = (
    (FACT_INSTITUTIONAL_FLOWS_TABLE, FactInstitutionalFlow),
    (FACT_TRADE_HSN_TABLE, FactTradeHsn),
    (META_PROVENANCE_TABLE, MetaProvenance),
    (REGISTRY_SECTORS_TABLE, RegistrySector),
    (REGISTRY_ENTITIES_TABLE, RegistryEntity),
    (REGISTRY_HSN_MAPPING_TABLE, RegistryHsnMapping),
    (REGISTRY_HSN_CONCORDANCE_TABLE, RegistryHsnConcordance),
)


def _model_column_names(model: type[FactInstitutionalFlow] | type[FactTradeHsn]) -> set[str]:
    return {field.alias or name for name, field in model.model_fields.items()}


@pytest.mark.parametrize(("table", "model"), TABLE_MODEL_PAIRS)
def test_column_specs_match_model_fields(table: object, model: type[object]) -> None:
    names = _model_column_names(model)  # type: ignore[arg-type]
    actual = {column.name for column in table.columns}  # type: ignore[attr-defined]
    assert actual == names
    assert len(actual) == len(table.columns)  # type: ignore[attr-defined]
    expected_order = [
        field.alias or name
        for name, field in model.model_fields.items()  # type: ignore[attr-defined]
    ]
    assert [column.name for column in table.columns] == expected_order  # type: ignore[attr-defined]


@pytest.mark.parametrize(("table", "model"), TABLE_MODEL_PAIRS)
def test_primary_and_sort_keys_exist(table: object, model: type[object]) -> None:
    names = _model_column_names(model)  # type: ignore[arg-type]
    assert set(table.primary_key) <= names  # type: ignore[attr-defined]
    assert set(table.sort_keys) <= names  # type: ignore[attr-defined]
    assert table.compression == "zstd"  # type: ignore[attr-defined]


def test_provenance_column_is_literal_alias() -> None:
    names = {column.name for column in FACT_INSTITUTIONAL_FLOWS_TABLE.columns}
    assert "_provenance_id" in names
    assert "provenance_id" not in names
    assert "provenance_id" in FactInstitutionalFlow.model_fields
    assert FactInstitutionalFlow.model_fields["provenance_id"].alias == "_provenance_id"


def test_expected_sort_keys() -> None:
    assert FACT_INSTITUTIONAL_FLOWS_TABLE.sort_keys == (
        "period_end_date",
        "source_id",
        "canonical_sector_id",
        "instrument_class",
    )
    assert FACT_TRADE_HSN_TABLE.sort_keys == (
        "period_month",
        "hs_taxonomy",
        "hsn_code",
        "flow_direction",
        "partner_iso2",
    )
    assert META_PROVENANCE_TABLE.sort_keys == ("provenance_id",)


# ---------------------------------------------------------------------------
# Strictness
# ---------------------------------------------------------------------------


def test_extra_fields_are_rejected() -> None:
    with pytest.raises(ValidationError):
        FactInstitutionalFlow(
            period_end_date=date(2026, 1, 31),
            cadence=Cadence.MONTHLY,
            source_id="nsdl_fpi",
            canonical_sector_id="sec:financial-services",
            instrument_class=InstrumentClass.EQUITY,
            net_flow_inr_cr=1.0,
            auc_or_aum_inr_cr=None,
            data_status=DataStatus.FINAL,
            provenance_id="prov:x",
            unexpected="nope",
        )


def test_extra_fields_are_rejected_in_api_models() -> None:
    with pytest.raises(ValidationError):
        SectorFlowPoint(
            month=date(2026, 1, 1),
            fpi_net_inr_cr=1.0,
            amfi_net_inr_cr=2.0,
            fpi_auc_inr_cr=3.0,
            amfi_aum_inr_cr=4.0,
            data_status=DataStatus.FINAL,
            unexpected="nope",
        )


def test_string_to_float_coercion_is_rejected() -> None:
    with pytest.raises(ValidationError):
        make_flow(net_flow_inr_cr="123.45")


def test_bool_to_float_coercion_is_rejected() -> None:
    with pytest.raises(ValidationError):
        make_flow(net_flow_inr_cr=True)


def test_string_to_date_coercion_is_rejected() -> None:
    with pytest.raises(ValidationError):
        make_trade(period_month="2026-01-01")


def test_naive_datetime_is_rejected() -> None:
    with pytest.raises(ValidationError):
        make_meta(retrieved_at_utc=datetime(2026, 1, 2, 3, 4, 5))


def test_aware_datetime_is_normalized_to_utc() -> None:
    ist = timezone(timedelta(hours=5, minutes=30))
    meta = make_meta(retrieved_at_utc=datetime(2026, 1, 2, 8, 34, 5, tzinfo=ist))
    assert meta.retrieved_at_utc.tzinfo is not None
    assert meta.retrieved_at_utc.utcoffset() == timedelta(0)
    assert meta.retrieved_at_utc == datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def test_models_are_frozen() -> None:
    flow = make_flow()
    with pytest.raises(ValidationError):
        flow.net_flow_inr_cr = 1.0  # type: ignore[misc]


def test_seven_digit_hsn_is_rejected() -> None:
    with pytest.raises(ValidationError):
        make_trade(hsn_code="8471301")


def test_bad_isin_is_rejected() -> None:
    with pytest.raises(ValidationError):
        make_entity(isin="INE009A01022")


def test_lowercase_isin_is_rejected() -> None:
    with pytest.raises(ValidationError):
        make_entity(isin="ine009a01021")


def test_india_partner_rows_are_rejected() -> None:
    with pytest.raises(ValidationError):
        make_trade(partner_iso2="IN")


def test_month_must_be_first_of_month() -> None:
    with pytest.raises(ValidationError):
        make_trade(period_month=date(2026, 1, 15))


def test_hs_2026_taxonomy_required_from_april_2026() -> None:
    with pytest.raises(ValidationError):
        make_trade(period_month=date(2026, 4, 1), hs_taxonomy=HsTaxonomy.ITC_HS_2022)
    accepted = make_trade(period_month=date(2026, 4, 1), hs_taxonomy=HsTaxonomy.ITC_HS_2026)
    assert accepted.hs_taxonomy is HsTaxonomy.ITC_HS_2026


def test_hs_2026_taxonomy_forbidden_before_april_2026() -> None:
    with pytest.raises(ValidationError):
        make_trade(period_month=date(2026, 3, 1), hs_taxonomy=HsTaxonomy.ITC_HS_2026)


def test_implied_price_requires_positive_quantity() -> None:
    with pytest.raises(ValidationError):
        make_trade(quantity=None, implied_unit_price_usd=1.0)
    with pytest.raises(ValidationError):
        make_trade(quantity=0.0, implied_unit_price_usd=1.0)
    accepted = make_trade(quantity=None, implied_unit_price_usd=None)
    assert accepted.implied_unit_price_usd is None


def test_implied_price_tolerance() -> None:
    # Calculated price is 500,000; tolerance is max(0.01, 500.0) = 500.0.
    make_trade(implied_unit_price_usd=500_400.0)
    with pytest.raises(ValidationError):
        make_trade(implied_unit_price_usd=501_000.0)


def test_negative_values_are_rejected() -> None:
    with pytest.raises(ValidationError):
        make_trade(value_usd_mn=-1.0)
    with pytest.raises(ValidationError):
        make_trade(quantity=-1.0)


def test_registry_requires_at_least_one_sector_id() -> None:
    with pytest.raises(ValidationError):
        make_entity(sector_ids=())


def test_registry_requires_evidence() -> None:
    with pytest.raises(ValidationError):
        make_entity(evidence_urls=())


def test_registry_hsn_codes_must_be_unique() -> None:
    with pytest.raises(ValidationError):
        make_entity(hsn_codes=("84713010", "84713010"))


def test_registry_evidence_urls_must_be_https() -> None:
    with pytest.raises(ValidationError):
        make_sector(evidence_urls=("http://example.com/sector",))


def test_confidence_must_be_between_zero_and_one() -> None:
    with pytest.raises(ValidationError):
        make_mapping(confidence=1.5)
    with pytest.raises(ValidationError):
        make_mapping(confidence=-0.1)


def test_retired_concordance_has_no_successor() -> None:
    retired = make_concordance(
        change_type=ConcordanceChange.RETIRED,
        to_hsn_code=None,
    )
    assert retired.to_hsn_code is None
    with pytest.raises(ValidationError):
        make_concordance(change_type=ConcordanceChange.RETIRED, to_hsn_code="84713090")


def test_non_retired_concordance_needs_successor() -> None:
    with pytest.raises(ValidationError):
        make_concordance(change_type=ConcordanceChange.SPLIT, to_hsn_code=None)


def test_hsn_code_alias_accepts_both_names() -> None:
    by_name = make_flow()
    by_alias = FactInstitutionalFlow.model_validate(
        {
            "period_end_date": date(2026, 1, 31),
            "cadence": Cadence.MONTHLY,
            "source_id": "nsdl_fpi",
            "canonical_sector_id": "sec:financial-services",
            "instrument_class": InstrumentClass.EQUITY,
            "net_flow_inr_cr": 1.0,
            "auc_or_aum_inr_cr": None,
            "data_status": DataStatus.FINAL,
            "_provenance_id": "prov:alias",
        }
    )
    assert by_name.provenance_id == "prov:nsdl-2026-01"
    assert by_alias.provenance_id == "prov:alias"
    assert by_alias.model_dump(by_alias=True)["_provenance_id"] == "prov:alias"


# ---------------------------------------------------------------------------
# ISIN helpers
# ---------------------------------------------------------------------------

KNOWN_ISINS = (
    "INE463A01038",
    "INE769A01020",
    "INE647A01010",
    "INE044A01036",
    "INE361B01024",
)


@pytest.mark.parametrize("isin", KNOWN_ISINS)
def test_known_isins_validate(isin: str) -> None:
    assert validate_isin(isin) == isin
    assert compute_isin_check_digit(isin[:11]) == isin[-1]


def test_lowercase_isin_helper_rejects() -> None:
    with pytest.raises(ValueError, match="uppercase"):
        validate_isin("ine463a01038")


def test_isin_check_digit_rejects_wrong_shape() -> None:
    with pytest.raises(ValueError):
        compute_isin_check_digit("INVALID")
    with pytest.raises(ValueError):
        compute_isin_check_digit("ine463a0103")


@st.composite
def isin_bodies(draw: st.DrawFn) -> str:
    prefix = draw(st.text(alphabet=string.ascii_uppercase, min_size=2, max_size=2))
    rest = draw(st.text(alphabet=string.ascii_uppercase + string.digits, min_size=9, max_size=9))
    return prefix + rest


@settings(max_examples=50, deadline=None, derandomize=True)
@given(body=isin_bodies())
def test_isin_check_digit_roundtrip(body: str) -> None:
    check_digit = compute_isin_check_digit(body)
    assert len(check_digit) == 1
    assert check_digit.isdigit()
    isin = body + check_digit
    assert validate_isin(isin) == isin
    wrong_digit = str((int(check_digit) + 1) % 10)
    with pytest.raises(ValueError):
        validate_isin(body + wrong_digit)


# ---------------------------------------------------------------------------
# HSN normalisation
# ---------------------------------------------------------------------------


@settings(max_examples=50, deadline=None, derandomize=True)
@given(value=st.text(alphabet=string.digits, min_size=4, max_size=8))
def test_normalize_hsn_code_pads_to_eight(value: str) -> None:
    normalized = normalize_hsn_code(value)
    assert normalized == value.zfill(8)
    assert len(normalized) == 8


def test_normalize_hsn_code_strips_spaces_and_dots() -> None:
    assert normalize_hsn_code("84 71 30 10") == "84713010"
    assert normalize_hsn_code("8471.30.10") == "84713010"
    assert normalize_hsn_code("12.34") == "00001234"


@pytest.mark.parametrize("value", ["", "123", "123456789", "abcd", "12a4", "  "])
def test_normalize_hsn_code_rejects_bad_input(value: str) -> None:
    with pytest.raises(ValueError):
        normalize_hsn_code(value)


def test_hsn_code_type_alias() -> None:
    from pydantic import TypeAdapter

    adapter = TypeAdapter(HsnCode)
    assert adapter.validate_python("84713010") == "84713010"
    with pytest.raises(ValidationError):
        adapter.validate_python("8471301")


# ---------------------------------------------------------------------------
# Adapter types and protocol
# ---------------------------------------------------------------------------


def test_fetch_period_validates_order() -> None:
    period = FetchPeriod(start=date(2026, 1, 1), end=date(2026, 1, 31), cadence=Cadence.MONTHLY)
    assert period.start < period.end
    with pytest.raises(ValueError, match="end"):
        FetchPeriod(start=date(2026, 2, 1), end=date(2026, 1, 1), cadence=Cadence.MONTHLY)


def test_raw_artifact_normalizes_timestamp() -> None:
    ist = timezone(timedelta(hours=5, minutes=30))
    artifact = RawArtifact(
        path=Path("raw/nsdl.csv"),
        sha256="c" * 64,
        source_url="https://www.fpi.nsdl.co.in/report.csv",
        retrieved_at_utc=datetime(2026, 1, 2, 8, 34, 5, tzinfo=ist),
        content_type="text/csv",
        size_bytes=42,
    )
    assert artifact.retrieved_at_utc == datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert artifact.retrieved_at_utc.utcoffset() == timedelta(0)


def test_raw_artifact_rejects_bad_values() -> None:
    with pytest.raises(ValueError):
        RawArtifact(
            path=Path("raw/nsdl.csv"),
            sha256="not-a-hash",
            source_url="https://example.com",
            retrieved_at_utc=datetime(2026, 1, 2, tzinfo=UTC),
            content_type="text/csv",
            size_bytes=1,
        )
    with pytest.raises(ValueError):
        RawArtifact(
            path=Path("raw/nsdl.csv"),
            sha256="c" * 64,
            source_url="http://example.com",
            retrieved_at_utc=datetime(2026, 1, 2, tzinfo=UTC),
            content_type="text/csv",
            size_bytes=1,
        )
    with pytest.raises(ValueError):
        RawArtifact(
            path=Path("raw/nsdl.csv"),
            sha256="c" * 64,
            source_url="https://example.com",
            retrieved_at_utc=datetime(2026, 1, 2),
            content_type="text/csv",
            size_bytes=1,
        )


def test_parse_result_accepts_valid_totals() -> None:
    result = ParseResult(
        provenance_id="prov:nsdl-2026-01",
        rows=(make_flow(),),
        published_grand_totals={
            "export:all:value_usd_mn": 100.0,
            "import:all:value_inr_cr": 200.0,
            "export:electronics:quantity": 300.0,
        },
        warnings=("one row skipped",),
        skipped_row_count=1,
    )
    assert result.rows[0].provenance_id == "prov:nsdl-2026-01"
    assert result.warnings == ("one row skipped",)
    assert result.skipped_row_count == 1


def test_parse_result_defaults() -> None:
    result = ParseResult(
        provenance_id="prov:nsdl-2026-01",
        rows=(),
        published_grand_totals={},
    )
    assert result.warnings == ()
    assert result.skipped_row_count == 0


@pytest.mark.parametrize(
    "provenance_id",
    ["", "nsdl", "prov:", "prov:-bad", "PROV:UPPER"],
)
def test_parse_result_rejects_bad_provenance(provenance_id: str) -> None:
    with pytest.raises(ValueError, match="provenance_id"):
        ParseResult(
            provenance_id=provenance_id,
            rows=(),
            published_grand_totals={},
        )


def test_parse_result_rejects_negative_skipped_count() -> None:
    with pytest.raises(ValueError, match="skipped_row_count"):
        ParseResult(
            provenance_id="prov:nsdl-2026-01",
            rows=(),
            published_grand_totals={},
            skipped_row_count=-1,
        )


@pytest.mark.parametrize(
    "key",
    [
        "export:all:value",
        "export:ALL:value_usd_mn",
        "total:all:value_usd_mn",
        "export:all:quantity:extra",
        "",
    ],
)
def test_parse_result_rejects_bad_grand_total_keys(key: str) -> None:
    with pytest.raises(ValueError, match="published grand total key"):
        ParseResult(
            provenance_id="prov:nsdl-2026-01",
            rows=(),
            published_grand_totals={key: 1.0},
        )


def test_parse_result_is_frozen() -> None:
    result = ParseResult(
        provenance_id="prov:nsdl-2026-01",
        rows=(),
        published_grand_totals={},
    )
    with pytest.raises(FrozenInstanceError):
        result.skipped_row_count = 1  # type: ignore[misc]


class FakeAdapter(AdapterProtocol):
    """Minimal protocol implementation used to exercise the adapter contract."""

    source_id = "fake_source"
    cadence = Cadence.MONTHLY
    license_id = LicenseId.GODL_INDIA

    def fetch(self, period: FetchPeriod, out_dir: Path) -> RawArtifact:
        return RawArtifact(
            path=out_dir / f"{period.start.isoformat()}.csv",
            sha256="d" * 64,
            source_url="https://example.com/fake.csv",
            retrieved_at_utc=datetime(2026, 1, 2, tzinfo=UTC),
            content_type="text/csv",
            size_bytes=10,
        )

    def parse(self, raw_path: Path, provenance_id: str) -> ParseResult:
        if not raw_path.exists():
            return ParseResult(
                provenance_id=provenance_id,
                rows=(),
                published_grand_totals={},
                warnings=(f"missing fixture: {raw_path}",),
            )
        return ParseResult(
            provenance_id=provenance_id,
            rows=(make_flow(provenance_id=provenance_id),),
            published_grand_totals={"export:all:value_usd_mn": 1.0},
        )


def test_adapter_protocol_is_abstract() -> None:
    with pytest.raises(TypeError):
        AdapterProtocol()  # type: ignore[abstract]


def test_fake_adapter_roundtrip(tmp_path: Path) -> None:
    adapter = FakeAdapter()
    assert adapter.source_id == "fake_source"
    assert adapter.cadence is Cadence.MONTHLY
    assert adapter.license_id is LicenseId.GODL_INDIA

    period = FetchPeriod(start=date(2026, 1, 1), end=date(2026, 1, 31), cadence=Cadence.MONTHLY)
    artifact = adapter.fetch(period, tmp_path)
    assert artifact.path == tmp_path / "2026-01-01.csv"

    raw_path = tmp_path / "missing.csv"
    result = adapter.parse(raw_path, "prov:fake-2026-01")
    assert result.warnings == (f"missing fixture: {raw_path}",)

    raw_path.write_text("not really a csv", encoding="utf-8")
    parsed = adapter.parse(raw_path, "prov:fake-2026-01")
    assert len(parsed.rows) == 1
    assert parsed.rows[0].provenance_id == "prov:fake-2026-01"
    assert parsed.published_grand_totals == {"export:all:value_usd_mn": 1.0}


def _divergence_card(**overrides: object) -> DivergenceCardData:
    values = {
        "schema_version": "1.0.0",
        "generated_at_utc": datetime(2026, 12, 1, tzinfo=UTC),
        "sector_id": "sec:chemicals",
        "sector_name": "Chemicals",
        "slug": "chemicals",
        "as_of_month": date(2026, 11, 1),
        "window_months": 1,
        "fpi_net_inr_cr": -100.0,
        "domestic_net_inr_cr": 120.0,
        "absorption_ratio": 1.2,
        "fpi_direction": "outflow",
        "headline": "Sector FPI sold against market-wide equity demand",
        "subhead": "1-month sector FPI net vs market-wide AMFI equity MF inflow",
        "monthly": (
            DivergencePoint(
                month=date(2026, 11, 1),
                fpi_net_inr_cr=-100.0,
                domestic_net_inr_cr=120.0,
            ),
        ),
        "source_note": "NSDL FPI equity; AMFI domestic equity is market-wide.",
        "license": LicenseId.UPSTREAM_ATTRIBUTED_NONCOMMERCIAL_RESEARCH,
    }
    values.update(overrides)
    return DivergenceCardData(**values)  # type: ignore[arg-type]


def test_sector_divergence_card_rejects_market_wide_absorption() -> None:
    with pytest.raises(ValidationError, match="only valid for sec:total-market-equity"):
        _divergence_card()


def test_sector_divergence_card_allows_no_absorption() -> None:
    card = _divergence_card(absorption_ratio=None)
    assert card.absorption_ratio is None


def test_market_divergence_card_allows_absorption() -> None:
    card = _divergence_card(
        sector_id=TOTAL_MARKET_EQUITY_SECTOR_ID,
        sector_name="Total Market Equity",
        slug="total-market-equity",
    )
    assert card.absorption_ratio == 1.2


def test_dgca_terms_require_dgca_provenance() -> None:
    license_id = LicenseId.DGCA_WEBSITE_ATTRIBUTED_REUSE
    with pytest.raises(ValueError, match="DGCA website policy requires DGCA provenance"):
        make_meta(license_spdx_or_id=license_id)
    record = make_meta(
        provenance_id="prov:dgca_aviation-2026-03",
        source_authority="Directorate General of Civil Aviation",
        source_portal="https://www.dgca.gov.in/",
        license_spdx_or_id=license_id,
    )
    assert MetaProvenance.model_validate_json(record.model_dump_json()) == record
    for portal in (
        "https://www.dgca.gov.in.example.com/statistics",
        "https://www.dgca.gov.in@unrelated.example/statistics",
    ):
        with pytest.raises(ValueError, match="requires a reviewed DGCA portal"):
            make_meta(
                provenance_id=record.provenance_id,
                source_portal=portal,
                license_spdx_or_id=license_id,
            )
    make_meta(
        provenance_id=record.provenance_id,
        source_portal="https://public-prd-dgca.s3.ap-south-1.amazonaws.com/InventoryList/report.pdf",
        license_spdx_or_id=license_id,
    )
