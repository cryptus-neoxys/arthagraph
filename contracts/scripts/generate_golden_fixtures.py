"""Generate deterministic golden fixtures for ArthaGraph Step 0.

The fixtures are intentionally small, realistic, and reproducible. They cover
chemicals and pharmaceutical API trade across 24 months, including the April 2026
ITC-HS taxonomy transition and a KGM -> NOS unit-code break.

Run from the repository root:

    uv run python contracts/scripts/generate_golden_fixtures.py

No wall-clock values, random UUIDs, or network access are used. Re-running the
script must produce byte-identical Parquet and JSON files.
"""

from __future__ import annotations

import calendar
import gzip
import hashlib
import json
import math
import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from random import Random

ROOT = Path(__file__).resolve().parents[2]
PYTHON_SRC = ROOT / "contracts" / "python"
if str(PYTHON_SRC) not in sys.path:
    sys.path.insert(0, str(PYTHON_SRC))

import duckdb  # noqa: E402
from arthagraph_contracts.api_models import (  # noqa: E402
    DivergenceCardData,
    DivergencePoint,
    EntityHsnExposure,
    EntityRef,
    EntitySlice,
    EntityTradePoint,
    HsnPartnerRow,
    HsnSlice,
    HsnTaxonomyTransition,
    HsnTradePoint,
    ReconciliationCheck,
    ReleaseCoverage,
    ReleaseFile,
    ReleaseManifest,
    SearchIndexEntry,
    SearchIndexFile,
    SectorFlowPoint,
    SectorMetrics,
    SectorSlice,
)
from arthagraph_contracts.models import (  # noqa: E402
    API_BASE_PATH,
    FACT_INSTITUTIONAL_FLOWS_TABLE,
    FACT_TRADE_HSN_TABLE,
    HS_2026_EFFECTIVE_FROM,
    META_PROVENANCE_TABLE,
    SCHEMA_VERSION,
    Cadence,
    ConcordanceChange,
    ConfidenceFlag,
    DataStatus,
    ExposureRole,
    FactInstitutionalFlow,
    FactTradeHsn,
    FlowDirection,
    HsTaxonomy,
    InstrumentClass,
    LicenseId,
    ListingStatus,
    MetaProvenance,
    TableSpec,
    UnitCode,
)
from pydantic import BaseModel  # noqa: E402

FIXTURES_DIR = ROOT / "contracts" / "fixtures"
API_DIR = FIXTURES_DIR / "api" / "v1"
SEED = 0xA27A2026
GENERATED_AT = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
SNAPSHOT_DATE = date(2026, 11, 30)
PARSER_GIT_SHA = hashlib.sha256(b"arthagraph-step0-parser-v1").hexdigest()[:40]
PIPELINE_GIT_SHA = hashlib.sha256(b"arthagraph-step0-pipeline-v1").hexdigest()[:40]
PARSER_VERSION = "0.1.0"

TRADE_SOURCE = "tradestat_meidb"
NSDL_SOURCE = "nsdl_fpi_sectoral"
AMFI_SOURCE = "amfi_monthly"


def month_range(start: date, months: int) -> tuple[date, ...]:
    """Return ``months`` first-of-month dates starting at ``start``."""
    values: list[date] = []
    year, month = start.year, start.month
    for _ in range(months):
        values.append(date(year, month, 1))
        month += 1
        if month == 13:
            year += 1
            month = 1
    return tuple(values)


MONTHS = month_range(date(2024, 12, 1), 24)
LAST_12 = MONTHS[-12:]
PREVIOUS_12 = MONTHS[-24:-12]
LAST_6 = MONTHS[-6:]
AS_OF_MONTH = MONTHS[-1]


def last_day(value: date) -> date:
    return date(value.year, value.month, calendar.monthrange(value.year, value.month)[1])


def month_key(value: date) -> str:
    return f"{value.year:04d}-{value.month:02d}"


def taxonomy_for(value: date) -> HsTaxonomy:
    return HsTaxonomy.ITC_HS_2026 if value >= HS_2026_EFFECTIVE_FROM else HsTaxonomy.ITC_HS_2022


def rounded(value: float, digits: int = 6) -> float:
    return round(value, digits)


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def provenance_id(source: str, period: date, taxonomy: HsTaxonomy | None = None) -> str:
    suffix = f":{taxonomy.value}" if taxonomy is not None else ""
    return f"prov:{source}:{period.isoformat()}{suffix}"


@dataclass(frozen=True, slots=True)
class SectorDef:
    sector_id: str
    slug: str
    name: str
    description: str
    hsn_codes: tuple[str, ...]


SECTORS: tuple[SectorDef, ...] = (
    SectorDef(
        sector_id="sec:chemicals",
        slug="chemicals",
        name="Chemicals",
        description=(
            "Specialty chemicals, agrochemicals, and API intermediates tracked through "
            "HSN chapters 29 and 38."
        ),
        hsn_codes=("29163990", "29339990", "29339999", "38089199"),
    ),
    SectorDef(
        sector_id="sec:pharmaceuticals",
        slug="pharmaceuticals",
        name="Pharmaceuticals",
        description=(
            "Bulk drugs, APIs, and formulations tracked through HSN chapters 29 and 30 "
            "where comparable series exist."
        ),
        hsn_codes=("29339990", "29339991", "29420090"),
    ),
)


@dataclass(frozen=True, slots=True)
class EntityDef:
    entity_id: str
    isin: str
    legal_name: str
    display_name: str
    slug: str
    sector_ids: tuple[str, ...]
    hsn_codes: tuple[str, ...]
    aliases: tuple[str, ...]
    website_url: str


