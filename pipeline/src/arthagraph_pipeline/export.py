"""Compile deterministic Gold Parquet, SQLite, diffs, and static JSON slices."""

from __future__ import annotations

import calendar
import gzip
import hashlib
import json
import os
import shutil
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any

import duckdb
from arthagraph_contracts.api_models import (
    TOTAL_MARKET_EQUITY_SECTOR_ID,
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
from arthagraph_contracts.models import (
    API_BASE_PATH,
    FACT_INSTITUTIONAL_FLOWS_TABLE,
    FACT_TRADE_HSN_TABLE,
    META_PROVENANCE_TABLE,
    SCHEMA_VERSION,
    DataStatus,
    ExposureRole,
    FlowDirection,
    HsTaxonomy,
    LicenseId,
    ListingStatus,
    TableSpec,
    UnitCode,
)

from config.platform import GUARDRAILS

from .errors import PipelineError, SliceBudgetError
from .inputs import create_trade_effective_view
from .registry import (
    EntityRecord,
    HsnMapping,
    Registry,
    SectorRecord,
    concordance_change_type,
)

SLICE_LIMIT_GZIP = GUARDRAILS.max_slice_gzip_bytes
SEARCH_INDEX_LIMIT_GZIP = GUARDRAILS.max_search_index_gzip_bytes
DIVERGENCE_WINDOW_MONTHS = 6
MARKET_EQUITY_SECTOR_ID = TOTAL_MARKET_EQUITY_SECTOR_ID
MARKET_EQUITY_SLUG = "total-market-equity"
MARKET_EQUITY_NAME = "Total Market Equity"
MARKET_EQUITY_AMFI_BUCKET = "sec:amfi-equity"
_PIPELINE_GIT_SHA = hashlib.sha256(b"arthagraph-pipeline:0.1.0").hexdigest()[:40]
_SCHEMA_BY_NAME = {
    "SectorSlice": "sector_slice.schema.json",
    "EntitySlice": "entity_slice.schema.json",
    "HsnSlice": "hsn_slice.schema.json",
    "SearchIndexFile": "search_index_file.schema.json",
    "DivergenceCardData": "divergence_card_data.schema.json",
    "ReleaseManifest": "release_manifest.schema.json",
}
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class Artifact:
    path: Path
    schema_name: str
    records: int


@dataclass(frozen=True, slots=True)
class MonthlyTrade:
    month: date
    hsn_code: str
    hs_taxonomy: str
    unit_code: str
    export_value_usd_mn: float
    import_value_usd_mn: float
    export_quantity: float | None
    import_quantity: float | None
    provenance_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FlowPoint:
    month: date
    net_flow_inr_cr: float
    aum_inr_cr: float | None
    data_status: DataStatus
    provenance_ids: tuple[str, ...]


def _generated_at(snapshot: date) -> datetime:
    return datetime.combine(snapshot, time.min, tzinfo=UTC)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def gzip_size(data: bytes) -> int:
    return len(gzip.compress(data, compresslevel=9, mtime=0))


def _json_bytes(payload: Any) -> bytes:
    return (json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode(
        "utf-8"
    )


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, bool | int | float | str) or value is None:
        return value
    return str(value)


def _month_start(value: date) -> date:
    return date(value.year, value.month, 1)


def _last_day(value: date) -> date:
    return date(value.year, value.month, calendar.monthrange(value.year, value.month)[1])


def _round(value: float | None, digits: int = 6) -> float | None:
    return None if value is None else round(float(value), digits)


def _pct_change(current: float, previous: float) -> float | None:
    if previous == 0:
        return None
    return round((current - previous) / abs(previous) * 100.0, 4)


def _year_of(value: date) -> str:
    return f"{value.year:04d}"


def _copy_parquet(connection: duckdb.DuckDBPyConnection, select_sql: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    escaped = str(temporary).replace("'", "''")
    connection.execute(
        f"COPY ({select_sql}) TO '{escaped}' "
        "(FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 122880)"
    )
    os.replace(temporary, target)


def _column_sql(spec: TableSpec) -> str:
    return ", ".join(f'"{column.name}"' for column in spec.columns)


def write_gold_parquet(connection: duckdb.DuckDBPyConnection, out_dir: Path) -> list[Artifact]:
    """Write Hive-partitioned ZSTD Parquet and meta_provenance."""
    artifacts: list[Artifact] = []
    for table, spec, period_column in (
        ("fact_trade_hsn", FACT_TRADE_HSN_TABLE, "period_month"),
        (
            "fact_institutional_flows",
            FACT_INSTITUTIONAL_FLOWS_TABLE,
            "period_end_date",
        ),
    ):
        years = [
            int(row[0])
            for row in connection.execute(
                f"SELECT DISTINCT year({period_column}) FROM {table} ORDER BY 1"  # noqa: S608
            ).fetchall()
        ]
        column_list = _column_sql(spec)
        order_by = ", ".join(f'"{name}"' for name in spec.sort_keys)
        for year in years:
            target = out_dir / "v1" / table / f"year={year:04d}" / "data.parquet"
            select_sql = (
                f"SELECT {column_list} FROM {table} "  # noqa: S608
                f"WHERE year({period_column}) = {year} ORDER BY {order_by}"
            )
            _copy_parquet(connection, select_sql, target)
            row = connection.execute(
                f"SELECT count(*) FROM {table} "  # noqa: S608
                f"WHERE year({period_column}) = {year}"
            ).fetchone()
            records = int(row[0]) if row is not None else 0
            artifacts.append(
                Artifact(
                    path=target,
                    schema_name=(
                        "FactTradeHsn" if table == "fact_trade_hsn" else "FactInstitutionalFlow"
                    ),
                    records=records,
                )
            )

    target = out_dir / "v1" / "meta_provenance.parquet"
    order_by = ", ".join(f'"{name}"' for name in META_PROVENANCE_TABLE.sort_keys)
    _copy_parquet(
        connection,
        f"SELECT {_column_sql(META_PROVENANCE_TABLE)} FROM meta_provenance "  # noqa: S608
        f"ORDER BY {order_by}",
        target,
    )
    row = connection.execute("SELECT count(*) FROM meta_provenance").fetchone()
    records = int(row[0]) if row is not None else 0
    artifacts.append(Artifact(target, "MetaProvenance", records))
    return artifacts


_SQLITE_TYPES = {
    "DATE": "TEXT",
    "TIMESTAMPTZ": "TEXT",
    "DOUBLE": "REAL",
    "BOOLEAN": "INTEGER",
}


def _sqlite_value(value: Any) -> Any:
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(UTC)
        return value.isoformat(timespec="seconds").replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    return value


def write_sqlite(connection: duckdb.DuckDBPyConnection, out_dir: Path) -> Artifact:
    """Build one deterministic read-only SQLite snapshot."""
    path = out_dir / "v1" / "arthagraph-latest.sqlite"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".sqlite.tmp")
    if temporary.exists():
        temporary.unlink()
    database = sqlite3.connect(temporary)
    try:
        database.execute("PRAGMA page_size = 4096")
        database.execute("PRAGMA journal_mode = DELETE")
        database.execute("PRAGMA synchronous = OFF")
        database.execute("PRAGMA application_id = 1095911752")
        for table, spec in (
            ("fact_trade_hsn", FACT_TRADE_HSN_TABLE),
            ("fact_institutional_flows", FACT_INSTITUTIONAL_FLOWS_TABLE),
            ("meta_provenance", META_PROVENANCE_TABLE),
        ):
            columns = ", ".join(
                f'"{column.name}" {_SQLITE_TYPES.get(column.duckdb_type, "TEXT")}'
                for column in spec.columns
            )
            database.execute(f'CREATE TABLE "{table}" ({columns})')
            column_list = _column_sql(spec)
            order_by = ", ".join(f'"{name}"' for name in spec.sort_keys)
            cursor = connection.execute(
                f"SELECT {column_list} FROM {table} ORDER BY {order_by}"  # noqa: S608
            )
            placeholders = ", ".join("?" for _ in spec.columns)
            rows = [tuple(_sqlite_value(value) for value in row) for row in cursor.fetchall()]
            database.executemany(
                f'INSERT INTO "{table}" ({column_list}) VALUES ({placeholders})',  # noqa: S608
                rows,
            )
            key_columns = ", ".join(f'"{name}"' for name in spec.primary_key)
            database.execute(f'CREATE UNIQUE INDEX "ux_{table}" ON "{table}" ({key_columns})')
            if table == "fact_trade_hsn":
                database.execute(
                    'CREATE INDEX "ix_fact_trade_hsn_period" '
                    'ON "fact_trade_hsn" (period_month, hsn_code)'
                )
            elif table == "fact_institutional_flows":
                database.execute(
                    'CREATE INDEX "ix_fact_institutional_flows_period" '
                    'ON "fact_institutional_flows" (period_end_date, source_id)'
                )
        database.commit()
    finally:
        database.close()
    os.replace(temporary, path)
    records = 0
    for table in ("fact_trade_hsn", "fact_institutional_flows", "meta_provenance"):
        row = connection.execute(f"SELECT count(*) FROM {table}").fetchone()  # noqa: S608
        records += int(row[0]) if row is not None else 0
    return Artifact(path, "SQLite", records)


def write_diff(connection: duckdb.DuckDBPyConnection, out_dir: Path, snapshot: date) -> Artifact:
    """Write the latest-month upsert diff as deterministic NDJSON."""
    month = _month_start(snapshot)
    lines: list[str] = []

    trade_columns = [column.name for column in FACT_TRADE_HSN_TABLE.columns]
    trade_rows = connection.execute(
        f"SELECT {_column_sql(FACT_TRADE_HSN_TABLE)} FROM fact_trade_hsn "  # noqa: S608
        f"WHERE period_month = DATE '{month.isoformat()}' "
        "ORDER BY period_month, hs_taxonomy, hsn_code, flow_direction, partner_iso2"
    ).fetchall()
    for row in trade_rows:
        values = dict(zip(trade_columns, row, strict=True))
        key = {
            "flow_direction": values["flow_direction"],
            "hs_taxonomy": values["hs_taxonomy"],
            "hsn_code": values["hsn_code"],
            "partner_iso2": values["partner_iso2"],
            "period_month": values["period_month"].isoformat(),
        }
        lines.append(
            json.dumps(
                {
                    "key": key,
                    "record_type": "fact_trade_hsn",
                    "snapshot": snapshot.isoformat(),
                    "values": _json_safe(values),
                },
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            )
        )

    flow_columns = [column.name for column in FACT_INSTITUTIONAL_FLOWS_TABLE.columns]
    flow_rows = connection.execute(
        f"SELECT {_column_sql(FACT_INSTITUTIONAL_FLOWS_TABLE)} "  # noqa: S608
        f"FROM fact_institutional_flows "
        f"WHERE period_end_date BETWEEN DATE '{month.isoformat()}' "
        f"AND DATE '{snapshot.isoformat()}' "
        "ORDER BY period_end_date, source_id, canonical_sector_id, instrument_class"
    ).fetchall()
    for row in flow_rows:
        values = dict(zip(flow_columns, row, strict=True))
        key = {
            "canonical_sector_id": values["canonical_sector_id"],
            "instrument_class": values["instrument_class"],
            "period_end_date": values["period_end_date"].isoformat(),
            "source_id": values["source_id"],
        }
        lines.append(
            json.dumps(
                {
                    "key": key,
                    "record_type": "fact_institutional_flows",
                    "snapshot": snapshot.isoformat(),
                    "values": _json_safe(values),
                },
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            )
        )

    lines.sort()
    data = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
    target = out_dir / "v1" / "diffs" / f"{snapshot.isoformat()}.ndjson"
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".ndjson.tmp")
    temporary.write_bytes(data)
    os.replace(temporary, target)
    return Artifact(target, "FactDiff", len(lines))


