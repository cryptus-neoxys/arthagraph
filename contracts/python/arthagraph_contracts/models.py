"""Frozen domain models, validation helpers, and DuckDB table specifications.

This module is the Python side of the ArthaGraph contract freeze. Models are strict,
immutable, and forbid unknown fields. All timestamps are timezone-aware and
normalised to UTC; month fields must fall on the first day of their month.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, ClassVar, Literal, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    StringConstraints,
    model_validator,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SCHEMA_VERSION: Literal["1.0.0"] = "1.0.0"
API_BASE_PATH = "/api/v1"
HS_2026_EFFECTIVE_FROM = date(2026, 4, 1)
TOTAL_MARKET_EQUITY_SECTOR_ID = "sec:total-market-equity"


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class Cadence(StrEnum):
    """Publication cadence of an upstream dataset."""

    DAILY = "daily"
    WEEKLY = "weekly"
    FORTNIGHTLY = "fortnightly"
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    ANNUAL = "annual"


class InstrumentClass(StrEnum):
    """FPI instrument classification used by NSDL."""

    EQUITY = "equity"
    DEBT = "debt"
    HYBRID = "hybrid"
    MONEY_MARKET = "money_market"


class DataStatus(StrEnum):
    """Revision status of a published data row."""

    FINAL = "final"
    PROVISIONAL = "provisional"
    REVISED = "revised"


class FlowDirection(StrEnum):
    """Direction of a trade flow."""

    EXPORT = "export"
    IMPORT = "import"


class HsTaxonomy(StrEnum):
    """Published ITC-HS classification edition."""

    ITC_HS_2017 = "itc_hs_2017"
    ITC_HS_2022 = "itc_hs_2022"
    ITC_HS_2026 = "itc_hs_2026"


class UnitCode(StrEnum):
    """TradeStat unit of quantity."""

    KGM = "KGM"
    NOS = "NOS"
    LTR = "LTR"
    MTR = "MTR"
    SQM = "SQM"
    GRM = "GRM"
    TNE = "TNE"
    DOZ = "DOZ"
    SET = "SET"
    UNT = "UNT"
    MLT = "MLT"


class ConfidenceFlag(StrEnum):
    """Provenance confidence assigned by an adapter."""

    RECONCILED = "reconciled"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class ReviewStatus(StrEnum):
    """Human review state of a registry row."""

    HUMAN_VERIFIED = "human_verified"
    AI_DRAFT_NEEDS_HUMAN_REVIEW = "ai_draft_needs_human_review"


class ExposureRole(StrEnum):
    """Role an entity plays in an HS code's value chain."""

    MANUFACTURER = "manufacturer"
    EXPORTER = "exporter"
    IMPORTER = "importer"
    IMPORT_COMPETING = "import_competing"
    USER_INDUSTRY = "user_industry"
    PROXY = "proxy"


class ConcordanceChange(StrEnum):
    """How an HS code changed between taxonomy editions."""

    UNCHANGED = "unchanged"
    SPLIT = "split"
    MERGED = "merged"
    RENUMBERED = "renumbered"
    UNIT_CHANGE = "unit_change"
    RETIRED = "retired"
    INTRODUCED = "introduced"


class ListingStatus(StrEnum):
    """Listing state of a registry entity."""

    LISTED = "listed"
    DELISTED = "delisted"
    UNLISTED = "unlisted"


class LicenseId(StrEnum):
    """License identifiers permitted by the ArthaGraph data policy."""

    DGCA_WEBSITE_ATTRIBUTED_REUSE = "DGCA-Website-Attributed-Reuse"
    GODL_INDIA = "GODL-India"
    UPSTREAM_ATTRIBUTED_NONCOMMERCIAL_RESEARCH = "Upstream-Attributed-NonCommercial-Research"


# ---------------------------------------------------------------------------
# Patterns and reusable annotated types
# ---------------------------------------------------------------------------