ENTITIES: tuple[EntityDef, ...] = (
    EntityDef(
        entity_id="ent:deepak-nitrite",
        isin="INE463A01038",
        legal_name="Deepak Nitrite Limited",
        display_name="Deepak Nitrite",
        slug="deepak-nitrite",
        sector_ids=("sec:chemicals",),
        hsn_codes=("29163990", "29339990"),
        aliases=("Deepak Nitrite Ltd", "DNL"),
        website_url="https://www.deepaknitrite.com/investors",
    ),
    EntityDef(
        entity_id="ent:srf",
        isin="INE647A01010",
        legal_name="SRF Limited",
        display_name="SRF",
        slug="srf",
        sector_ids=("sec:chemicals",),
        hsn_codes=("29339990", "38089199"),
        aliases=("SRF Ltd",),
        website_url="https://www.srf.com/investors",
    ),
    EntityDef(
        entity_id="ent:aarti-industries",
        isin="INE769A01020",
        legal_name="Aarti Industries Limited",
        display_name="Aarti Industries",
        slug="aarti-industries",
        sector_ids=("sec:chemicals",),
        hsn_codes=("29163990", "29339990"),
        aliases=("Aarti Industries Ltd", "AIL"),
        website_url="https://www.aarti-industries.com/investors",
    ),
    EntityDef(
        entity_id="ent:sun-pharma",
        isin="INE044A01036",
        legal_name="Sun Pharmaceutical Industries Limited",
        display_name="Sun Pharma",
        slug="sun-pharma",
        sector_ids=("sec:pharmaceuticals",),
        hsn_codes=("29339990", "29420090"),
        aliases=("Sun Pharmaceutical Industries Ltd",),
        website_url="https://www.sunpharma.com/investors",
    ),
    EntityDef(
        entity_id="ent:divis-labs",
        isin="INE361B01024",
        legal_name="Divi's Laboratories Limited",
        display_name="Divi's Laboratories",
        slug="divis-labs",
        sector_ids=("sec:pharmaceuticals",),
        hsn_codes=("29339991", "29420090"),
        aliases=("Divi's Labs", "Divi Laboratories"),
        website_url="https://www.divislabs.com/investors",
    ),
)


@dataclass(frozen=True, slots=True)
class HsnDef:
    hsn_code: str
    description: str
    chapter: str
    unit_code: UnitCode
    sectors: tuple[str, ...]


HSN_DEFS: dict[str, HsnDef] = {
    "29163990": HsnDef(
        hsn_code="29163990",
        description="Aromatic monocarboxylic acids, their anhydrides and derivatives, nes",
        chapter="29",
        unit_code=UnitCode.KGM,
        sectors=("sec:chemicals",),
    ),
    "29339990": HsnDef(
        hsn_code="29339990",
        description="Heterocyclic compounds with nitrogen hetero-atom(s), nes; API intermediates",
        chapter="29",
        unit_code=UnitCode.KGM,
        sectors=("sec:chemicals", "sec:pharmaceuticals"),
    ),
    "29339991": HsnDef(
        hsn_code="29339991",
        description="Heterocyclic API intermediates, specified subheading introduced in 2026",
        chapter="29",
        unit_code=UnitCode.KGM,
        sectors=("sec:pharmaceuticals",),
    ),
    "29339999": HsnDef(
        hsn_code="29339999",
        description="Other heterocyclic compounds, nes; 2026 residual subheading",
        chapter="29",
        unit_code=UnitCode.NOS,
        sectors=("sec:chemicals",),
    ),
    "29420090": HsnDef(
        hsn_code="29420090",
        description="Other organic compounds, nes; bulk drug intermediates",
        chapter="29",
        unit_code=UnitCode.KGM,
        sectors=("sec:pharmaceuticals",),
    ),
    "38089199": HsnDef(
        hsn_code="38089199",
        description="Insecticides, fungicides, herbicides and similar agrochemicals, nes",
        chapter="38",
        unit_code=UnitCode.KGM,
        sectors=("sec:chemicals",),
    ),
}


TRANSITIONS: dict[str, tuple[HsnTaxonomyTransition, ...]] = {
    "29339990": (
        HsnTaxonomyTransition(
            effective_from=HS_2026_EFFECTIVE_FROM,
            from_taxonomy=HsTaxonomy.ITC_HS_2022,
            to_taxonomy=HsTaxonomy.ITC_HS_2026,
            change_type=ConcordanceChange.SPLIT,
            predecessor_codes=(),
            successor_codes=("29339991", "29339999"),
            unit_code_changed=True,
            notes=(
                "The 2026 schedule splits part of 29339990 into 29339991 and 29339999. "
                "Year-on-year unit-price comparisons are suppressed after the split."
            ),
        ),
    ),
    "29339991": (
        HsnTaxonomyTransition(
            effective_from=HS_2026_EFFECTIVE_FROM,
            from_taxonomy=HsTaxonomy.ITC_HS_2022,
            to_taxonomy=HsTaxonomy.ITC_HS_2026,
            change_type=ConcordanceChange.INTRODUCED,
            predecessor_codes=("29339990",),
            successor_codes=(),
            unit_code_changed=False,
            notes="New 2026 subheading carved out of 29339990; unit remains KGM.",
        ),
    ),
    "29339999": (
        HsnTaxonomyTransition(
            effective_from=HS_2026_EFFECTIVE_FROM,
            from_taxonomy=HsTaxonomy.ITC_HS_2022,
            to_taxonomy=HsTaxonomy.ITC_HS_2026,
            change_type=ConcordanceChange.INTRODUCED,
            predecessor_codes=("29339990",),
            successor_codes=(),
            unit_code_changed=True,
            notes=(
                "New residual 2026 subheading carved out of 29339990 and reported in NOS, "
                "so its unit price is not comparable with the parent KGM series."
            ),
        ),
    ),
    "29420090": (
        HsnTaxonomyTransition(
            effective_from=HS_2026_EFFECTIVE_FROM,
            from_taxonomy=HsTaxonomy.ITC_HS_2022,
            to_taxonomy=HsTaxonomy.ITC_HS_2026,
            change_type=ConcordanceChange.UNIT_CHANGE,
            predecessor_codes=("29420090",),
            successor_codes=("29420090",),
            unit_code_changed=True,
            notes=(
                "The code survives the 2026 schedule but moves from KGM to NOS. "
                "Never compute YoY unit price across this boundary."
            ),
        ),
    ),
}


PARTNER_SHARES_EXPORT: dict[str, float] = {
    "US": 0.26,
    "DE": 0.17,
    "JP": 0.13,
    "CN": 0.10,
    "KR": 0.09,
    "SG": 0.08,
    "AE": 0.07,
}
PARTNER_SHARES_IMPORT: dict[str, float] = {
    "CN": 0.44,
    "US": 0.12,
    "DE": 0.10,
    "JP": 0.08,
    "KR": 0.07,
    "SG": 0.05,
    "AE": 0.04,
}
PARTNERS = tuple(PARTNER_SHARES_EXPORT)