class SliceBuilder:
    """Shape contract models from the same rows the Gold build uses."""

    def __init__(
        self,
        connection: duckdb.DuckDBPyConnection,
        registry: Registry,
        snapshot: date,
        *,
        sip_available: bool,
    ) -> None:
        self.connection = connection
        self.registry = registry
        self.snapshot = snapshot
        self.sip_available = sip_available
        self.generated_at = _generated_at(snapshot)
        self.mapped_hsn_codes = frozenset(mapping.hsn_code for mapping in registry.mappings)
        self.trade_rows = self._rows("fact_trade_hsn")
        self.flow_rows = self._rows("fact_institutional_flows")
        self.effective_trade = self._rows("trade_effective")
        self.monthly = self._monthly_trade()
        self.hsn_months: dict[str, list[MonthlyTrade]] = {}
        for point in self.monthly.values():
            self.hsn_months.setdefault(point.hsn_code, []).append(point)
        for points in self.hsn_months.values():
            points.sort(key=lambda point: point.month)
        self.all_months = sorted(
            {point.month for point in self.monthly.values()}
            | {_month_start(row["period_end_date"]) for row in self.flow_rows}
        )
        self.last_12 = self.all_months[-12:]
        self.previous_12 = self.all_months[-24:-12]
        self.nsdl = self._flow_index("nsdl_fpi_sectoral")
        self.nsdl_equity = self._flow_index("nsdl_fpi_sectoral", "equity")
        self.amfi_equity = self._flow_index("amfi_monthly", "equity")
        self.market_fpi_equity = self._market_fpi_equity_index()
        self.market_domestic_equity = self._market_domestic_equity_index()
        self.market_domestic_aum = self._market_domestic_aum_index()
        self.hsn_sectors = self._hsn_sectors()

    def _rows(self, table: str) -> list[dict[str, Any]]:
        cursor = self.connection.execute(f"SELECT * FROM {table}")  # noqa: S608
        columns = [description[0] for description in cursor.description or ()]
        return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]

    def _monthly_trade(self) -> dict[tuple[date, str], MonthlyTrade]:
        create_trade_effective_view(self.connection)
        cursor = self.connection.execute("SELECT * FROM trade_effective")
        columns = [description[0] for description in cursor.description or ()]
        rows = [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]
        grouped: dict[tuple[date, str], dict[str, Any]] = {}
        for row in rows:
            month = row["period_month"]
            hsn = row["hsn_code"]
            bucket = grouped.setdefault(
                (month, hsn),
                {
                    "taxonomy": row["hs_taxonomy"],
                    "unit": row["unit_code"],
                    "export_value": 0.0,
                    "import_value": 0.0,
                    "export_quantity": None,
                    "import_quantity": None,
                    "provenance": set(),
                },
            )
            if row["flow_direction"] == "export":
                bucket["export_value"] += float(row["value_usd_mn"] or 0.0)
                if row["quantity"] is not None:
                    bucket["export_quantity"] = float(bucket["export_quantity"] or 0.0) + float(
                        row["quantity"]
                    )
            else:
                bucket["import_value"] += float(row["value_usd_mn"] or 0.0)
                if row["quantity"] is not None:
                    bucket["import_quantity"] = float(bucket["import_quantity"] or 0.0) + float(
                        row["quantity"]
                    )
            bucket["provenance"].add(row["_provenance_id"])
        result: dict[tuple[date, str], MonthlyTrade] = {}
        for (month, hsn), bucket in grouped.items():
            result[(month, hsn)] = MonthlyTrade(
                month=month,
                hsn_code=hsn,
                hs_taxonomy=str(bucket["taxonomy"]),
                unit_code=str(bucket["unit"]),
                export_value_usd_mn=float(bucket["export_value"]),
                import_value_usd_mn=float(bucket["import_value"]),
                export_quantity=(
                    None if bucket["export_quantity"] is None else float(bucket["export_quantity"])
                ),
                import_quantity=(
                    None if bucket["import_quantity"] is None else float(bucket["import_quantity"])
                ),
                provenance_ids=tuple(sorted(bucket["provenance"])),
            )
        return result

    def _flow_index(
        self, source_id: str, instrument_class: str | None = None
    ) -> dict[tuple[str, date], FlowPoint]:
        grouped: dict[tuple[str, date], dict[str, Any]] = {}
        for row in self.flow_rows:
            if row["source_id"] != source_id:
                continue
            if instrument_class is not None and row["instrument_class"] != instrument_class:
                continue
            month = _month_start(row["period_end_date"])
            sector = str(row["canonical_sector_id"])
            bucket = grouped.setdefault(
                (sector, month),
                {"net": 0.0, "aum": None, "status": row["data_status"], "prov": set()},
            )
            bucket["net"] += float(row["net_flow_inr_cr"] or 0.0)
            if row["auc_or_aum_inr_cr"] is not None:
                bucket["aum"] = float(bucket["aum"] or 0.0) + float(row["auc_or_aum_inr_cr"])
            bucket["prov"].add(row["_provenance_id"])
        return {
            key: FlowPoint(
                month=key[1],
                net_flow_inr_cr=float(value["net"]),
                aum_inr_cr=None if value["aum"] is None else float(value["aum"]),
                data_status=DataStatus(value["status"]),
                provenance_ids=tuple(sorted(value["prov"])),
            )
            for key, value in grouped.items()
        }

    def _market_fpi_equity_index(self) -> dict[date, float]:
        """Sum NSDL equity facts across every published sector, per month."""
        totals: dict[date, float] = {}
        for (_, month), point in sorted(self.nsdl_equity.items()):
            totals[month] = totals.get(month, 0.0) + point.net_flow_inr_cr
        return totals

    def _market_domestic_equity_index(self) -> dict[date, float]:
        """Return AMFI market-wide equity MF net inflows, never sector-attributed.

        The canonical source is the ``sec:amfi-equity`` bucket. Golden fixtures
        and older releases may attach equity rows to sector ids instead; in that
        case sum those rows once per month so every sector card still sees the
        same market-wide denominator.
        """
        totals: dict[date, float] = {}
        months = sorted({month for (_, month) in self.amfi_equity})
        for month in months:
            bucket = self.amfi_equity.get((MARKET_EQUITY_AMFI_BUCKET, month))
            if bucket is not None:
                totals[month] = bucket.net_flow_inr_cr
                continue
            sector_rows = sorted(
                point.net_flow_inr_cr
                for (sector_id, point_month), point in self.amfi_equity.items()
                if point_month == month and not sector_id.startswith("sec:amfi-")
            )
            if sector_rows:
                totals[month] = sum(sector_rows)
        return totals

    def _market_domestic_aum_index(self) -> dict[date, float]:
        """Return the same market-wide AMFI equity AUM denominator for every sector."""
        totals: dict[date, float] = {}
        months = sorted({month for (_, month) in self.amfi_equity})
        for month in months:
            bucket = self.amfi_equity.get((MARKET_EQUITY_AMFI_BUCKET, month))
            if bucket is not None and bucket.aum_inr_cr is not None:
                totals[month] = bucket.aum_inr_cr
                continue
            sector_aums = sorted(
                point.aum_inr_cr
                for (sector_id, point_month), point in self.amfi_equity.items()
                if point_month == month
                and not sector_id.startswith("sec:amfi-")
                and point.aum_inr_cr is not None
            )
            if sector_aums:
                totals[month] = sum(sector_aums)
        return totals

    def _market_domestic_provenance_ids(self, months: set[date]) -> set[str]:
        provenance: set[str] = set()
        for month in months:
            bucket = self.amfi_equity.get((MARKET_EQUITY_AMFI_BUCKET, month))
            if bucket is not None:
                provenance.update(bucket.provenance_ids)
                continue
            for (sector_id, point_month), point in self.amfi_equity.items():
                if point_month == month and not sector_id.startswith("sec:amfi-"):
                    provenance.update(point.provenance_ids)
        return provenance

    def _market_domestic_status(self, month: date) -> DataStatus:
        bucket = self.amfi_equity.get((MARKET_EQUITY_AMFI_BUCKET, month))
        if bucket is not None:
            return bucket.data_status
        for (sector_id, point_month), point in self.amfi_equity.items():
            if point_month == month and not sector_id.startswith("sec:amfi-"):
                return point.data_status
        return DataStatus.FINAL

    def _hsn_sectors(self) -> dict[str, tuple[str, ...]]:
        result: dict[str, list[str]] = {}
        for mapping in self.registry.mappings:
            entity = self.registry.entities.get(mapping.entity_id)
            if entity is None:
                continue
            for sector_id in entity.sector_ids:
                result.setdefault(mapping.hsn_code, [])
                if sector_id not in result[mapping.hsn_code]:
                    result[mapping.hsn_code].append(sector_id)
        return {hsn: tuple(sorted(sectors)) for hsn, sectors in result.items()}

    def _entity_ref(self, entity: EntityRecord) -> EntityRef:
        return EntityRef(
            entity_id=entity.entity_id,
            display_name=entity.display_name,
            isin=entity.isin,
            slug=entity.slug,
            primary_sector_id=entity.primary_sector_id,
        )

    def _sector_refs(self, sector: SectorRecord, limit: int = 10) -> tuple[EntityRef, ...]:
        return tuple(
            self._entity_ref(entity)
            for entity in self.registry.entities_in_sector(sector.sector_id)[:limit]
        )

    def _sector_trade_totals(
        self, sector_id: str, months: Iterable[date], direction: FlowDirection
    ) -> float:
        wanted = set(months)
        hsn_codes = set(self.registry.sector_hsns(sector_id))
        return round(
            sum(
                point.export_value_usd_mn
                if direction is FlowDirection.EXPORT
                else point.import_value_usd_mn
                for point in self.monthly.values()
                if point.hsn_code in hsn_codes and point.month in wanted
            ),
            6,
        )

    def _sector_flow_points(self, sector_id: str, months: list[date]) -> list[SectorFlowPoint]:
        points: list[SectorFlowPoint] = []
        for month in months:
            nsdl = self.nsdl.get((sector_id, month))
            # AMFI publishes one market-wide equity series. Attach it to every
            # sector as a shared context series; never imply it is sector flow.
            amfi = self.market_domestic_equity.get(month)
            amfi_aum = self.market_domestic_aum.get(month)
            status = DataStatus.FINAL
            if nsdl is not None:
                status = nsdl.data_status
            elif amfi is not None:
                status = self._market_domestic_status(month)
            points.append(
                SectorFlowPoint(
                    month=month,
                    fpi_net_inr_cr=None if nsdl is None else _round(nsdl.net_flow_inr_cr, 2),
                    amfi_net_inr_cr=None if amfi is None else _round(amfi, 2),
                    fpi_auc_inr_cr=None if nsdl is None else _round(nsdl.aum_inr_cr, 2),
                    amfi_aum_inr_cr=None if amfi_aum is None else _round(amfi_aum, 2),
                    data_status=status,
                )
            )
        return points

    def _window_points(
        self,
        months: Iterable[date],
        fpi: dict[date, float],
        domestic: dict[date, float],
    ) -> list[DivergencePoint]:
        points: list[DivergencePoint] = []
        for month in sorted(set(months))[-DIVERGENCE_WINDOW_MONTHS:]:
            fpi_value = fpi.get(month)
            domestic_value = domestic.get(month)
            if fpi_value is None or domestic_value is None:
                continue
            points.append(
                DivergencePoint(
                    month=month,
                    fpi_net_inr_cr=round(float(fpi_value), 2),
                    domestic_net_inr_cr=round(float(domestic_value), 2),
                )
            )
        return points

    @staticmethod
    def _sector_divergence_headline(fpi_total: float, domestic_total: float) -> str:
        if fpi_total < 0:
            return (
                "Sector FPI sold against market-wide equity demand"
                if domestic_total >= 0
                else "Sector FPI sold as market-wide equity demand fell"
            )
        return (
            "Sector FPI buying alongside market-wide equity demand"
            if domestic_total >= 0
            else "Sector FPI bought while market-wide equity demand fell"
        )

    def divergence_for(
        self, sector: SectorRecord, points: list[SectorFlowPoint]
    ) -> DivergenceCardData | None:
        fpi_by_month = {
            month: self.nsdl_equity[(sector.sector_id, month)].net_flow_inr_cr
            for month in (point.month for point in points)
            if (sector.sector_id, month) in self.nsdl_equity
        }
        monthly = self._window_points(
            (point.month for point in points), fpi_by_month, self.market_domestic_equity
        )
        if not monthly:
            return None
        fpi_total = round(sum(point.fpi_net_inr_cr for point in monthly), 2)
        domestic_total = round(sum(point.domestic_net_inr_cr for point in monthly), 2)
        direction = "outflow" if fpi_total < 0 else "inflow"
        subhead = (
            f"{len(monthly)}-month {sector.canonical_name.lower()} FPI net vs market-wide AMFI "
            "equity MF inflow in INR crore. Domestic is market-wide, not sector-specific."
        )
        if len(subhead) > 200:
            subhead = (
                f"{len(monthly)}-month sector FPI net vs market-wide AMFI equity MF inflow in "
                "INR crore. Domestic is market-wide, not sector-specific."
            )
        return DivergenceCardData(
            schema_version=SCHEMA_VERSION,
            generated_at_utc=self.generated_at,
            sector_id=sector.sector_id,
            sector_name=sector.canonical_name,
            slug=sector.slug,
            as_of_month=monthly[-1].month,
            window_months=len(monthly),
            fpi_net_inr_cr=fpi_total,
            domestic_net_inr_cr=domestic_total,
            # A sector card must never claim that market-wide AMFI demand was
            # absorbed by this sector alone.
            absorption_ratio=None,
            fpi_direction=direction,
            headline=self._sector_divergence_headline(fpi_total, domestic_total),
            subhead=subhead,
            monthly=tuple(monthly),
            source_note=(
                "NSDL FPI equity net for this sector; AMFI domestic equity is market-wide, "
                "not sector-specific."
            ),
            license=LicenseId.UPSTREAM_ATTRIBUTED_NONCOMMERCIAL_RESEARCH,
        )

    def market_divergence(self) -> DivergenceCardData | None:
        """Build the apples-to-apples total-market equity lead card."""
        monthly = self._window_points(
            set(self.market_fpi_equity) | set(self.market_domestic_equity),
            self.market_fpi_equity,
            self.market_domestic_equity,
        )
        if not monthly:
            return None
        fpi_total = round(sum(point.fpi_net_inr_cr for point in monthly), 2)
        domestic_total = round(sum(point.domestic_net_inr_cr for point in monthly), 2)
        direction = "outflow" if fpi_total < 0 else "inflow"
        absorption = (
            round(domestic_total / abs(fpi_total), 4)
            if fpi_total < 0 and domestic_total > 0
            else None
        )
        if fpi_total < 0 and absorption is not None:
            headline = (
                "Market-wide equity demand absorbed all FPI equity selling"
                if absorption >= 1.0
                else (
                    f"Market-wide equity demand offset {absorption * 100:.0f}% "
                    "of FPI equity selling"
                )
            )
        elif fpi_total < 0:
            headline = "FPI equity sold as market-wide equity demand fell"
        elif domestic_total < 0:
            headline = "FPI equity buying while market-wide equity demand fell"
        else:
            headline = "FPI and market-wide equity inflows moved together"
        return DivergenceCardData(
            schema_version=SCHEMA_VERSION,
            generated_at_utc=self.generated_at,
            sector_id=MARKET_EQUITY_SECTOR_ID,
            sector_name=MARKET_EQUITY_NAME,
            slug=MARKET_EQUITY_SLUG,
            as_of_month=monthly[-1].month,
            window_months=len(monthly),
            fpi_net_inr_cr=fpi_total,
            domestic_net_inr_cr=domestic_total,
            absorption_ratio=absorption,
            fpi_direction=direction,
            headline=headline,
            subhead=(
                f"{len(monthly)}-month total NSDL FPI equity net vs AMFI market-wide equity MF "
                "net inflow in INR crore."
            ),
            monthly=tuple(monthly),
            source_note=(
                "Total NSDL FPI equity net sums every published sector equity fact; AMFI equity "
                "MF inflow is market-wide."
            ),
            license=LicenseId.UPSTREAM_ATTRIBUTED_NONCOMMERCIAL_RESEARCH,
        )

    def sector_slice(self, sector: SectorRecord) -> SectorSlice:
        sector_months = sorted(
            {month for (sector_id, month) in self.nsdl if sector_id == sector.sector_id}
            | set(self.market_domestic_equity)
            | {
                point.month
                for point in self.monthly.values()
                if point.hsn_code in set(self.registry.sector_hsns(sector.sector_id))
            }
        )
        if not sector_months:
            sector_months = (
                [self.all_months[-1]] if self.all_months else [_month_start(self.snapshot)]
            )
        timeseries = self._sector_flow_points(sector.sector_id, sector_months)
        latest = timeseries[-1]
        fpi_12m = round(
            sum(
                point.fpi_net_inr_cr or 0.0
                for point in timeseries
                if point.month in set(self.last_12)
            ),
            2,
        )
        amfi_12m = round(
            sum(
                point.amfi_net_inr_cr or 0.0
                for point in timeseries
                if point.month in set(self.last_12)
            ),
            2,
        )
        export_12m = self._sector_trade_totals(sector.sector_id, self.last_12, FlowDirection.EXPORT)
        import_12m = self._sector_trade_totals(sector.sector_id, self.last_12, FlowDirection.IMPORT)
        export_prev = self._sector_trade_totals(
            sector.sector_id, self.previous_12, FlowDirection.EXPORT
        )
        import_prev = self._sector_trade_totals(
            sector.sector_id, self.previous_12, FlowDirection.IMPORT
        )
        sector_hsns = set(self.registry.sector_hsns(sector.sector_id))
        china_import = sum(
            float(row["value_usd_mn"] or 0.0)
            for row in self.trade_rows
            if row["hsn_code"] in sector_hsns
            and row["flow_direction"] == "import"
            and row["partner_iso2"] == "CN"
            and _month_start(row["period_month"]) in set(self.last_12)
        )
        provenance_ids = sorted(
            {
                provenance
                for (sector_id, month), point in self.nsdl.items()
                if sector_id == sector.sector_id and month in set(sector_months)
                for provenance in point.provenance_ids
            }
            | self._market_domestic_provenance_ids(set(sector_months))
            | {
                provenance
                for point in self.monthly.values()
                if point.hsn_code in sector_hsns
                for provenance in point.provenance_ids
            }
        )
        divergence = self.divergence_for(sector, timeseries)
        metrics = SectorMetrics(
            fpi_net_12m_inr_cr=fpi_12m,
            amfi_net_12m_inr_cr=amfi_12m,
            fpi_auc_latest_inr_cr=_round(latest.fpi_auc_inr_cr, 2),
            amfi_aum_latest_inr_cr=_round(latest.amfi_aum_inr_cr, 2),
            trade_export_12m_usd_mn=export_12m,
            trade_import_12m_usd_mn=import_12m,
            yoy_export_pct=_pct_change(export_12m, export_prev),
            yoy_import_pct=_pct_change(import_12m, import_prev),
            china_import_share_pct=(
                round(china_import / import_12m * 100.0, 4) if import_12m else None
            ),
            entity_count=len(self.registry.entities_in_sector(sector.sector_id)),
            hsn_count=len(sector_hsns),
        )
        licenses = [LicenseId.UPSTREAM_ATTRIBUTED_NONCOMMERCIAL_RESEARCH]
        if export_12m or import_12m:
            licenses.append(LicenseId.GODL_INDIA)
        return SectorSlice(
            schema_version=SCHEMA_VERSION,
            generated_at_utc=self.generated_at,
            sector_id=sector.sector_id,
            slug=sector.slug,
            canonical_name=sector.canonical_name,
            description=sector.description,
            parent_sector_id=sector.parent_sector_id,
            as_of_month=latest.month,
            coverage_months=len(timeseries),
            metrics=metrics,
            timeseries=tuple(timeseries),
            top_entities=self._sector_refs(sector),
            divergence=divergence,
            provenance_ids=tuple(provenance_ids),
            licenses=tuple(licenses),
            notes=(
                "FPI flows use NSDL month-end sector snapshots; AMFI domestic equity is "
                "market-wide, not sector-specific.",
                "Divergence cards compare NSDL equity FPI with AMFI market-wide equity; the "
                "sector flow series keeps every reported NSDL instrument.",
                "Trade values aggregate TradeStat world rows without adding partner rows.",
            ),
        )

    def entity_slice(self, entity: EntityRecord) -> EntitySlice:
        mappings: tuple[HsnMapping, ...] = tuple(
            mapping for mapping in self.registry.mappings if mapping.entity_id == entity.entity_id
        )
        hsn_codes = tuple(sorted({mapping.hsn_code for mapping in mappings}))
        exposures = tuple(
            EntityHsnExposure(
                hsn_code=mapping.hsn_code,
                hs_taxonomy=HsTaxonomy(mapping.hs_taxonomy),
                exposure_role=ExposureRole(mapping.exposure_role),
                evidence_url=mapping.evidence_url,
                confidence=mapping.confidence,
            )
            for mapping in mappings
        )
        trade_points: list[EntityTradePoint] = []
        provenance: set[str] = set()
        for month in self.all_months:
            for hsn_code in hsn_codes:
                point = self.monthly.get((month, hsn_code))
                if point is None:
                    continue
                provenance.update(point.provenance_ids)
                if point.export_value_usd_mn == 0 and point.import_value_usd_mn == 0:
                    continue
                trade_points.append(
                    EntityTradePoint(
                        month=month,
                        hsn_code=hsn_code,
                        export_value_usd_mn=_round(point.export_value_usd_mn) or 0.0,
                        import_value_usd_mn=_round(point.import_value_usd_mn) or 0.0,
                        net_balance_usd_mn=_round(
                            point.export_value_usd_mn - point.import_value_usd_mn
                        )
                        or 0.0,
                    )
                )
        return EntitySlice(
            schema_version=SCHEMA_VERSION,
            generated_at_utc=self.generated_at,
            entity_id=entity.entity_id,
            isin=entity.isin,
            legal_name=entity.legal_name,
            display_name=entity.display_name,
            slug=entity.slug,
            sector_ids=entity.sector_ids,
            hsn_codes=hsn_codes,
            listing_status=ListingStatus(entity.listing_status),
            aliases=entity.aliases,
            exposures=exposures,
            trade_timeseries=tuple(trade_points),
            provenance_ids=tuple(sorted(provenance)),
            licenses=(LicenseId.GODL_INDIA,),
            notes=(
                "Registry HSN mappings are human-verified; trade values aggregate TradeStat "
                "world rows without double counting partners.",
            ),
        )

    def _hsn_transitions(self, hsn_code: str) -> tuple[HsnTaxonomyTransition, ...]:
        transitions: list[HsnTaxonomyTransition] = []
        for row in self.registry.concordance:
            if row.from_hsn_code != hsn_code and row.to_hsn_code != hsn_code:
                continue
            predecessors = (
                (row.from_hsn_code,)
                if row.to_hsn_code == hsn_code and row.from_hsn_code != hsn_code
                else ()
            )
            successors = (
                (row.to_hsn_code,) if row.from_hsn_code == hsn_code and row.to_hsn_code else ()
            )
            transitions.append(
                HsnTaxonomyTransition(
                    effective_from=date.fromisoformat(row.effective_from),
                    from_taxonomy=HsTaxonomy(row.from_taxonomy),
                    to_taxonomy=HsTaxonomy(row.to_taxonomy),
                    change_type=concordance_change_type(row),
                    predecessor_codes=predecessors,
                    successor_codes=successors,
                    unit_code_changed=row.unit_code_changed,
                    notes=row.notes,
                )
            )
        unique: dict[tuple[str, str, str, str], HsnTaxonomyTransition] = {}
        for transition in transitions:
            key = (
                transition.effective_from.isoformat(),
                transition.from_taxonomy.value,
                transition.to_taxonomy.value,
                transition.change_type.value,
            )
            unique.setdefault(key, transition)
        return tuple(unique[key] for key in sorted(unique))

    def _hsn_partners(self, hsn_code: str) -> tuple[HsnPartnerRow, ...]:
        wanted = set(self.last_12)
        points = self.hsn_months.get(hsn_code, [])
        latest_unit = points[-1].unit_code if points else None
        grouped: dict[tuple[str, str], dict[str, Any]] = {}
        for row in self.trade_rows:
            if row["hsn_code"] != hsn_code or row["partner_iso2"] in {"WL", "ALL"}:
                continue
            if _month_start(row["period_month"]) not in wanted:
                continue
            if latest_unit is not None and row["unit_code"] != latest_unit:
                continue
            key = (str(row["partner_iso2"]), str(row["flow_direction"]))
            bucket = grouped.setdefault(
                key,
                {"value": 0.0, "quantity": None, "unit": row["unit_code"]},
            )
            bucket["value"] += float(row["value_usd_mn"] or 0.0)
            if row["quantity"] is not None:
                bucket["quantity"] = float(bucket["quantity"] or 0.0) + float(row["quantity"])
            bucket["unit"] = row["unit_code"]
        if not grouped:
            for point in points:
                if point.month not in wanted:
                    continue
                if latest_unit is not None and point.unit_code != latest_unit:
                    continue
                for direction, value, quantity in (
                    ("export", point.export_value_usd_mn, point.export_quantity),
                    ("import", point.import_value_usd_mn, point.import_quantity),
                ):
                    if value == 0:
                        continue
                    bucket = grouped.setdefault(
                        ("WL", direction),
                        {"value": 0.0, "quantity": None, "unit": point.unit_code},
                    )
                    bucket["value"] += value
                    if quantity is not None:
                        bucket["quantity"] = float(bucket["quantity"] or 0.0) + quantity
        totals = {
            direction: sum(
                values["value"] for (partner, flow), values in grouped.items() if flow == direction
            )
            for direction in ("export", "import")
        }
        result: list[HsnPartnerRow] = []
        for (partner, direction), values in sorted(
            grouped.items(), key=lambda item: (item[0][1], -item[1]["value"], item[0][0])
        ):
            direction_total = totals[direction]
            result.append(
                HsnPartnerRow(
                    partner_iso2=partner,
                    flow_direction=FlowDirection(direction),
                    value_usd_mn=round(values["value"], 6),
                    share_pct=(
                        round(values["value"] / direction_total * 100.0, 4)
                        if direction_total
                        else 0.0
                    ),
                    quantity=(
                        None if values["quantity"] is None else round(float(values["quantity"]), 3)
                    ),
                    unit_code=UnitCode(values["unit"]),
                    unit_price_usd=(
                        None
                        if not values["quantity"]
                        else round(values["value"] * 1_000_000.0 / float(values["quantity"]), 6)
                    ),
                )
            )
        return tuple(result)

    def hsn_slice(self, hsn_code: str) -> HsnSlice:
        points = self.hsn_months[hsn_code]
        by_month = {point.month: point for point in points}
        timeseries: list[HsnTradePoint] = []
        for point in points:
            prior_month = date(point.month.year - 1, point.month.month, 1)
            prior = by_month.get(prior_month)
            comparable = (
                prior is not None
                and prior.unit_code == point.unit_code
                and prior.hs_taxonomy == point.hs_taxonomy
            )
            export_quantity = point.export_quantity
            import_quantity = point.import_quantity
            timeseries.append(
                HsnTradePoint(
                    month=point.month,
                    hs_taxonomy=HsTaxonomy(point.hs_taxonomy),
                    export_value_usd_mn=round(point.export_value_usd_mn, 6),
                    import_value_usd_mn=round(point.import_value_usd_mn, 6),
                    export_quantity=(
                        None if export_quantity is None else round(export_quantity, 3)
                    ),
                    import_quantity=(
                        None if import_quantity is None else round(import_quantity, 3)
                    ),
                    unit_code=UnitCode(point.unit_code),
                    export_unit_price_usd=(
                        None
                        if not export_quantity
                        else round(point.export_value_usd_mn * 1_000_000.0 / export_quantity, 6)
                    ),
                    import_unit_price_usd=(
                        None
                        if not import_quantity
                        else round(point.import_value_usd_mn * 1_000_000.0 / import_quantity, 6)
                    ),
                    yoy_export_pct=(
                        _pct_change(point.export_value_usd_mn, prior.export_value_usd_mn)
                        if comparable and prior is not None
                        else None
                    ),
                    yoy_import_pct=(
                        _pct_change(point.import_value_usd_mn, prior.import_value_usd_mn)
                        if comparable and prior is not None
                        else None
                    ),
                    comparable_yoy=comparable,
                )
            )
        latest = points[-1]
        entities = sorted(
            (
                entity
                for entity in self.registry.entities.values()
                if hsn_code
                in {
                    mapping.hsn_code
                    for mapping in self.registry.mappings
                    if mapping.entity_id == entity.entity_id
                }
            ),
            key=lambda entity: (entity.display_name.casefold(), entity.entity_id),
        )
        provenance = sorted({provenance for point in points for provenance in point.provenance_ids})
        return HsnSlice(
            schema_version=SCHEMA_VERSION,
            generated_at_utc=self.generated_at,
            hsn_code=hsn_code,
            hs_taxonomy=HsTaxonomy(latest.hs_taxonomy),
            description=f"ITC-HS commodity code {hsn_code} trade series",
            chapter=hsn_code[:2],
            unit_code=UnitCode(latest.unit_code),
            as_of_month=latest.month,
            coverage_months=len(points),
            timeseries=tuple(timeseries),
            partners_12m=self._hsn_partners(hsn_code),
            top_entities=tuple(self._entity_ref(entity) for entity in entities[:10]),
            taxonomy_transitions=self._hsn_transitions(hsn_code),
            provenance_ids=tuple(provenance),
            licenses=(LicenseId.GODL_INDIA,),
            notes=(
                "Year-on-year comparisons are suppressed when the prior-year unit code or "
                "taxonomy differs.",
            ),
        )

    def search_index(self) -> SearchIndexFile:
        entries: list[SearchIndexEntry] = []
        for sector in self.registry.sectors.values():
            entities = self.registry.entities_in_sector(sector.sector_id)
            entries.append(
                SearchIndexEntry(
                    id=f"sector:{sector.slug}",
                    kind="sector",
                    label=sector.canonical_name,
                    subtitle=f"Sector · {len(entities)} mapped entities",
                    href=f"/sectors/{sector.slug}/",
                    keywords=(
                        "sector",
                        sector.canonical_name.casefold(),
                        *sector.aliases,
                        *self.registry.sector_hsns(sector.sector_id),
                    ),
                    sector_ids=(sector.sector_id,),
                    hsn_code=None,
                    isin=None,
                )
            )
        for entity in self.registry.entities.values():
            entries.append(
                SearchIndexEntry(
                    id=f"entity:{entity.isin}",
                    kind="entity",
                    label=entity.display_name,
                    subtitle=f"Entity · {entity.legal_name}",
                    href=f"/entities/{entity.isin}/",
                    keywords=(
                        entity.display_name.casefold(),
                        entity.legal_name.casefold(),
                        entity.isin,
                        *entity.aliases,
                    ),
                    sector_ids=entity.sector_ids,
                    hsn_code=None,
                    isin=entity.isin,
                )
            )
        for hsn_code in sorted(set(self.hsn_months) & self.mapped_hsn_codes):
            entries.append(
                SearchIndexEntry(
                    id=f"hsn:{hsn_code}",
                    kind="hsn",
                    label=f"HS {hsn_code}",
                    subtitle=f"ITC-HS commodity code {hsn_code}",
                    href=f"/trade/hsn/{hsn_code}/",
                    keywords=("hsn", hsn_code),
                    sector_ids=self.hsn_sectors.get(hsn_code, ()),
                    hsn_code=hsn_code,
                    isin=None,
                )
            )
        entries.sort(key=lambda entry: ({"sector": 0, "entity": 1, "hsn": 2}[entry.kind], entry.id))
        return SearchIndexFile(
            schema_version=SCHEMA_VERSION,
            generated_at_utc=self.generated_at,
            entries=tuple(entries),
        )