CANONICAL_SECTOR_ID_PATTERN = r"^sec:[a-z0-9]+(?:-[a-z0-9]+)*$"
ENTITY_ID_PATTERN = r"^ent:[a-z0-9]+(?:-[a-z0-9]+)*$"
PROVENANCE_ID_PATTERN = r"^prov:[A-Za-z0-9][A-Za-z0-9._:-]*$"
SOURCE_ID_PATTERN = r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$"
SLUG_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
HSN_CODE_PATTERN = r"^\d{8}$"
PARTNER_ISO2_PATTERN = r"^[A-Z]{2}$"
ISIN_PATTERN = r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$"
LEI_PATTERN = r"^[A-Z0-9]{20}$"
WIKIDATA_QID_PATTERN = r"^Q\d+$"
SHA256_PATTERN = r"^[a-f0-9]{64}$"
GIT_SHA_PATTERN = r"^[a-f0-9]{40}$"
SEMVER_PATTERN = r"^\d+\.\d+\.\d+$"
HTTPS_URL_PATTERN = r"^https://"
TAXONOMY_VERSION_PATTERN = r"^\d{4}\.\d+$"
CHAPTER_PATTERN = r"^\d{2}$"
NSE_SYMBOL_PATTERN = r"^[A-Z0-9&-]{1,20}$"
BSE_SCRIP_CODE_PATTERN = r"^\d{6}$"
RELEASE_ID_PATTERN = r"^rel-\d{4}-\d{2}-\d{2}-[a-f0-9]{8}$"
GRAND_TOTAL_KEY_PATTERN = r"^(export|import):[a-z0-9_]+:(value_usd_mn|value_inr_cr|quantity)$"

SectorId = Annotated[str, StringConstraints(pattern=CANONICAL_SECTOR_ID_PATTERN)]
EntityId = Annotated[str, StringConstraints(pattern=ENTITY_ID_PATTERN)]
ProvenanceId = Annotated[str, StringConstraints(pattern=PROVENANCE_ID_PATTERN)]
SourceId = Annotated[
    str,
    StringConstraints(pattern=SOURCE_ID_PATTERN, min_length=3, max_length=64),
]
Slug = Annotated[str, StringConstraints(pattern=SLUG_PATTERN)]
HsnCode = Annotated[str, StringConstraints(pattern=HSN_CODE_PATTERN)]
PartnerIso2 = Annotated[str, StringConstraints(pattern=PARTNER_ISO2_PATTERN)]
Lei = Annotated[str, StringConstraints(pattern=LEI_PATTERN)]
WikidataQid = Annotated[str, StringConstraints(pattern=WIKIDATA_QID_PATTERN)]
Sha256Hex = Annotated[str, StringConstraints(pattern=SHA256_PATTERN)]
GitSha = Annotated[str, StringConstraints(pattern=GIT_SHA_PATTERN)]
Semver = Annotated[str, StringConstraints(pattern=SEMVER_PATTERN)]
HttpsUrl = Annotated[str, StringConstraints(pattern=HTTPS_URL_PATTERN)]
TaxonomyVersion = Annotated[str, StringConstraints(pattern=TAXONOMY_VERSION_PATTERN)]
NseSymbol = Annotated[str, StringConstraints(pattern=NSE_SYMBOL_PATTERN)]
BseScripCode = Annotated[str, StringConstraints(pattern=BSE_SCRIP_CODE_PATTERN)]
ReleaseId = Annotated[str, StringConstraints(pattern=RELEASE_ID_PATTERN)]
Chapter = Annotated[str, StringConstraints(pattern=CHAPTER_PATTERN)]

NonNegativeFiniteFloat = Annotated[FiniteFloat, Field(ge=0)]
UnitInterval = Annotated[FiniteFloat, Field(ge=0, le=1)]


# ---------------------------------------------------------------------------
# Scalar helpers
# ---------------------------------------------------------------------------

_HSN_INPUT_RE = re.compile(r"^[0-9]{4,8}$")
_ISIN_BODY_RE = re.compile(r"^[A-Z0-9]{11}$")
_ISIN_RE = re.compile(ISIN_PATTERN)
_ISIN_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_PROVENANCE_ID_RE = re.compile(PROVENANCE_ID_PATTERN)
_GRAND_TOTAL_KEY_RE = re.compile(GRAND_TOTAL_KEY_PATTERN)