def normalize_shares(shares: dict[str, float]) -> dict[str, float]:
    total = sum(shares.values())
    return {key: value / total for key, value in shares.items()}


EXPORT_SHARES = normalize_shares(PARTNER_SHARES_EXPORT)
IMPORT_SHARES = normalize_shares(PARTNER_SHARES_IMPORT)


def base_trade_value(hsn_code: str, direction: FlowDirection) -> float:
    bases: dict[str, tuple[float, float]] = {
        "29163990": (18.0, 22.0),
        "29339990": (42.0, 88.0),
        "29339991": (12.0, 20.0),
        "29339999": (9.0, 16.0),
        "29420090": (28.0, 54.0),
        "38089199": (31.0, 19.0),
    }
    export_base, import_base = bases[hsn_code]
    return export_base if direction is FlowDirection.EXPORT else import_base


def unit_price(hsn_code: str, direction: FlowDirection, month: date) -> float:
    prices: dict[str, tuple[float, float]] = {
        "29163990": (3.2, 2.4),
        "29339990": (18.0, 9.0),
        "29339991": (22.0, 12.0),
        "29339999": (0.90, 0.55),
        "29420090": (24.0, 11.0),
        "38089199": (6.5, 4.8),
    }
    export_price, import_price = prices[hsn_code]
    price = export_price if direction is FlowDirection.EXPORT else import_price
    if hsn_code == "29420090" and month >= HS_2026_EFFECTIVE_FROM:
        price = 0.42 if direction is FlowDirection.EXPORT else 0.26
    return price


def active_hsn_codes(month: date) -> tuple[str, ...]:
    codes = ["29163990", "29339990", "29420090", "38089199"]
    if month >= HS_2026_EFFECTIVE_FROM:
        codes.extend(["29339991", "29339999"])
    return tuple(sorted(codes))


def data_status_for(month: date) -> DataStatus:
    if month == date(2026, 4, 1):
        return DataStatus.PROVISIONAL
    if month == date(2026, 5, 1):
        return DataStatus.REVISED
    return DataStatus.FINAL


def build_provenance() -> tuple[list[MetaProvenance], dict[str, str]]:
    rows: list[MetaProvenance] = []
    provenance_by_month: dict[str, str] = {}
    for index, month in enumerate(MONTHS):
        taxonomy = taxonomy_for(month)
        period_end = last_day(month)
        retrieved = datetime(2026, 12, 1, 4, 15, tzinfo=UTC) + timedelta(minutes=index)

        nsdl_id = provenance_id(NSDL_SOURCE, period_end)
        provenance_by_month[f"{month_key(month)}:nsdl"] = nsdl_id
        rows.append(
            MetaProvenance(
                provenance_id=nsdl_id,
                source_authority="National Securities Depository Limited",
                source_portal="https://www.fpi.nsdl.co.in/",
                license_spdx_or_id=LicenseId.UPSTREAM_ATTRIBUTED_NONCOMMERCIAL_RESEARCH,
                retrieved_at_utc=retrieved,
                upstream_updated_date=period_end,
                raw_payload_sha256=sha256_text(f"nsdl|{month_key(month)}"),
                parser_git_sha=PARSER_GIT_SHA,
                parser_version=PARSER_VERSION,
                confidence_flag=ConfidenceFlag.HIGH,
            )
        )

        amfi_id = provenance_id(AMFI_SOURCE, period_end)
        provenance_by_month[f"{month_key(month)}:amfi"] = amfi_id
        rows.append(
            MetaProvenance(
                provenance_id=amfi_id,
                source_authority="Association of Mutual Funds in India",
                source_portal="https://www.amfiindia.com/",
                license_spdx_or_id=LicenseId.UPSTREAM_ATTRIBUTED_NONCOMMERCIAL_RESEARCH,
                retrieved_at_utc=retrieved + timedelta(minutes=5),
                upstream_updated_date=period_end,
                raw_payload_sha256=sha256_text(f"amfi|{month_key(month)}"),
                parser_git_sha=PARSER_GIT_SHA,
                parser_version=PARSER_VERSION,
                confidence_flag=ConfidenceFlag.HIGH,
            )
        )

        trade_id = provenance_id(TRADE_SOURCE, month, taxonomy)
        provenance_by_month[f"{month_key(month)}:trade"] = trade_id
        rows.append(
            MetaProvenance(
                provenance_id=trade_id,
                source_authority="Directorate General of Commercial Intelligence and Statistics",
                source_portal="https://tradestat.commerce.gov.in/meidb",
                license_spdx_or_id=LicenseId.GODL_INDIA,
                retrieved_at_utc=datetime(2026, 12, 1, 5, 0, tzinfo=UTC) + timedelta(minutes=index),
                upstream_updated_date=period_end,
                raw_payload_sha256=sha256_text(f"tradestat|{month_key(month)}|{taxonomy.value}"),
                parser_git_sha=PARSER_GIT_SHA,
                parser_version=PARSER_VERSION,
                confidence_flag=ConfidenceFlag.RECONCILED,
            )
        )
    return rows, provenance_by_month


