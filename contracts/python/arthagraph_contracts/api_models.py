"""Strict, frozen models for the precompiled JSON API payloads."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, model_validator

from .models import (
    API_BASE_PATH,
    SCHEMA_VERSION,
    TOTAL_MARKET_EQUITY_SECTOR_ID,
    AwareDatetimeUTC,
    Chapter,
    ConcordanceChange,
    DataStatus,
    EntityId,
    ExposureRole,
    FlowDirection,
    GitSha,
    HsnCode,
    HsTaxonomy,
    HttpsUrl,
    Isin,
    LicenseId,
    ListingStatus,
    MonthDate,
    PartnerIso2,
    ProvenanceId,
    ReleaseId,
    SectorId,
    Sha256Hex,
    Slug,
    SourceId,
    StrictFrozenModel,
    UnitCode,
    UnitInterval,
)

SchemaVersion = Literal["1.0.0"]


class SectorFlowPoint(StrictFrozenModel):
    """One month of sector-level capital-flow telemetry."""

    month: MonthDate
    fpi_net_inr_cr: float | None
    amfi_net_inr_cr: float | None
    fpi_auc_inr_cr: float | None
    amfi_aum_inr_cr: float | None
    data_status: DataStatus


class SectorMetrics(StrictFrozenModel):
    """Aggregate metrics shown on a sector page."""

    fpi_net_12m_inr_cr: float
    amfi_net_12m_inr_cr: float
    fpi_auc_latest_inr_cr: float | None
    amfi_aum_latest_inr_cr: float | None
    trade_export_12m_usd_mn: float
    trade_import_12m_usd_mn: float
    yoy_export_pct: float | None
    yoy_import_pct: float | None
    china_import_share_pct: float | None
    entity_count: Annotated[int, Field(ge=0)]
    hsn_count: Annotated[int, Field(ge=0)]


class EntityRef(StrictFrozenModel):
    """Compact entity reference embedded in slices and search data."""

    entity_id: EntityId
    display_name: str
    isin: Isin
    slug: Slug
    primary_sector_id: SectorId


class DivergencePoint(StrictFrozenModel):
    """One month in an FPI-versus-domestic divergence series."""

    month: MonthDate
    fpi_net_inr_cr: float
    domestic_net_inr_cr: float


class DivergenceCardData(StrictFrozenModel):
    """Precomputed divergence card for one sector."""

    schema_version: SchemaVersion
    generated_at_utc: AwareDatetimeUTC
    sector_id: SectorId
    sector_name: str
    slug: Slug
    as_of_month: MonthDate
    window_months: Annotated[int, Field(ge=1)]
    fpi_net_inr_cr: float
    domestic_net_inr_cr: float
    absorption_ratio: float | None
    fpi_direction: Literal["inflow", "outflow"]
    headline: Annotated[str, StringConstraints(max_length=120)]
    subhead: Annotated[str, StringConstraints(max_length=200)]
    monthly: tuple[DivergencePoint, ...]
    source_note: str
    license: LicenseId

    @model_validator(mode="after")
    def _absorption_requires_market_scope(self) -> Self:
        if self.sector_id != TOTAL_MARKET_EQUITY_SECTOR_ID and self.absorption_ratio is not None:
            raise ValueError(
                "absorption_ratio is only valid for sec:total-market-equity; "
                "AMFI domestic equity is market-wide, not sector-specific"
            )
        return self


class SectorSlice(StrictFrozenModel):
    """Static JSON payload for one sector page."""

    schema_version: SchemaVersion
    generated_at_utc: AwareDatetimeUTC
    sector_id: SectorId
    slug: Slug
    canonical_name: str
    description: str
    parent_sector_id: SectorId | None
    as_of_month: MonthDate
    coverage_months: Annotated[int, Field(ge=0)]
    metrics: SectorMetrics
    timeseries: tuple[SectorFlowPoint, ...]
    top_entities: tuple[EntityRef, ...]
    divergence: DivergenceCardData | None
    provenance_ids: tuple[ProvenanceId, ...]
    licenses: tuple[LicenseId, ...]
    notes: tuple[str, ...]


class EntityHsnExposure(StrictFrozenModel):
    """One evidence-backed HS exposure for an entity."""

    hsn_code: HsnCode
    hs_taxonomy: HsTaxonomy
    exposure_role: ExposureRole
    evidence_url: HttpsUrl
    confidence: UnitInterval


class EntityTradePoint(StrictFrozenModel):
    """Monthly entity-level trade value point."""

    month: MonthDate
    hsn_code: HsnCode
    export_value_usd_mn: float
    import_value_usd_mn: float
    net_balance_usd_mn: float


class EntitySlice(StrictFrozenModel):
    """Static JSON payload for one entity page."""

    schema_version: SchemaVersion
    generated_at_utc: AwareDatetimeUTC
    entity_id: EntityId
    isin: Isin
    legal_name: str
    display_name: str
    slug: Slug
    sector_ids: tuple[SectorId, ...]
    hsn_codes: tuple[HsnCode, ...]
    listing_status: ListingStatus
    aliases: tuple[str, ...]
    exposures: tuple[EntityHsnExposure, ...]
    trade_timeseries: tuple[EntityTradePoint, ...]
    provenance_ids: tuple[ProvenanceId, ...]
    licenses: tuple[LicenseId, ...]
    notes: tuple[str, ...]


class HsnTradePoint(StrictFrozenModel):
    """One month in an HS-code trade series."""

    month: MonthDate
    hs_taxonomy: HsTaxonomy
    export_value_usd_mn: float
    import_value_usd_mn: float
    export_quantity: float | None
    import_quantity: float | None
    unit_code: UnitCode
    export_unit_price_usd: float | None
    import_unit_price_usd: float | None
    yoy_export_pct: float | None
    yoy_import_pct: float | None
    comparable_yoy: bool


class HsnPartnerRow(StrictFrozenModel):
    """Partner-country breakdown for an HS code."""

    partner_iso2: PartnerIso2
    flow_direction: FlowDirection
    value_usd_mn: float
    share_pct: float
    quantity: float | None
    unit_code: UnitCode
    unit_price_usd: float | None


class HsnTaxonomyTransition(StrictFrozenModel):
    """Taxonomy transition shown on an HS-code page."""

    effective_from: date
    from_taxonomy: HsTaxonomy
    to_taxonomy: HsTaxonomy
    change_type: ConcordanceChange
    predecessor_codes: tuple[HsnCode, ...]
    successor_codes: tuple[HsnCode, ...]
    unit_code_changed: bool
    notes: str


class HsnSlice(StrictFrozenModel):
    """Static JSON payload for one HS-code page."""

    schema_version: SchemaVersion
    generated_at_utc: AwareDatetimeUTC
    hsn_code: HsnCode
    hs_taxonomy: HsTaxonomy
    description: str
    chapter: Chapter
    unit_code: UnitCode
    as_of_month: MonthDate
    coverage_months: Annotated[int, Field(ge=0)]
    timeseries: tuple[HsnTradePoint, ...]
    partners_12m: tuple[HsnPartnerRow, ...]
    top_entities: tuple[EntityRef, ...]
    taxonomy_transitions: tuple[HsnTaxonomyTransition, ...]
    provenance_ids: tuple[ProvenanceId, ...]
    licenses: tuple[LicenseId, ...]
    notes: tuple[str, ...]


class ReleaseFile(StrictFrozenModel):
    """One file listed in a release manifest."""

    path: str
    sha256: Sha256Hex
    bytes: Annotated[int, Field(ge=0)]
    gzip_bytes: Annotated[int, Field(ge=0)]
    schema_name: str
    records: Annotated[int, Field(ge=0)]


class ReleaseCoverage(StrictFrozenModel):
    """Month coverage declared by a release."""

    start_month: MonthDate
    end_month: MonthDate
    month_count: Annotated[int, Field(ge=0)]
    source_ids: tuple[SourceId, ...]


class ReconciliationCheck(StrictFrozenModel):
    """Published-versus-computed reconciliation outcome."""

    dataset: str
    published_total_usd_mn: float
    computed_total_usd_mn: float
    delta_pct: float
    status: Literal["pass", "warn", "fail"]


class ReleaseManifest(StrictFrozenModel):
    """Top-level manifest for one deterministic data release."""

    schema_version: SchemaVersion
    release_id: ReleaseId
    snapshot_date: date
    generated_at_utc: AwareDatetimeUTC
    pipeline_git_sha: GitSha
    api_base_path: Literal["/api/v1"]
    coverage: ReleaseCoverage
    files: tuple[ReleaseFile, ...]
    reconciliation: tuple[ReconciliationCheck, ...]
    licenses: tuple[LicenseId, ...]
    checksum_algorithm: Literal["sha256"]
    total_gzip_bytes: Annotated[int, Field(ge=0)]
    notes: tuple[str, ...]


class SearchIndexEntry(StrictFrozenModel):
    """One searchable sector, entity, or HS-code record."""

    id: str
    kind: Literal["sector", "entity", "hsn"]
    label: str
    subtitle: str
    href: Annotated[str, StringConstraints(pattern=r"^/")]
    keywords: tuple[str, ...]
    sector_ids: tuple[SectorId, ...]
    hsn_code: HsnCode | None
    isin: Isin | None


class SearchIndexFile(StrictFrozenModel):
    """Static search index consumed by the browser."""

    schema_version: SchemaVersion
    generated_at_utc: AwareDatetimeUTC
    entries: tuple[SearchIndexEntry, ...]


__all__ = [
    "API_BASE_PATH",
    "SCHEMA_VERSION",
    "DivergenceCardData",
    "DivergencePoint",
    "EntityHsnExposure",
    "EntityRef",
    "EntitySlice",
    "EntityTradePoint",
    "HsnPartnerRow",
    "HsnSlice",
    "HsnTaxonomyTransition",
    "HsnTradePoint",
    "ReconciliationCheck",
    "ReleaseCoverage",
    "ReleaseFile",
    "ReleaseManifest",
    "SchemaVersion",
    "SearchIndexEntry",
    "SearchIndexFile",
    "SectorFlowPoint",
    "SectorMetrics",
    "SectorSlice",
]