def normalize_hsn_code(value: str) -> str:
    """Return the canonical eight-character HSN code.

    Spaces and dots are stripped first. Codes of four to seven digits are
    zero-padded to eight; eight-digit codes are returned unchanged. Any other
    shape raises :class:`ValueError`.
    """
    if not isinstance(value, str):
        raise ValueError("hsn code must be a string")
    compact = value.replace(" ", "").replace(".", "")
    if _HSN_INPUT_RE.fullmatch(compact) is None:
        raise ValueError(f"invalid HSN code: {value!r}; expected 4 to 8 digits")
    return compact.zfill(8)


def compute_isin_check_digit(body: str) -> str:
    """Compute the ISO 6166 check digit for an eleven-character ISIN body."""
    if _ISIN_BODY_RE.fullmatch(body) is None:
        raise ValueError("ISIN body must be exactly 11 uppercase alphanumeric characters")
    expanded = "".join(str(_ISIN_ALPHABET.index(char)) for char in body)
    total = 0
    for index, char in enumerate(reversed(expanded)):
        digit = int(char)
        if index % 2 == 0:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return str((10 - total % 10) % 10)


def validate_isin(value: str) -> str:
    """Validate an uppercase ISO 6166 ISIN including its Luhn check digit."""
    if not isinstance(value, str):
        raise ValueError("ISIN must be a string")
    if value != value.upper():
        raise ValueError("ISIN must be uppercase")
    if _ISIN_RE.fullmatch(value) is None:
        raise ValueError(f"invalid ISIN format: {value!r}")
    if compute_isin_check_digit(value[:11]) != value[11]:
        raise ValueError(f"invalid ISIN check digit: {value!r}")
    return value


Isin = Annotated[str, StringConstraints(pattern=ISIN_PATTERN), AfterValidator(validate_isin)]


def ensure_first_of_month(value: date) -> date:
    """Reject dates that are not the first day of their month."""
    if value.day != 1:
        raise ValueError(f"month date must be the first day of the month, got {value.isoformat()}")
    return value


def normalize_utc_datetime(value: datetime) -> datetime:
    """Reject naive datetimes and normalise aware values to UTC."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("datetime must be timezone-aware")
    return value.astimezone(UTC)


MonthDate = Annotated[date, AfterValidator(ensure_first_of_month)]
AwareDatetimeUTC = Annotated[AwareDatetime, AfterValidator(normalize_utc_datetime)]


# ---------------------------------------------------------------------------
# Base model
# ---------------------------------------------------------------------------


class StrictFrozenModel(BaseModel):
    """Base model enforcing strict types, frozen instances, and no extra fields."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


# ---------------------------------------------------------------------------
# Fact models
# ---------------------------------------------------------------------------


class FactInstitutionalFlow(StrictFrozenModel):
    """Monthly/periodic institutional flow observation for one sector."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        frozen=True,
        populate_by_name=True,
    )

    period_end_date: date
    cadence: Cadence
    source_id: SourceId
    canonical_sector_id: SectorId
    instrument_class: InstrumentClass
    net_flow_inr_cr: FiniteFloat
    auc_or_aum_inr_cr: NonNegativeFiniteFloat | None
    data_status: DataStatus
    provenance_id: ProvenanceId = Field(alias="_provenance_id")


class FactTradeHsn(StrictFrozenModel):
    """Partner-level monthly HS trade fact from MoCI TradeStat."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        frozen=True,
        populate_by_name=True,
    )

    period_month: MonthDate
    flow_direction: FlowDirection
    hs_taxonomy: HsTaxonomy
    hsn_code: HsnCode
    partner_iso2: PartnerIso2
    value_usd_mn: NonNegativeFiniteFloat
    value_inr_cr: NonNegativeFiniteFloat
    quantity: NonNegativeFiniteFloat | None
    unit_code: UnitCode
    implied_unit_price_usd: NonNegativeFiniteFloat | None
    data_status: DataStatus
    provenance_id: ProvenanceId = Field(alias="_provenance_id")

    @model_validator(mode="after")
    def _validate_trade_fact(self) -> Self:
        if self.partner_iso2 == "IN":
            raise ValueError("India total rows belong in published_grand_totals, not facts")

        if self.period_month >= HS_2026_EFFECTIVE_FROM:
            if self.hs_taxonomy is not HsTaxonomy.ITC_HS_2026:
                raise ValueError("periods on or after 2026-04-01 require itc_hs_2026")
        elif self.hs_taxonomy is HsTaxonomy.ITC_HS_2026:
            raise ValueError("itc_hs_2026 cannot be used before 2026-04-01")

        if self.quantity is None or self.quantity <= 0:
            if self.implied_unit_price_usd is not None:
                raise ValueError("implied_unit_price_usd requires a positive quantity")
            return self

        if self.value_usd_mn > 0 and self.implied_unit_price_usd is not None:
            calculated = self.value_usd_mn * 1_000_000 / self.quantity
            tolerance = max(0.01, calculated * 0.001)
            if abs(self.implied_unit_price_usd - calculated) > tolerance:
                raise ValueError(
                    "implied_unit_price_usd is inconsistent with value_usd_mn and quantity"
                )
        return self