def build_institutional_flows(
    provenance_by_month: dict[str, str],
) -> list[FactInstitutionalFlow]:
    rng = Random(SEED)
    rows: list[FactInstitutionalFlow] = []
    for index, month in enumerate(MONTHS):
        period_end = last_day(month)
        status = data_status_for(month)
        nsdl_pid = provenance_by_month[f"{month_key(month)}:nsdl"]
        amfi_pid = provenance_by_month[f"{month_key(month)}:amfi"]

        for sector in SECTORS:
            for instrument, base in (
                (InstrumentClass.EQUITY, 340.0 if sector.slug == "chemicals" else 215.0),
                (InstrumentClass.DEBT, 88.0 if sector.slug == "chemicals" else 57.0),
            ):
                cycle = 1.0 + 0.16 * math.sin((index / 12.0) * 2.0 * math.pi)
                if (
                    sector.slug == "chemicals"
                    and instrument is InstrumentClass.EQUITY
                    and month >= date(2026, 6, 1)
                ):
                    cycle = -1.85 + 0.10 * math.sin(index)
                net_flow = rounded(base * cycle + rng.uniform(-base * 0.45, base * 0.45), 2)
                auc_base = 92_000.0 if sector.slug == "chemicals" else 68_000.0
                if instrument is InstrumentClass.DEBT:
                    auc_base *= 0.22
                auc = rounded(auc_base + index * 410.0 + rng.uniform(-900.0, 900.0), 2)
                rows.append(
                    FactInstitutionalFlow(
                        period_end_date=period_end,
                        cadence=Cadence.MONTHLY,
                        source_id=NSDL_SOURCE,
                        canonical_sector_id=sector.sector_id,
                        instrument_class=instrument,
                        net_flow_inr_cr=net_flow,
                        auc_or_aum_inr_cr=auc,
                        data_status=status,
                        provenance_id=nsdl_pid,
                    )
                )

            amfi_base = 1_250.0 if sector.slug == "chemicals" else 910.0
            if sector.slug == "chemicals" and month >= date(2026, 6, 1):
                amfi_base = 2_050.0
            amfi_flow = rounded(amfi_base + rng.uniform(-amfi_base * 0.35, amfi_base * 0.55), 2)
            aum_base = 28_500.0 if sector.slug == "chemicals" else 34_000.0
            aum = rounded(aum_base + index * 310.0 + rng.uniform(-500.0, 500.0), 2)
            rows.append(
                FactInstitutionalFlow(
                    period_end_date=period_end,
                    cadence=Cadence.MONTHLY,
                    source_id=AMFI_SOURCE,
                    canonical_sector_id=sector.sector_id,
                    instrument_class=InstrumentClass.EQUITY,
                    net_flow_inr_cr=amfi_flow,
                    auc_or_aum_inr_cr=aum,
                    data_status=status,
                    provenance_id=amfi_pid,
                )
            )
    return rows


def build_trade(provenance_by_month: dict[str, str]) -> list[FactTradeHsn]:
    rng = Random(SEED + 1)
    rows: list[FactTradeHsn] = []
    for index, month in enumerate(MONTHS):
        taxonomy = taxonomy_for(month)
        status = data_status_for(month)
        pid = provenance_by_month[f"{month_key(month)}:trade"]
        fx = 83.5 + index * 0.18 + rng.uniform(-0.35, 0.35)

        for hsn_code in active_hsn_codes(month):
            hsn = HSN_DEFS[hsn_code]
            for direction in (FlowDirection.EXPORT, FlowDirection.IMPORT):
                shares = EXPORT_SHARES if direction is FlowDirection.EXPORT else IMPORT_SHARES
                base = base_trade_value(hsn_code, direction)
                season = 1.0 + 0.18 * math.sin((index / 12.0) * 2.0 * math.pi + 0.4)
                growth = 1.0 + (0.006 if direction is FlowDirection.EXPORT else 0.004) * index
                monthly_total = base * season * growth
                price_base = unit_price(hsn_code, direction, month)
                unit_code = (
                    UnitCode.NOS
                    if hsn_code == "29420090" and month >= HS_2026_EFFECTIVE_FROM
                    else (UnitCode.NOS if hsn_code == "29339999" else hsn.unit_code)
                )

                for partner in PARTNERS:
                    share = shares[partner]
                    jitter = 1.0 + rng.uniform(-0.11, 0.11)
                    value_usd_mn = rounded(monthly_total * share * jitter, 6)
                    if value_usd_mn <= 0:
                        value_usd_mn = 0.01
                    price = price_base * (1.0 + rng.uniform(-0.06, 0.06))
                    quantity = rounded(value_usd_mn * 1_000_000.0 / price, 3)
                    if quantity <= 0:
                        quantity = 0.001
                    implied_price = rounded(value_usd_mn * 1_000_000.0 / quantity, 6)
                    value_inr_cr = rounded(value_usd_mn * fx / 10.0, 6)
                    rows.append(
                        FactTradeHsn(
                            period_month=month,
                            flow_direction=direction,
                            hs_taxonomy=taxonomy,
                            hsn_code=hsn_code,
                            partner_iso2=partner,
                            value_usd_mn=value_usd_mn,
                            value_inr_cr=value_inr_cr,
                            quantity=quantity,
                            unit_code=unit_code,
                            implied_unit_price_usd=implied_price,
                            data_status=status,
                            provenance_id=pid,
                        )
                    )
    rows.sort(
        key=lambda row: (
            row.period_month,
            row.hs_taxonomy.value,
            row.hsn_code,
            row.flow_direction.value,
            row.partner_iso2,
        )
    )
    return rows


def table_sql(spec: TableSpec) -> str:
    columns = []
    for column in spec.columns:
        nullability = "" if column.nullable else " NOT NULL"
        columns.append(f'  "{column.name}" {column.duckdb_type}{nullability}')
    return f"CREATE TABLE {spec.name} (\n" + ",\n".join(columns) + "\n)"