def _schema_path(schema_name: str, contracts_dir: Path) -> Path:
    return contracts_dir / _SCHEMA_BY_NAME[schema_name]


def _validate(payload: dict[str, Any], schema_name: str, contracts_dir: Path) -> None:
    try:
        from jsonschema import Draft202012Validator
    except ImportError:  # pragma: no cover - jsonschema is a dev/test dependency
        return
    schema = json.loads(_schema_path(schema_name, contracts_dir).read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(payload), key=lambda error: list(error.path))
    if errors:
        first = errors[0]
        raise PipelineError(
            f"{schema_name} failed schema validation at "
            f"{'/'.join(str(part) for part in first.path) or '<root>'}: {first.message}"
        )


def _write_json_slice(
    path: Path,
    payload: dict[str, Any],
    *,
    schema_name: str,
    contracts_dir: Path,
    limit: int = SLICE_LIMIT_GZIP,
) -> Artifact:
    _validate(payload, schema_name, contracts_dir)
    data = _json_bytes(payload)
    size = gzip_size(data)
    if size > limit:
        raise SliceBudgetError(f"{path.name} is {size} gzip bytes; budget is {limit} bytes")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_bytes(data)
    os.replace(temporary, path)
    return Artifact(path, schema_name, 1)


def write_slices(
    connection: duckdb.DuckDBPyConnection,
    registry: Registry,
    out_dir: Path,
    snapshot: date,
    contracts_dir: Path,
    *,
    sip_available: bool,
) -> list[Artifact]:
    """Compile every consumer slice, validate it, and enforce gzip budgets."""
    builder = SliceBuilder(connection, registry, snapshot, sip_available=sip_available)
    artifacts: list[Artifact] = []
    api = out_dir / "api" / "v1"

    sector_slices: dict[str, SectorSlice] = {}
    for sector in registry.sectors.values():
        slice_value = builder.sector_slice(sector)
        sector_slices[sector.slug] = slice_value
        artifacts.append(
            _write_json_slice(
                api / "sectors" / f"{sector.slug}.json",
                slice_value.model_dump(mode="json", by_alias=True),
                schema_name="SectorSlice",
                contracts_dir=contracts_dir,
            )
        )

    for entity in registry.entities.values():
        slice_value = builder.entity_slice(entity)
        artifacts.append(
            _write_json_slice(
                api / "entities" / f"{entity.isin}.json",
                slice_value.model_dump(mode="json", by_alias=True),
                schema_name="EntitySlice",
                contracts_dir=contracts_dir,
            )
        )

    for hsn_code in sorted(set(builder.hsn_months) & builder.mapped_hsn_codes):
        slice_value = builder.hsn_slice(hsn_code)
        artifacts.append(
            _write_json_slice(
                api / "hsn" / f"{hsn_code}.json",
                slice_value.model_dump(mode="json", by_alias=True),
                schema_name="HsnSlice",
                contracts_dir=contracts_dir,
            )
        )

    cards = [
        sector_slice.divergence
        for sector_slice in sector_slices.values()
        if sector_slice.divergence is not None
    ]
    market_card = builder.market_divergence()
    if market_card is not None:
        cards.append(market_card)
    cards.sort(
        key=lambda card: (
            0 if card.sector_id == MARKET_EQUITY_SECTOR_ID else 1,
            card.slug,
        )
    )
    for card in cards:
        artifacts.append(
            _write_json_slice(
                api / "divergence" / f"{card.slug}.json",
                card.model_dump(mode="json", by_alias=True),
                schema_name="DivergenceCardData",
                contracts_dir=contracts_dir,
            )
        )
    latest_payload = {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": builder.generated_at.isoformat().replace("+00:00", "Z"),
        "as_of_month": (
            max(card.as_of_month for card in cards).isoformat()
            if cards
            else _month_start(snapshot).isoformat()
        ),
        "sip_available": sip_available,
        "domestic_basis": "amfi_market_wide_equity",
        "license": LicenseId.UPSTREAM_ATTRIBUTED_NONCOMMERCIAL_RESEARCH.value,
        "cards": [card.model_dump(mode="json", by_alias=True) for card in cards],
    }
    latest_path = api / "divergences" / "latest.json"
    latest_data = _json_bytes(latest_payload)
    if gzip_size(latest_data) > SLICE_LIMIT_GZIP:
        raise SliceBudgetError(
            f"{latest_path.name} is {gzip_size(latest_data)} gzip bytes; "
            f"budget is {SLICE_LIMIT_GZIP} bytes"
        )
    latest_path.parent.mkdir(parents=True, exist_ok=True)
    latest_path.write_bytes(latest_data)
    artifacts.append(Artifact(latest_path, "DivergenceCardData", len(cards)))

    search = builder.search_index()
    artifacts.append(
        _write_json_slice(
            api / "search-index.json",
            search.model_dump(mode="json", by_alias=True),
            schema_name="SearchIndexFile",
            contracts_dir=contracts_dir,
            limit=SEARCH_INDEX_LIMIT_GZIP,
        )
    )
    return artifacts