# Exact reviewed portal origins; shared with the SQL provenance gate.
DGCA_PROVENANCE_PATTERN = r"^prov:dgca($|[._:-])"
DGCA_PORTAL_PATTERN = (
    r"^https://((www[.])?dgca[.]gov[.]in|"
    r"public-prd-dgca[.]s3[.]ap-south-1[.]amazonaws[.]com)(/|$)"
)


class MetaProvenance(StrictFrozenModel):
    """Audit metadata for one raw upstream artifact."""

    provenance_id: ProvenanceId
    source_authority: Annotated[str, StringConstraints(min_length=2, max_length=200)]
    source_portal: HttpsUrl
    license_spdx_or_id: LicenseId
    retrieved_at_utc: AwareDatetimeUTC
    upstream_updated_date: date
    raw_payload_sha256: Sha256Hex
    parser_git_sha: GitSha
    parser_version: Semver
    confidence_flag: ConfidenceFlag

    @model_validator(mode="after")
    def validate_dgca_terms(self) -> Self:
        if self.license_spdx_or_id == LicenseId.DGCA_WEBSITE_ATTRIBUTED_REUSE:
            if not re.match(DGCA_PROVENANCE_PATTERN, self.provenance_id):
                raise ValueError("DGCA website policy requires DGCA provenance")
            if not re.match(DGCA_PORTAL_PATTERN, self.source_portal):
                raise ValueError("DGCA website policy requires a reviewed DGCA portal")
        return self


# ---------------------------------------------------------------------------
# Registry models
# ---------------------------------------------------------------------------


class RegistrySector(StrictFrozenModel):
    """Canonical sector node in the human-reviewed registry."""

    sector_id: SectorId
    canonical_name: Annotated[str, StringConstraints(min_length=1)]
    slug: Slug
    description: str
    parent_sector_id: SectorId | None
    aliases: tuple[str, ...]
    nsdl_labels: tuple[str, ...]
    amfi_labels: tuple[str, ...]
    taxonomy_version: TaxonomyVersion
    review_status: ReviewStatus
    evidence_urls: tuple[HttpsUrl, ...]