def write_parquet(models: list[BaseModel], spec: TableSpec, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = duckdb.connect()
    try:
        connection.execute("SET threads = 1")
        connection.execute(table_sql(spec))
        column_names = [column.name for column in spec.columns]
        placeholders = ", ".join("?" for _ in column_names)
        # Table and column names come from the frozen TableSpec, never upstream input.
        insert_sql = (
            f"INSERT INTO {spec.name} ({', '.join(f'"{name}"' for name in column_names)}) "  # noqa: S608
            f"VALUES ({placeholders})"
        )
        values = []
        for model in models:
            dumped = model.model_dump(by_alias=True)
            values.append(tuple(dumped[name] for name in column_names))
        connection.executemany(insert_sql, values)
        order_by = ", ".join(f'"{name}"' for name in spec.sort_keys)
        escaped = str(path).replace("'", "''")
        connection.execute(
            f"COPY (SELECT * FROM {spec.name} ORDER BY {order_by}) "  # noqa: S608
            f"TO '{escaped}' (FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 122880)"
        )
    finally:
        connection.close()


def write_json(path: Path, payload: dict[str, object]) -> bytes:
    text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    data = text.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def gzip_size(data: bytes) -> int:
    return len(gzip.compress(data, compresslevel=9, mtime=0))


def trade_sum(
    rows: list[FactTradeHsn],
    *,
    hsn_codes: tuple[str, ...],
    direction: FlowDirection,
    months: tuple[date, ...],
) -> float:
    total = sum(
        row.value_usd_mn
        for row in rows
        if row.hsn_code in hsn_codes
        and row.flow_direction is direction
        and row.period_month in months
    )
    return rounded(total, 6)


def pct_change(current: float, previous: float) -> float | None:
    if previous == 0:
        return None
    return rounded((current - previous) / abs(previous) * 100.0, 4)


def entity_ref(entity: EntityDef) -> EntityRef:
    return EntityRef(
        entity_id=entity.entity_id,
        display_name=entity.display_name,
        isin=entity.isin,
        slug=entity.slug,
        primary_sector_id=entity.sector_ids[0],
    )


def sector_entities(sector_id: str) -> tuple[EntityDef, ...]:
    return tuple(entity for entity in ENTITIES if sector_id in entity.sector_ids)


def sector_flow_timeseries(
    flows: list[FactInstitutionalFlow],
    sector_id: str,
) -> tuple[SectorFlowPoint, ...]:
    points: list[SectorFlowPoint] = []
    for month in MONTHS:
        period_end = last_day(month)
        nsdl = next(
            (
                row
                for row in flows
                if row.canonical_sector_id == sector_id
                and row.source_id == NSDL_SOURCE
                and row.instrument_class is InstrumentClass.EQUITY
                and row.period_end_date == period_end
            ),
            None,
        )
        amfi = next(
            (
                row
                for row in flows
                if row.canonical_sector_id == sector_id
                and row.source_id == AMFI_SOURCE
                and row.period_end_date == period_end
            ),
            None,
        )
        points.append(
            SectorFlowPoint(
                month=month,
                fpi_net_inr_cr=None if nsdl is None else nsdl.net_flow_inr_cr,
                amfi_net_inr_cr=None if amfi is None else amfi.net_flow_inr_cr,
                fpi_auc_inr_cr=None if nsdl is None else nsdl.auc_or_aum_inr_cr,
                amfi_aum_inr_cr=None if amfi is None else amfi.auc_or_aum_inr_cr,
                data_status=(DataStatus.FINAL if nsdl is None else nsdl.data_status),
            )
        )
    return tuple(points)


def divergence_data(
    sector: SectorDef,
    flows: list[FactInstitutionalFlow],
) -> DivergenceCardData:
    points: list[DivergencePoint] = []
    for month in LAST_6:
        period_end = last_day(month)
        fpi = next(
            row
            for row in flows
            if row.canonical_sector_id == sector.sector_id
            and row.source_id == NSDL_SOURCE
            and row.instrument_class is InstrumentClass.EQUITY
            and row.period_end_date == period_end
        )
        domestic = next(
            row
            for row in flows
            if row.canonical_sector_id == sector.sector_id
            and row.source_id == AMFI_SOURCE
            and row.period_end_date == period_end
        )
        points.append(
            DivergencePoint(
                month=month,
                fpi_net_inr_cr=fpi.net_flow_inr_cr,
                domestic_net_inr_cr=domestic.net_flow_inr_cr,
            )
        )

    fpi_total = rounded(sum(point.fpi_net_inr_cr for point in points), 2)
    domestic_total = rounded(sum(point.domestic_net_inr_cr for point in points), 2)
    direction = "outflow" if fpi_total < 0 else "inflow"
    if fpi_total < 0:
        headline = (
            "Sector FPI sold against market-wide equity demand"
            if domestic_total >= 0
            else "Sector FPI sold as market-wide equity demand fell"
        )
    else:
        headline = (
            "Sector FPI buying alongside market-wide equity demand"
            if domestic_total >= 0
            else "Sector FPI bought while market-wide equity demand fell"
        )
    subhead = (
        f"{len(points)}-month {sector.name.lower()} FPI net vs market-wide AMFI "
        "equity MF inflow in INR crore. Domestic is market-wide, not sector-specific."
    )
    if len(subhead) > 200:
        subhead = (
            f"{len(points)}-month sector FPI net vs market-wide AMFI equity MF inflow in "
            "INR crore. Domestic is market-wide, not sector-specific."
        )

    return DivergenceCardData(
        schema_version=SCHEMA_VERSION,
        generated_at_utc=GENERATED_AT,
        sector_id=sector.sector_id,
        sector_name=sector.name,
        slug=sector.slug,
        as_of_month=AS_OF_MONTH,
        window_months=len(LAST_6),
        fpi_net_inr_cr=fpi_total,
        domestic_net_inr_cr=domestic_total,
        absorption_ratio=None,
        fpi_direction=direction,
        headline=headline,
        subhead=subhead,
        monthly=tuple(points),
        source_note=(
            "NSDL FPI equity net for this sector; AMFI domestic equity is market-wide, "
            "not sector-specific."
        ),
        license=LicenseId.UPSTREAM_ATTRIBUTED_NONCOMMERCIAL_RESEARCH,
    )


def build_sector_slice(
    sector: SectorDef,
    flows: list[FactInstitutionalFlow],
    trade_rows: list[FactTradeHsn],
    provenance_by_month: dict[str, str],
) -> SectorSlice:
    timeseries = sector_flow_timeseries(flows, sector.sector_id)
    fpi_12m = rounded(
        sum(
            row.net_flow_inr_cr
            for row in flows
            if row.canonical_sector_id == sector.sector_id
            and row.source_id == NSDL_SOURCE
            and row.instrument_class is InstrumentClass.EQUITY
            and row.period_end_date.replace(day=1) in LAST_12
        ),
        2,
    )
    amfi_12m = rounded(
        sum(
            row.net_flow_inr_cr
            for row in flows
            if row.canonical_sector_id == sector.sector_id
            and row.source_id == AMFI_SOURCE
            and row.period_end_date.replace(day=1) in LAST_12
        ),
        2,
    )
    export_12m = trade_sum(
        trade_rows, hsn_codes=sector.hsn_codes, direction=FlowDirection.EXPORT, months=LAST_12
    )
    import_12m = trade_sum(
        trade_rows, hsn_codes=sector.hsn_codes, direction=FlowDirection.IMPORT, months=LAST_12
    )
    export_prev = trade_sum(
        trade_rows,
        hsn_codes=sector.hsn_codes,
        direction=FlowDirection.EXPORT,
        months=PREVIOUS_12,
    )
    import_prev = trade_sum(
        trade_rows,
        hsn_codes=sector.hsn_codes,
        direction=FlowDirection.IMPORT,
        months=PREVIOUS_12,
    )
    china_import = trade_sum(
        trade_rows,
        hsn_codes=sector.hsn_codes,
        direction=FlowDirection.IMPORT,
        months=LAST_12,
    )
    china_only = rounded(
        sum(
            row.value_usd_mn
            for row in trade_rows
            if row.hsn_code in sector.hsn_codes
            and row.flow_direction is FlowDirection.IMPORT
            and row.period_month in LAST_12
            and row.partner_iso2 == "CN"
        ),
        6,
    )
    latest = timeseries[-1]
    entities = sector_entities(sector.sector_id)
    provenance_ids = tuple(
        dict.fromkeys(provenance_by_month[f"{month_key(month)}:nsdl"] for month in MONTHS)
        | dict.fromkeys(provenance_by_month[f"{month_key(month)}:amfi"] for month in MONTHS)
        | dict.fromkeys(provenance_by_month[f"{month_key(month)}:trade"] for month in MONTHS)
    )

    return SectorSlice(
        schema_version=SCHEMA_VERSION,
        generated_at_utc=GENERATED_AT,
        sector_id=sector.sector_id,
        slug=sector.slug,
        canonical_name=sector.name,
        description=sector.description,
        parent_sector_id=None,
        as_of_month=AS_OF_MONTH,
        coverage_months=len(MONTHS),
        metrics=SectorMetrics(
            fpi_net_12m_inr_cr=fpi_12m,
            amfi_net_12m_inr_cr=amfi_12m,
            fpi_auc_latest_inr_cr=latest.fpi_auc_inr_cr,
            amfi_aum_latest_inr_cr=latest.amfi_aum_inr_cr,
            trade_export_12m_usd_mn=export_12m,
            trade_import_12m_usd_mn=import_12m,
            yoy_export_pct=pct_change(export_12m, export_prev),
            yoy_import_pct=pct_change(import_12m, import_prev),
            china_import_share_pct=(
                rounded(china_only / china_import * 100.0, 4) if china_import else None
            ),
            entity_count=len(entities),
            hsn_count=len(sector.hsn_codes),
        ),
        timeseries=timeseries,
        top_entities=tuple(entity_ref(entity) for entity in entities),
        divergence=divergence_data(sector, flows),
        provenance_ids=provenance_ids,
        licenses=(LicenseId.UPSTREAM_ATTRIBUTED_NONCOMMERCIAL_RESEARCH, LicenseId.GODL_INDIA),
        notes=(
            "FPI flows use NSDL month-end sector snapshots; domestic flows use AMFI "
            "monthly sector aggregates.",
            "Trade values are aggregated from golden TradeStat fixture rows.",
        ),
    )


def entity_trade_timeseries(
    entity: EntityDef,
    trade_rows: list[FactTradeHsn],
) -> tuple[EntityTradePoint, ...]:
    points: list[EntityTradePoint] = []
    for month in MONTHS:
        for hsn_code in entity.hsn_codes:
            exports = sum(
                row.value_usd_mn
                for row in trade_rows
                if row.hsn_code == hsn_code
                and row.period_month == month
                and row.flow_direction is FlowDirection.EXPORT
            )
            imports = sum(
                row.value_usd_mn
                for row in trade_rows
                if row.hsn_code == hsn_code
                and row.period_month == month
                and row.flow_direction is FlowDirection.IMPORT
            )
            if exports == 0 and imports == 0:
                continue
            points.append(
                EntityTradePoint(
                    month=month,
                    hsn_code=hsn_code,
                    export_value_usd_mn=rounded(exports, 6),
                    import_value_usd_mn=rounded(imports, 6),
                    net_balance_usd_mn=rounded(exports - imports, 6),
                )
            )
    return tuple(points)


def entity_slice(entity: EntityDef) -> EntitySlice:
    trade_points = entity_trade_timeseries(entity, TRADE_ROWS)
    exposures = tuple(
        EntityHsnExposure(
            hsn_code=hsn_code,
            hs_taxonomy=taxonomy_for(AS_OF_MONTH),
            exposure_role=ExposureRole.MANUFACTURER,
            evidence_url=entity.website_url,
            confidence=0.86 if hsn_code != "29339999" else 0.62,
        )
        for hsn_code in entity.hsn_codes
    )
    provenance_ids = tuple(
        dict.fromkeys(PROVENANCE_BY_MONTH[f"{month_key(month)}:trade"] for month in MONTHS)
    )
    return EntitySlice(
        schema_version=SCHEMA_VERSION,
        generated_at_utc=GENERATED_AT,
        entity_id=entity.entity_id,
        isin=entity.isin,
        legal_name=entity.legal_name,
        display_name=entity.display_name,
        slug=entity.slug,
        sector_ids=entity.sector_ids,
        hsn_codes=entity.hsn_codes,
        listing_status=ListingStatus.LISTED,
        aliases=entity.aliases,
        exposures=exposures,
        trade_timeseries=trade_points,
        provenance_ids=provenance_ids,
        licenses=(LicenseId.GODL_INDIA,),
        notes=(
            "Entity-to-HSN mapping is illustrative in golden fixtures; the real registry "
            "requires human-verified evidence URLs.",
        ),
    )


def hsn_timeseries(hsn_code: str, trade_rows: list[FactTradeHsn]) -> tuple[HsnTradePoint, ...]:
    points: list[HsnTradePoint] = []
    by_month: dict[date, list[FactTradeHsn]] = {}
    for row in trade_rows:
        if row.hsn_code == hsn_code:
            by_month.setdefault(row.period_month, []).append(row)

    previous: dict[date, tuple[float, float, UnitCode, HsTaxonomy]] = {}
    for month in MONTHS:
        rows = by_month.get(month)
        if not rows:
            continue
        exports = sum(
            row.value_usd_mn for row in rows if row.flow_direction is FlowDirection.EXPORT
        )
        imports = sum(
            row.value_usd_mn for row in rows if row.flow_direction is FlowDirection.IMPORT
        )
        export_qty = sum(
            row.quantity or 0.0 for row in rows if row.flow_direction is FlowDirection.EXPORT
        )
        import_qty = sum(
            row.quantity or 0.0 for row in rows if row.flow_direction is FlowDirection.IMPORT
        )
        unit_code = rows[0].unit_code
        taxonomy = rows[0].hs_taxonomy
        export_price = rounded(exports * 1_000_000.0 / export_qty, 6) if export_qty else None
        import_price = rounded(imports * 1_000_000.0 / import_qty, 6) if import_qty else None
        prior = previous.get(date(month.year - 1, month.month, 1))
        comparable = prior is not None and prior[2] is unit_code and prior[3] is taxonomy
        yoy_export = pct_change(exports, prior[0]) if comparable and prior else None
        yoy_import = pct_change(imports, prior[1]) if comparable and prior else None

        points.append(
            HsnTradePoint(
                month=month,
                hs_taxonomy=taxonomy,
                export_value_usd_mn=rounded(exports, 6),
                import_value_usd_mn=rounded(imports, 6),
                export_quantity=rounded(export_qty, 3) if export_qty else None,
                import_quantity=rounded(import_qty, 3) if import_qty else None,
                unit_code=unit_code,
                export_unit_price_usd=export_price,
                import_unit_price_usd=import_price,
                yoy_export_pct=yoy_export,
                yoy_import_pct=yoy_import,
                comparable_yoy=comparable,
            )
        )
        previous[month] = (exports, imports, unit_code, taxonomy)
    return tuple(points)


def hsn_partners(hsn_code: str, trade_rows: list[FactTradeHsn]) -> tuple[HsnPartnerRow, ...]:
    totals: dict[tuple[str, FlowDirection], float] = {}
    quantities: dict[tuple[str, FlowDirection], float] = {}
    unit_codes: dict[tuple[str, FlowDirection], UnitCode] = {}
    for row in trade_rows:
        if row.hsn_code != hsn_code or row.period_month not in LAST_12:
            continue
        key = (row.partner_iso2, row.flow_direction)
        totals[key] = totals.get(key, 0.0) + row.value_usd_mn
        quantities[key] = quantities.get(key, 0.0) + (row.quantity or 0.0)
        unit_codes[key] = row.unit_code

    result: list[HsnPartnerRow] = []
    for direction in (FlowDirection.EXPORT, FlowDirection.IMPORT):
        direction_total = sum(value for (_, flow), value in totals.items() if flow is direction)
        if direction_total == 0:
            continue
        keys = sorted(
            (key for key in totals if key[1] is direction),
            key=lambda key: (-totals[key], key[0]),
        )
        for partner, flow in keys:
            quantity = quantities[(partner, flow)]
            value = totals[(partner, flow)]
            result.append(
                HsnPartnerRow(
                    partner_iso2=partner,
                    flow_direction=flow,
                    value_usd_mn=rounded(value, 6),
                    share_pct=rounded(value / direction_total * 100.0, 4),
                    quantity=rounded(quantity, 3) if quantity else None,
                    unit_code=unit_codes[(partner, flow)],
                    unit_price_usd=(
                        rounded(value * 1_000_000.0 / quantity, 6) if quantity else None
                    ),
                )
            )
    return tuple(result)


def hsn_slice(hsn_code: str) -> HsnSlice:
    definition = HSN_DEFS[hsn_code]
    provenance_ids = tuple(
        dict.fromkeys(
            PROVENANCE_BY_MONTH[f"{month_key(month)}:trade"]
            for month in MONTHS
            if hsn_code in active_hsn_codes(month)
        )
    )
    top_entities = tuple(entity_ref(entity) for entity in ENTITIES if hsn_code in entity.hsn_codes)
    current_unit = (
        UnitCode.NOS
        if hsn_code == "29420090" and AS_OF_MONTH >= HS_2026_EFFECTIVE_FROM
        else definition.unit_code
    )
    return HsnSlice(
        schema_version=SCHEMA_VERSION,
        generated_at_utc=GENERATED_AT,
        hsn_code=hsn_code,
        hs_taxonomy=taxonomy_for(AS_OF_MONTH),
        description=definition.description,
        chapter=definition.chapter,
        unit_code=current_unit,
        as_of_month=AS_OF_MONTH,
        coverage_months=len(hsn_timeseries(hsn_code, TRADE_ROWS)),
        timeseries=hsn_timeseries(hsn_code, TRADE_ROWS),
        partners_12m=hsn_partners(hsn_code, TRADE_ROWS),
        top_entities=top_entities,
        taxonomy_transitions=TRANSITIONS.get(hsn_code, ()),
        provenance_ids=provenance_ids,
        licenses=(LicenseId.GODL_INDIA,),
        notes=(
            "Year-on-year unit-price changes are suppressed when the taxonomy or unit "
            "code differs from the prior-year period.",
        ),
    )


def search_index() -> SearchIndexFile:
    entries: list[SearchIndexEntry] = []
    for sector in SECTORS:
        entries.append(
            SearchIndexEntry(
                id=f"sector:{sector.slug}",
                kind="sector",
                label=sector.name,
                subtitle=f"Sector · {len(sector_entities(sector.sector_id))} mapped entities",
                href=f"/sectors/{sector.slug}/",
                keywords=("sector", sector.name.lower(), *sector.hsn_codes),
                sector_ids=(sector.sector_id,),
                hsn_code=None,
                isin=None,
            )
        )
    for entity in ENTITIES:
        entries.append(
            SearchIndexEntry(
                id=f"entity:{entity.isin}",
                kind="entity",
                label=entity.display_name,
                subtitle=f"Entity · {entity.legal_name}",
                href=f"/entities/{entity.isin}/",
                keywords=(
                    entity.display_name.lower(),
                    entity.legal_name.lower(),
                    entity.isin,
                    *entity.aliases,
                ),
                sector_ids=entity.sector_ids,
                hsn_code=None,
                isin=entity.isin,
            )
        )
    for hsn_code in sorted(HSN_DEFS):
        definition = HSN_DEFS[hsn_code]
        entries.append(
            SearchIndexEntry(
                id=f"hsn:{hsn_code}",
                kind="hsn",
                label=f"HS {hsn_code}",
                subtitle=definition.description,
                href=f"/trade/hsn/{hsn_code}/",
                keywords=("hsn", hsn_code, definition.description.lower()),
                sector_ids=definition.sectors,
                hsn_code=hsn_code,
                isin=None,
            )
        )
    entries.sort(key=lambda entry: ({"sector": 0, "entity": 1, "hsn": 2}[entry.kind], entry.id))
    return SearchIndexFile(
        schema_version=SCHEMA_VERSION,
        generated_at_utc=GENERATED_AT,
        entries=tuple(entries),
    )


def write_slices(
    sector_slices: list[SectorSlice],
    entity_slices: list[EntitySlice],
    hsn_slices: list[HsnSlice],
    divergences: list[DivergenceCardData],
) -> list[tuple[Path, str, int, bytes]]:
    written: list[tuple[Path, str, int, bytes]] = []
    for sector_slice in sector_slices:
        path = API_DIR / "sectors" / f"{sector_slice.slug}.json"
        data = write_json(path, sector_slice.model_dump(mode="json", by_alias=True))
        written.append((path, "SectorSlice", 1, data))
    for entity_slice_value in entity_slices:
        path = API_DIR / "entities" / f"{entity_slice_value.isin}.json"
        data = write_json(path, entity_slice_value.model_dump(mode="json", by_alias=True))
        written.append((path, "EntitySlice", 1, data))
    for hsn_slice_value in hsn_slices:
        path = API_DIR / "hsn" / f"{hsn_slice_value.hsn_code}.json"
        data = write_json(path, hsn_slice_value.model_dump(mode="json", by_alias=True))
        written.append((path, "HsnSlice", 1, data))
    for divergence in divergences:
        path = API_DIR / "divergence" / f"{divergence.slug}.json"
        data = write_json(path, divergence.model_dump(mode="json", by_alias=True))
        written.append((path, "DivergenceCardData", 1, data))
    return written


def write_search_index(index: SearchIndexFile) -> tuple[Path, str, int, bytes]:
    path = API_DIR / "search-index.json"
    data = write_json(path, index.model_dump(mode="json", by_alias=True))
    return path, "SearchIndexFile", len(index.entries), data


def build_manifest(
    written: list[tuple[Path, str, int, bytes]],
    trade_rows: list[FactTradeHsn],
) -> ReleaseManifest:
    files: list[ReleaseFile] = []
    for path, schema_name, records, data in sorted(written, key=lambda item: item[0]):
        relative = path.relative_to(API_DIR).as_posix()
        files.append(
            ReleaseFile(
                path=relative,
                sha256=hashlib.sha256(data).hexdigest(),
                bytes=len(data),
                gzip_bytes=gzip_size(data),
                schema_name=schema_name,
                records=records,
            )
        )

    export_total = trade_sum(
        trade_rows,
        hsn_codes=tuple(HSN_DEFS),
        direction=FlowDirection.EXPORT,
        months=MONTHS,
    )
    import_total = trade_sum(
        trade_rows,
        hsn_codes=tuple(HSN_DEFS),
        direction=FlowDirection.IMPORT,
        months=MONTHS,
    )
    release_hash = hashlib.sha256(
        "|".join(f"{file.path}:{file.sha256}" for file in files).encode("utf-8")
    ).hexdigest()[:8]

    return ReleaseManifest(
        schema_version=SCHEMA_VERSION,
        release_id=f"rel-{SNAPSHOT_DATE.isoformat()}-{release_hash}",
        snapshot_date=SNAPSHOT_DATE,
        generated_at_utc=GENERATED_AT,
        pipeline_git_sha=PIPELINE_GIT_SHA,
        api_base_path=API_BASE_PATH,
        coverage=ReleaseCoverage(
            start_month=MONTHS[0],
            end_month=AS_OF_MONTH,
            month_count=len(MONTHS),
            source_ids=(NSDL_SOURCE, AMFI_SOURCE, TRADE_SOURCE),
        ),
        files=tuple(files),
        reconciliation=(
            ReconciliationCheck(
                dataset="tradestat_export",
                published_total_usd_mn=export_total,
                computed_total_usd_mn=export_total,
                delta_pct=0.0,
                status="pass",
            ),
            ReconciliationCheck(
                dataset="tradestat_import",
                published_total_usd_mn=import_total,
                computed_total_usd_mn=import_total,
                delta_pct=0.0,
                status="pass",
            ),
        ),
        licenses=(LicenseId.GODL_INDIA, LicenseId.UPSTREAM_ATTRIBUTED_NONCOMMERCIAL_RESEARCH),
        checksum_algorithm="sha256",
        total_gzip_bytes=sum(file.gzip_bytes for file in files),
        notes=(
            "Golden fixtures for Step 0. Regenerate with "
            "`uv run python contracts/scripts/generate_golden_fixtures.py`.",
        ),
    )


def main() -> int:
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    API_DIR.mkdir(parents=True, exist_ok=True)

    global PROVENANCE_BY_MONTH, TRADE_ROWS
    provenance, PROVENANCE_BY_MONTH = build_provenance()
    flows = build_institutional_flows(PROVENANCE_BY_MONTH)
    TRADE_ROWS = build_trade(PROVENANCE_BY_MONTH)

    write_parquet(
        flows, FACT_INSTITUTIONAL_FLOWS_TABLE, FIXTURES_DIR / "fact_institutional_flows.parquet"
    )
    write_parquet(TRADE_ROWS, FACT_TRADE_HSN_TABLE, FIXTURES_DIR / "fact_trade_hsn.parquet")
    write_parquet(provenance, META_PROVENANCE_TABLE, FIXTURES_DIR / "meta_provenance.parquet")

    sector_slices = [
        build_sector_slice(sector, flows, TRADE_ROWS, PROVENANCE_BY_MONTH) for sector in SECTORS
    ]
    entity_slices = [entity_slice(entity) for entity in ENTITIES]
    hsn_slices = [hsn_slice(hsn_code) for hsn_code in sorted(HSN_DEFS)]
    divergences = [divergence_data(sector, flows) for sector in SECTORS]

    written = write_slices(sector_slices, entity_slices, hsn_slices, divergences)
    search = search_index()
    written.append(write_search_index(search))
    manifest = build_manifest(written, TRADE_ROWS)
    write_json(
        API_DIR / "releases" / "latest.json",
        manifest.model_dump(mode="json", by_alias=True),
    )

    print(
        f"Wrote {len(flows)} flow rows, {len(TRADE_ROWS)} trade rows, "
        f"{len(provenance)} provenance rows, and {len(written) + 1} JSON slices "
        f"to {FIXTURES_DIR.relative_to(ROOT)}."
    )
    return 0


PROVENANCE_BY_MONTH: dict[str, str] = {}
TRADE_ROWS: list[FactTradeHsn] = []


if __name__ == "__main__":
    raise SystemExit(main())