# ---------------------------------------------------------------------------
# Manifest
# ---------------------------------------------------------------------------


def _artifact_records(path: Path, connection: duckdb.DuckDBPyConnection) -> int:
    if path.suffix == ".parquet":
        escaped = str(path).replace("'", "''")
        row = connection.execute(
            f"SELECT count(*) FROM read_parquet('{escaped}')"  # noqa: S608
        ).fetchone()
        return int(row[0]) if row is not None else 0
    if path.suffix == ".ndjson":
        return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line)
    if path.suffix == ".json":
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, dict):
            if isinstance(payload.get("entries"), list):
                return len(payload["entries"])
            if isinstance(payload.get("cards"), list):
                return len(payload["cards"])
        return 1
    if path.suffix == ".sqlite":
        database = sqlite3.connect(path)
        try:
            total = 0
            for table in ("fact_trade_hsn", "fact_institutional_flows", "meta_provenance"):
                total += int(
                    database.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]  # noqa: S608
                )
            return total
        finally:
            database.close()
    return 1


def _schema_name_for(path: Path) -> str:
    name = path.name
    if path.suffix == ".parquet":
        if "fact_trade_hsn" in path.parts:
            return "FactTradeHsnParquet"
        if "fact_institutional_flows" in path.parts:
            return "FactInstitutionalFlowParquet"
        return "MetaProvenanceParquet"
    if path.suffix == ".sqlite":
        return "SQLite"
    if path.suffix == ".ndjson":
        return "FactDiff"
    if path.parent.name == "sectors":
        return "SectorSlice"
    if path.parent.name == "entities":
        return "EntitySlice"
    if path.parent.name == "hsn":
        return "HsnSlice"
    if path.parent.name == "divergence":
        return "DivergenceCardData"
    if path.parent.name == "divergences" and name == "latest.json":
        return "DivergenceCardSet"
    if name == "latest.json":
        return "Artifact"
    if name == "search-index.json":
        return "SearchIndexFile"
    if name == "drift_report.json":
        return "DriftReport"
    return "Artifact"