class RegistryEntity(StrictFrozenModel):
    """Listed or unlisted company with sector and HS-code affiliations."""

    entity_id: EntityId
    isin: Isin
    legal_name: Annotated[str, StringConstraints(min_length=1)]
    display_name: Annotated[str, StringConstraints(min_length=1)]
    slug: Slug
    nse_symbol: NseSymbol | None
    bse_scrip_code: BseScripCode | None
    sector_ids: Annotated[tuple[SectorId, ...], Field(min_length=1)]
    hsn_codes: tuple[HsnCode, ...]
    listing_status: ListingStatus
    lei: Lei | None
    wikidata_qid: WikidataQid | None
    website_url: HttpsUrl | None
    aliases: tuple[str, ...]
    review_status: ReviewStatus
    evidence_urls: Annotated[tuple[HttpsUrl, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def _validate_unique_hsn_codes(self) -> Self:
        if len(set(self.hsn_codes)) != len(self.hsn_codes):
            raise ValueError("hsn_codes must be unique")
        return self


class RegistryHsnMapping(StrictFrozenModel):
    """Evidence-backed link between an entity and an HS code."""

    entity_id: EntityId
    hs_taxonomy: HsTaxonomy
    hsn_code: HsnCode
    exposure_role: ExposureRole
    is_primary: bool
    evidence_url: HttpsUrl
    evidence_note: Annotated[str, StringConstraints(min_length=10)]
    confidence: UnitInterval
    review_status: ReviewStatus


class RegistryHsnConcordance(StrictFrozenModel):
    """Mapping of an HS code across two taxonomy editions."""

    from_taxonomy: HsTaxonomy
    from_hsn_code: HsnCode
    to_taxonomy: HsTaxonomy
    to_hsn_code: HsnCode | None
    change_type: ConcordanceChange
    effective_from: date
    unit_code_changed: bool
    notes: str
    source_url: HttpsUrl
    review_status: ReviewStatus

    @model_validator(mode="after")
    def _validate_successor(self) -> Self:
        if self.change_type is ConcordanceChange.RETIRED:
            if self.to_hsn_code is not None:
                raise ValueError("retired concordances must not have a successor code")
        elif self.to_hsn_code is None:
            raise ValueError("non-retired concordances require a successor code")
        return self


# ---------------------------------------------------------------------------
# DuckDB column specifications
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ColumnSpec:
    """One column in a canonical DuckDB table."""

    name: str
    duckdb_type: str
    nullable: bool
    description: str


@dataclass(frozen=True, slots=True)
class TableSpec:
    """Canonical table shape shared by adapters, the pipeline, and tests."""

    name: str
    columns: tuple[ColumnSpec, ...]
    primary_key: tuple[str, ...]
    sort_keys: tuple[str, ...]
    compression: str = "zstd"

    def __post_init__(self) -> None:
        column_names = [column.name for column in self.columns]
        if len(column_names) != len(set(column_names)):
            raise ValueError(f"duplicate column names in table {self.name!r}")
        known = set(column_names)
        missing = (set(self.primary_key) | set(self.sort_keys)) - known
        if missing:
            raise ValueError(f"table {self.name!r} references unknown columns: {sorted(missing)}")
        if not self.primary_key:
            raise ValueError(f"table {self.name!r} must declare a primary key")
        if not self.sort_keys:
            raise ValueError(f"table {self.name!r} must declare sort keys")


def _column(
    name: str,
    duckdb_type: str,
    *,
    nullable: bool = False,
    description: str = "",
) -> ColumnSpec:
    return ColumnSpec(
        name=name,
        duckdb_type=duckdb_type,
        nullable=nullable,
        description=description,
    )


FACT_INSTITUTIONAL_FLOWS_TABLE = TableSpec(
    name="fact_institutional_flows",
    columns=(
        _column("period_end_date", "DATE", description="End date of the observation period"),
        _column("cadence", "VARCHAR", description="Publication cadence"),
        _column("source_id", "VARCHAR", description="Upstream source identifier"),
        _column("canonical_sector_id", "VARCHAR", description="Registry sector identifier"),
        _column("instrument_class", "VARCHAR", description="FPI instrument class"),
        _column("net_flow_inr_cr", "DOUBLE", description="Net flow in INR crore"),
        _column(
            "auc_or_aum_inr_cr",
            "DOUBLE",
            nullable=True,
            description="Assets under custody or management in INR crore",
        ),
        _column("data_status", "VARCHAR", description="Revision status"),
        _column("_provenance_id", "VARCHAR", description="Provenance audit identifier"),
    ),
    primary_key=(
        "period_end_date",
        "source_id",
        "canonical_sector_id",
        "instrument_class",
    ),
    sort_keys=(
        "period_end_date",
        "source_id",
        "canonical_sector_id",
        "instrument_class",
    ),
)

FACT_TRADE_HSN_TABLE = TableSpec(
    name="fact_trade_hsn",
    columns=(
        _column("period_month", "DATE", description="First day of the trade month"),
        _column("flow_direction", "VARCHAR", description="Export or import"),
        _column("hs_taxonomy", "VARCHAR", description="ITC-HS taxonomy edition"),
        _column("hsn_code", "VARCHAR", description="Zero-padded eight-digit HS code"),
        _column("partner_iso2", "VARCHAR", description="Partner country ISO 3166-1 alpha-2"),
        _column("value_usd_mn", "DOUBLE", description="Trade value in USD million"),
        _column("value_inr_cr", "DOUBLE", description="Trade value in INR crore"),
        _column(
            "quantity",
            "DOUBLE",
            nullable=True,
            description="Reported quantity in unit_code",
        ),
        _column("unit_code", "VARCHAR", description="TradeStat quantity unit"),
        _column(
            "implied_unit_price_usd",
            "DOUBLE",
            nullable=True,
            description="Implied USD unit price",
        ),
        _column("data_status", "VARCHAR", description="Revision status"),
        _column("_provenance_id", "VARCHAR", description="Provenance audit identifier"),
    ),
    primary_key=(
        "hs_taxonomy",
        "hsn_code",
        "partner_iso2",
        "period_month",
        "flow_direction",
    ),
    sort_keys=(
        "period_month",
        "hs_taxonomy",
        "hsn_code",
        "flow_direction",
        "partner_iso2",
    ),
)

META_PROVENANCE_TABLE = TableSpec(
    name="meta_provenance",
    columns=(
        _column("provenance_id", "VARCHAR", description="Provenance audit identifier"),
        _column("source_authority", "VARCHAR", description="Publishing authority"),
        _column("source_portal", "VARCHAR", description="HTTPS source portal URL"),
        _column("license_spdx_or_id", "VARCHAR", description="License identifier"),
        _column("retrieved_at_utc", "TIMESTAMPTZ", description="UTC retrieval timestamp"),
        _column("upstream_updated_date", "DATE", description="Upstream publication date"),
        _column("raw_payload_sha256", "VARCHAR", description="SHA-256 of the raw payload"),
        _column("parser_git_sha", "VARCHAR", description="Git SHA of the parser"),
        _column("parser_version", "VARCHAR", description="Parser semantic version"),
        _column("confidence_flag", "VARCHAR", description="Provenance confidence"),
    ),
    primary_key=("provenance_id",),
    sort_keys=("provenance_id",),
)

REGISTRY_SECTORS_TABLE = TableSpec(
    name="registry_sectors",
    columns=(
        _column("sector_id", "VARCHAR", description="Registry sector identifier"),
        _column("canonical_name", "VARCHAR", description="Canonical sector name"),
        _column("slug", "VARCHAR", description="URL slug"),
        _column("description", "VARCHAR", description="Sector description"),
        _column(
            "parent_sector_id",
            "VARCHAR",
            nullable=True,
            description="Parent registry sector identifier",
        ),
        _column("aliases", "VARCHAR", description="Alternate sector names"),
        _column("nsdl_labels", "VARCHAR", description="NSDL sector labels"),
        _column("amfi_labels", "VARCHAR", description="AMFI sector labels"),
        _column("taxonomy_version", "VARCHAR", description="Sector taxonomy version"),
        _column("review_status", "VARCHAR", description="Human review status"),
        _column("evidence_urls", "VARCHAR", description="Evidence URLs"),
    ),
    primary_key=("sector_id",),
    sort_keys=("sector_id",),
)

REGISTRY_ENTITIES_TABLE = TableSpec(
    name="registry_entities",
    columns=(
        _column("entity_id", "VARCHAR", description="Registry entity identifier"),
        _column("isin", "VARCHAR", description="ISO 6166 ISIN"),
        _column("legal_name", "VARCHAR", description="Registered legal name"),
        _column("display_name", "VARCHAR", description="Display name"),
        _column("slug", "VARCHAR", description="URL slug"),
        _column("nse_symbol", "VARCHAR", nullable=True, description="NSE trading symbol"),
        _column("bse_scrip_code", "VARCHAR", nullable=True, description="BSE scrip code"),
        _column("sector_ids", "VARCHAR", description="Registry sector identifiers"),
        _column("hsn_codes", "VARCHAR", description="Canonical HS codes"),
        _column("listing_status", "VARCHAR", description="Listing status"),
        _column("lei", "VARCHAR", nullable=True, description="Legal Entity Identifier"),
        _column("wikidata_qid", "VARCHAR", nullable=True, description="Wikidata item ID"),
        _column("website_url", "VARCHAR", nullable=True, description="Official website"),
        _column("aliases", "VARCHAR", description="Alternate entity names"),
        _column("review_status", "VARCHAR", description="Human review status"),
        _column("evidence_urls", "VARCHAR", description="Evidence URLs"),
    ),
    primary_key=("entity_id",),
    sort_keys=("entity_id",),
)

REGISTRY_HSN_MAPPING_TABLE = TableSpec(
    name="registry_hsn_mapping",
    columns=(
        _column("entity_id", "VARCHAR", description="Registry entity identifier"),
        _column("hs_taxonomy", "VARCHAR", description="ITC-HS taxonomy edition"),
        _column("hsn_code", "VARCHAR", description="Canonical HS code"),
        _column("exposure_role", "VARCHAR", description="Value-chain exposure role"),
        _column("is_primary", "BOOLEAN", description="Primary exposure flag"),
        _column("evidence_url", "VARCHAR", description="Evidence URL"),
        _column("evidence_note", "VARCHAR", description="Evidence note"),
        _column("confidence", "DOUBLE", description="Confidence between zero and one"),
        _column("review_status", "VARCHAR", description="Human review status"),
    ),
    primary_key=("entity_id", "hs_taxonomy", "hsn_code", "exposure_role"),
    sort_keys=("entity_id", "hs_taxonomy", "hsn_code", "exposure_role"),
)

REGISTRY_HSN_CONCORDANCE_TABLE = TableSpec(
    name="registry_hsn_concordance",
    columns=(
        _column("from_taxonomy", "VARCHAR", description="Source taxonomy edition"),
        _column("from_hsn_code", "VARCHAR", description="Source HS code"),
        _column("to_taxonomy", "VARCHAR", description="Target taxonomy edition"),
        _column(
            "to_hsn_code",
            "VARCHAR",
            nullable=True,
            description="Target HS code, absent for retired codes",
        ),
        _column("change_type", "VARCHAR", description="Concordance change type"),
        _column("effective_from", "DATE", description="Effective date"),
        _column("unit_code_changed", "BOOLEAN", description="Unit-code change flag"),
        _column("notes", "VARCHAR", description="Concordance notes"),
        _column("source_url", "VARCHAR", description="Source URL"),
        _column("review_status", "VARCHAR", description="Human review status"),
    ),
    primary_key=("from_taxonomy", "from_hsn_code", "to_taxonomy", "to_hsn_code"),
    sort_keys=("from_taxonomy", "from_hsn_code", "to_taxonomy", "to_hsn_code"),
)


# ---------------------------------------------------------------------------
# Adapter data types and protocol
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FetchPeriod:
    """Inclusive period requested from an upstream portal."""

    start: date
    end: date
    cadence: Cadence

    def __post_init__(self) -> None:
        if self.end < self.start:
            raise ValueError("FetchPeriod end must be on or after start")


@dataclass(frozen=True, slots=True)
class RawArtifact:
    """Immutable description of one downloaded raw artifact."""

    path: Path
    sha256: str
    source_url: str
    retrieved_at_utc: datetime
    content_type: str
    size_bytes: int
    upstream_updated_date: date | None = None

    def __post_init__(self) -> None:
        if re.fullmatch(SHA256_PATTERN, self.sha256) is None:
            raise ValueError("sha256 must be 64 lowercase hexadecimal characters")
        if not self.source_url.startswith("https://"):
            raise ValueError("source_url must use https://")
        if self.retrieved_at_utc.tzinfo is None or self.retrieved_at_utc.utcoffset() is None:
            raise ValueError("retrieved_at_utc must be timezone-aware")
        if self.size_bytes < 0:
            raise ValueError("size_bytes must be non-negative")
        object.__setattr__(
            self,
            "retrieved_at_utc",
            self.retrieved_at_utc.astimezone(UTC),
        )


type BaseFact = FactInstitutionalFlow | FactTradeHsn


@dataclass(frozen=True, slots=True)
class ParseResult:
    """Rows and published totals produced by an adapter parser."""

    provenance_id: str
    rows: tuple[BaseFact, ...]
    published_grand_totals: Mapping[str, float]
    warnings: tuple[str, ...] = ()
    skipped_row_count: int = 0

    def __post_init__(self) -> None:
        if _PROVENANCE_ID_RE.fullmatch(self.provenance_id) is None:
            raise ValueError(f"invalid provenance_id: {self.provenance_id!r}")
        if self.skipped_row_count < 0:
            raise ValueError("skipped_row_count must be non-negative")
        for key in self.published_grand_totals:
            if not isinstance(key, str) or _GRAND_TOTAL_KEY_RE.fullmatch(key) is None:
                raise ValueError(f"invalid published grand total key: {key!r}")


class AdapterProtocol(ABC):
    """Contract implemented by every upstream ingestion adapter."""

    source_id: ClassVar[str]
    cadence: ClassVar[Cadence]
    license_id: ClassVar[LicenseId]

    @abstractmethod
    def fetch(self, period: FetchPeriod, out_dir: Path) -> RawArtifact:
        """Download the requested period and return a raw artifact descriptor."""

    @abstractmethod
    def parse(self, raw_path: Path, provenance_id: str) -> ParseResult:
        """Parse a raw artifact into typed fact rows and reconciliation totals."""


__all__ = [
    "API_BASE_PATH",
    "CANONICAL_SECTOR_ID_PATTERN",
    "CHAPTER_PATTERN",
    "ENTITY_ID_PATTERN",
    "FACT_INSTITUTIONAL_FLOWS_TABLE",
    "FACT_TRADE_HSN_TABLE",
    "GIT_SHA_PATTERN",
    "GRAND_TOTAL_KEY_PATTERN",
    "HSN_CODE_PATTERN",
    "HS_2026_EFFECTIVE_FROM",
    "HTTPS_URL_PATTERN",
    "ISIN_PATTERN",
    "LEI_PATTERN",
    "META_PROVENANCE_TABLE",
    "NSE_SYMBOL_PATTERN",
    "PARTNER_ISO2_PATTERN",
    "PROVENANCE_ID_PATTERN",
    "REGISTRY_ENTITIES_TABLE",
    "REGISTRY_HSN_CONCORDANCE_TABLE",
    "REGISTRY_HSN_MAPPING_TABLE",
    "REGISTRY_SECTORS_TABLE",
    "RELEASE_ID_PATTERN",
    "SCHEMA_VERSION",
    "SEMVER_PATTERN",
    "SHA256_PATTERN",
    "SLUG_PATTERN",
    "SOURCE_ID_PATTERN",
    "TAXONOMY_VERSION_PATTERN",
    "WIKIDATA_QID_PATTERN",
    "AdapterProtocol",
    "AwareDatetimeUTC",
    "BaseFact",
    "BseScripCode",
    "Cadence",
    "Chapter",
    "ColumnSpec",
    "ConcordanceChange",
    "ConfidenceFlag",
    "DataStatus",
    "EntityId",
    "ExposureRole",
    "FetchPeriod",
    "FiniteFloat",
    "FlowDirection",
    "GitSha",
    "HsTaxonomy",
    "HsnCode",
    "HttpsUrl",
    "InstrumentClass",
    "Isin",
    "Lei",
    "LicenseId",
    "ListingStatus",
    "MetaProvenance",
    "MonthDate",
    "NseSymbol",
    "ParseResult",
    "PartnerIso2",
    "ProvenanceId",
    "RawArtifact",
    "RegistryEntity",
    "RegistryHsnConcordance",
    "RegistryHsnMapping",
    "RegistrySector",
    "ReleaseId",
    "ReviewStatus",
    "SectorId",
    "Semver",
    "Sha256Hex",
    "Slug",
    "SourceId",
    "StrictFrozenModel",
    "TableSpec",
    "TaxonomyVersion",
    "UnitCode",
    "UnitInterval",
    "WikidataQid",
    "compute_isin_check_digit",
    "ensure_first_of_month",
    "normalize_hsn_code",
    "normalize_utc_datetime",
    "validate_isin",
]
