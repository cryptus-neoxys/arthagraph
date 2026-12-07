"""Bronze/Silver input discovery and DuckDB view setup.

The pipeline accepts either the frozen golden fixtures or any directory that
contains the same canonical Parquet table names. An optional
``published_grand_totals.parquet`` (or ``.json``/``.ndjson``) file carries the
upstream reconciliation totals that adapters emit next to their facts.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import duckdb

from .registry import AMFI_SECTOR_IDS, Registry


class InputError(RuntimeError):
    """Raised when required Bronze/Silver inputs are missing or malformed."""


@dataclass(frozen=True, slots=True)
class PublishedTotal:
    source_id: str
    period_end_date: date
    key: str
    value: float
    skipped: bool = False
    provenance_id: str | None = None


@dataclass(frozen=True, slots=True)
class InputBundle:
    bronze_dir: Path
    trade_paths: tuple[Path, ...]
    flow_paths: tuple[Path, ...]
    provenance_paths: tuple[Path, ...]
    published_totals: tuple[PublishedTotal, ...]
    raw_label_paths: tuple[Path, ...]


REQUIRED_TABLES = (
    "fact_trade_hsn",
    "fact_institutional_flows",
    "meta_provenance",
)


def _find_paths(root: Path, stem: str) -> tuple[Path, ...]:
    exact = tuple(
        path
        for path in (
            root / f"{stem}.parquet",
            root / "parquet" / f"{stem}.parquet",
        )
        if path.is_file()
    )
    if exact:
        return exact
    flat = tuple(sorted(root.rglob(f"{stem}*.parquet")))
    if flat:
        return flat
    return tuple(sorted(path for path in root.rglob("*.parquet") if stem in path.parts))


def _find_optional(root: Path, stems: tuple[str, ...]) -> tuple[Path, ...]:
    for stem in stems:
        for suffix in (".parquet", ".json", ".ndjson", ".jsonl"):
            path = root / f"{stem}{suffix}"
            if path.is_file():
                return (path,)
        nested = tuple(sorted(root.rglob(f"{stem}*")))
        if nested:
            return nested
    return ()


def discover_inputs(bronze_dir: Path | str, snapshot: date | None = None) -> InputBundle:
    root = Path(bronze_dir)
    if not root.is_dir():
        raise InputError(f"bronze directory not found: {root}")

    trade = _find_paths(root, "fact_trade_hsn")
    flows = _find_paths(root, "fact_institutional_flows")
    provenance = _find_paths(root, "meta_provenance")
    missing = [
        name
        for name, paths in (
            ("fact_trade_hsn", trade),
            ("fact_institutional_flows", flows),
            ("meta_provenance", provenance),
        )
        if not paths
    ]
    if missing:
        raise InputError(f"missing required Parquet tables in {root}: {', '.join(missing)}")

    published = _find_optional(root, ("published_grand_totals",))
    labels = _find_optional(root, ("nsdl_sector_labels", "raw_nsdl_sector_labels"))
    totals = read_published_totals(published[0]) if published else ()
    if snapshot is not None:
        totals = tuple(total for total in totals if total.period_end_date <= snapshot)
    return InputBundle(
        bronze_dir=root,
        trade_paths=trade,
        flow_paths=flows,
        provenance_paths=provenance,
        published_totals=totals,
        raw_label_paths=labels,
    )


def _read_json_rows(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8")
    if path.suffix in {".ndjson", ".jsonl"}:
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    payload = json.loads(text)
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        if "totals" in payload and isinstance(payload["totals"], list):
            return [row for row in payload["totals"] if isinstance(row, dict)]
        rows: list[dict[str, Any]] = []
        for key, value in payload.items():
            if isinstance(value, dict):
                rows.append({"key": key, **value})
            else:
                rows.append({"key": key, "value": value})
        return rows
    raise InputError(f"unsupported published totals payload in {path}")


def _as_date(value: Any) -> date:
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if len(text) >= 10:
        text = text[:10]
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise InputError(f"invalid published-total period {value!r}") from exc


def _row_period(row: dict[str, Any]) -> date:
    for key in ("period_end_date", "period", "period_month", "date", "month"):
        if key in row and row[key] not in (None, ""):
            return _as_date(row[key])
    raise InputError(f"published total row has no period: {row!r}")


def _row_source(row: dict[str, Any]) -> str:
    for key in ("source_id", "source"):
        if row.get(key):
            return str(row[key])
    key_text = str(row.get("key", ""))
    if key_text.startswith("import:fpi_"):
        return "nsdl_fpi_sectoral"
    if key_text.startswith("export:amfi_"):
        return "amfi_monthly"
    if key_text.startswith(("export:all:", "import:all:")):
        return "tradestat_meidb"
    raise InputError(f"published total row has no source: {row!r}")


def _row_key(row: dict[str, Any]) -> str:
    for key in ("key", "metric_key", "metric"):
        if row.get(key):
            return str(row[key])
    raise InputError(f"published total row has no key: {row!r}")


def _row_value(row: dict[str, Any], key: str) -> float:
    for candidate in ("value", "value_inr_cr", "value_usd_mn", "quantity"):
        if candidate in row and row[candidate] not in (None, ""):
            return float(row[candidate])
    raise InputError(f"published total row has no value: {row!r}")


def _normalise_rows(rows: list[dict[str, Any]]) -> tuple[PublishedTotal, ...]:
    totals: list[PublishedTotal] = []
    for row in rows:
        key = _row_key(row)
        skipped = bool(row.get("skipped", False)) or "skip" in str(row.get("scope", "")).casefold()
        totals.append(
            PublishedTotal(
                source_id=_row_source(row),
                period_end_date=_row_period(row),
                key=key,
                value=_row_value(row, key),
                skipped=skipped,
                provenance_id=str(row["provenance_id"]) if row.get("provenance_id") else None,
            )
        )
    totals.sort(key=lambda item: (item.source_id, item.period_end_date, item.key))
    return tuple(totals)


def read_published_totals(path: Path) -> tuple[PublishedTotal, ...]:
    if path.suffix == ".parquet":
        connection = duckdb.connect()
        try:
            escaped = str(path).replace("'", "''")
            cursor = connection.execute(f"SELECT * FROM read_parquet('{escaped}')")  # noqa: S608
            columns = [description[0] for description in cursor.description or ()]
            rows = [dict(zip(columns, values, strict=True)) for values in cursor.fetchall()]
        finally:
            connection.close()
        return _normalise_rows(rows)
    return _normalise_rows(_read_json_rows(path))


def _parquet_list(paths: tuple[Path, ...]) -> str:
    return "[" + ", ".join("'" + str(path).replace("'", "''") + "'" for path in paths) + "]"


def prepare_connection(bundle: InputBundle, snapshot: date) -> duckdb.DuckDBPyConnection:
    """Create raw views filtered to the snapshot and optional side tables."""
    connection = duckdb.connect()
    connection.execute("SET threads = 1")
    connection.execute("SET preserve_insertion_order = true")

    trade_sql = (
        "CREATE VIEW raw_trade AS SELECT * FROM read_parquet("  # noqa: S608
        f"{_parquet_list(bundle.trade_paths)}, union_by_name = true) "
        "WHERE period_month <= date_trunc('month', DATE '" + snapshot.isoformat() + "')"
    )
    flow_sql = (
        "CREATE VIEW raw_flows AS SELECT * FROM read_parquet("  # noqa: S608
        f"{_parquet_list(bundle.flow_paths)}, union_by_name = true) "
        "WHERE period_end_date <= DATE '" + snapshot.isoformat() + "'"
    )
    provenance_sql = (
        "CREATE VIEW raw_provenance AS SELECT * FROM read_parquet("  # noqa: S608
        f"{_parquet_list(bundle.provenance_paths)}, union_by_name = true)"
    )
    connection.execute(trade_sql)
    connection.execute(flow_sql)
    connection.execute(provenance_sql)
    connection.execute("CREATE VIEW fact_trade_hsn AS SELECT * FROM raw_trade")
    connection.execute("CREATE VIEW fact_institutional_flows AS SELECT * FROM raw_flows")
    connection.execute("CREATE VIEW meta_provenance AS SELECT * FROM raw_provenance")

    if bundle.raw_label_paths:
        labels_sql = (
            "CREATE VIEW raw_nsdl_labels AS SELECT * FROM read_parquet("  # noqa: S608
            f"{_parquet_list(bundle.raw_label_paths)}, union_by_name = true)"
        )
        connection.execute(labels_sql)
    return connection


def create_trade_effective_view(connection: duckdb.DuckDBPyConnection) -> None:
    """Collapse TradeStat world rows without double counting partners.

    A single key may publish ``WL`` (world), ``ALL``, or only partner rows.
    ``WL`` wins, then ``ALL``, then the partner rows. The resulting view still
    carries every partner when no world aggregate exists, so sums stay correct.
    """
    connection.execute(
        """
        CREATE OR REPLACE TEMP VIEW trade_effective AS
        WITH ranked AS (
            SELECT *,
                   CASE partner_iso2
                       WHEN 'WL' THEN 0
                       WHEN 'ALL' THEN 1
                       ELSE 2
                   END AS _scope_rank
            FROM raw_trade
        ),
        winners AS (
            SELECT period_month, flow_direction, hs_taxonomy, hsn_code,
                   min(_scope_rank) AS _scope_rank
            FROM ranked
            GROUP BY 1, 2, 3, 4
        )
        SELECT r.* EXCLUDE (_scope_rank)
        FROM ranked AS r
        JOIN winners AS w
          USING (period_month, flow_direction, hs_taxonomy, hsn_code, _scope_rank)
        """
    )


def amfi_published_available(totals: tuple[PublishedTotal, ...]) -> bool:
    return any(total.source_id == "amfi_monthly" for total in totals)


def registry_amfi_sector_ids() -> frozenset[str]:
    return AMFI_SECTOR_IDS


def ensure_registry_sources(registry: Registry) -> None:
    """Fail early when the registry has no canonical sectors."""
    if not registry.sectors:
        raise InputError("registry has no sectors")