def _release_id(snapshot: date, files: list[ReleaseFile]) -> str:
    digest = hashlib.sha256(
        "|".join(f"{file.path}:{file.sha256}" for file in files).encode("utf-8")
    ).hexdigest()[:8]
    return f"rel-{snapshot.isoformat()}-{digest}"


def write_manifest(
    connection: duckdb.DuckDBPyConnection,
    out_dir: Path,
    snapshot: date,
    checks: tuple[ReconciliationCheck, ...],
    contracts_dir: Path,
) -> ReleaseManifest:
    """Hash every published artifact and write the release manifest."""
    manifest_path = out_dir / "v1" / "releases" / "manifest.json"
    files: list[ReleaseFile] = []
    for root_name in ("v1", "api"):
        root = out_dir / root_name
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            if path == manifest_path:
                continue
            relative = path.relative_to(out_dir).as_posix()
            if relative.startswith("api/v1/"):
                relative = relative[len("api/v1/") :]
            data = path.read_bytes()
            files.append(
                ReleaseFile(
                    path=relative,
                    sha256=_sha256(data),
                    bytes=len(data),
                    gzip_bytes=gzip_size(data),
                    schema_name=_schema_name_for(path),
                    records=_artifact_records(path, connection),
                )
            )

    months = sorted(
        {
            row[0]
            for row in connection.execute(
                """
                SELECT CAST(period_month AS DATE) FROM fact_trade_hsn
                UNION
                SELECT CAST(date_trunc('month', period_end_date) AS DATE)
                FROM fact_institutional_flows
                """
            ).fetchall()
        }
    )
    start_month = months[0] if months else _month_start(snapshot)
    end_month = months[-1] if months else _month_start(snapshot)
    source_ids = [
        str(row[0])
        for row in connection.execute(
            "SELECT DISTINCT source_id FROM fact_institutional_flows ORDER BY source_id"
        ).fetchall()
    ]
    if any(file.schema_name == "FactTradeHsnParquet" for file in files) and (
        "tradestat_meidb" not in source_ids
    ):
        source_ids.append("tradestat_meidb")
    source_ids.sort()

    manifest = ReleaseManifest(
        schema_version=SCHEMA_VERSION,
        release_id=_release_id(snapshot, files),
        snapshot_date=snapshot,
        generated_at_utc=_generated_at(snapshot),
        pipeline_git_sha=_PIPELINE_GIT_SHA,
        api_base_path=API_BASE_PATH,
        coverage=ReleaseCoverage(
            start_month=start_month,
            end_month=end_month,
            month_count=len(months),
            source_ids=tuple(source_ids),
        ),
        files=tuple(files),
        reconciliation=checks,
        licenses=(
            LicenseId.GODL_INDIA,
            LicenseId.UPSTREAM_ATTRIBUTED_NONCOMMERCIAL_RESEARCH,
        ),
        checksum_algorithm="sha256",
        total_gzip_bytes=sum(file.gzip_bytes for file in files),
        notes=(
            "Deterministic build from staged Bronze/Silver inputs.",
            f"Snapshot date {snapshot.isoformat()}; no wall-clock or random identifiers.",
        ),
    )
    payload = manifest.model_dump(mode="json", by_alias=True)
    _validate(payload, "ReleaseManifest", contracts_dir)
    data = _json_bytes(payload)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = manifest_path.with_suffix(".json.tmp")
    temporary.write_bytes(data)
    os.replace(temporary, manifest_path)
    return manifest


def verify_manifest(out_dir: Path) -> list[str]:
    """Return checksum mismatches for the existing manifest."""
    manifest_path = out_dir / "v1" / "releases" / "manifest.json"
    if not manifest_path.is_file():
        return [f"missing manifest: {manifest_path}"]
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    problems: list[str] = []
    latest_path = out_dir / "api" / "v1" / "releases" / "latest.json"
    if not latest_path.is_file():
        problems.append("missing consumer manifest alias: api/v1/releases/latest.json")
    elif latest_path.read_bytes() != manifest_path.read_bytes():
        problems.append("consumer manifest alias does not match v1/releases/manifest.json")
    for record in payload.get("files", []):
        relative = record["path"]
        if relative.startswith("v1/"):
            path = out_dir / relative
        else:
            path = out_dir / "api" / "v1" / relative
        if not path.is_file():
            problems.append(f"missing artifact: {record['path']}")
            continue
        actual = _sha256(path.read_bytes())
        if actual != record["sha256"]:
            problems.append(
                f"checksum mismatch for {record['path']}: {actual} != {record['sha256']}"
            )
    return problems


def check_slice_artifacts(out_dir: Path, contracts_dir: Path) -> list[Artifact]:
    """Re-validate every emitted slice and divergence card after writing."""
    api = out_dir / "api" / "v1"
    if not api.is_dir():
        return []
    for path in sorted(api.rglob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        if path.parent.name == "sectors":
            _validate(payload, "SectorSlice", contracts_dir)
        elif path.parent.name == "entities":
            _validate(payload, "EntitySlice", contracts_dir)
        elif path.parent.name == "hsn":
            _validate(payload, "HsnSlice", contracts_dir)
        elif path.parent.name == "divergence":
            _validate(payload, "DivergenceCardData", contracts_dir)
        elif path.name == "search-index.json":
            _validate(payload, "SearchIndexFile", contracts_dir)
        elif path.name == "latest.json" and path.parent.name == "releases":
            _validate(payload, "ReleaseManifest", contracts_dir)
        elif path.name == "latest.json":
            for card in payload.get("cards", []):
                _validate(card, "DivergenceCardData", contracts_dir)
    return []


def clean_output(out_dir: Path) -> None:
    """Remove only pipeline-owned output trees, never unrelated files."""
    for name in ("v1", "api"):
        target = out_dir / name
        if target.is_dir():
            shutil.rmtree(target)


__all__ = [
    "SEARCH_INDEX_LIMIT_GZIP",
    "SLICE_LIMIT_GZIP",
    "Artifact",
    "SliceBuilder",
    "check_slice_artifacts",
    "clean_output",
    "gzip_size",
    "verify_manifest",
    "write_diff",
    "write_gold_parquet",
    "write_manifest",
    "write_slices",
    "write_sqlite",
]
