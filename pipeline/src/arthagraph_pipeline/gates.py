"""Four loud-fail gates over the staged Silver tables.

Gate results are structured. The build writes ``drift_report.json`` even when a
gate fails, then stops before publishing Gold or consumer slices.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path
from typing import Any, Literal

import duckdb
from arthagraph_contracts.api_models import ReconciliationCheck
from arthagraph_contracts.models import (
    DGCA_PORTAL_PATTERN,
    DGCA_PROVENANCE_PATTERN,
    FACT_INSTITUTIONAL_FLOWS_TABLE,
    FACT_TRADE_HSN_TABLE,
    META_PROVENANCE_TABLE,
    SCHEMA_VERSION,
    TableSpec,
)

from config.platform import GUARDRAILS

from .errors import GateFailure
from .inputs import PublishedTotal, create_trade_effective_view
from .registry import AMFI_BUCKETS, AMFI_SECTOR_IDS, Registry

TOLERANCE = GUARDRAILS.reconciliation_tolerance
AMFI_ROUNDING_FLOOR_INR_CR = 1.0
NSDL_ROUNDING_FLOOR_INR_CR = 1.0
TRADE_ROUNDING_FLOOR_USD_MN = 0.01

GATE_SCHEMA = "schema_contract"
GATE_RECONCILIATION = "reconciliation_sum"
GATE_TAXONOMY = "taxonomy_continuity"
GATE_UNIT_PRICE = "unit_price_integrity"

_NSDL_KEY_RE = re.compile(
    r"^import:fpi_(?P<klass>equity|debt|hybrid|reported)_"
    r"(?P<measure>net_flow|auc)_(?P<period>\d{4}_\d{2}_\d{2}):value_inr_cr$"
)
_TRADE_KEY_RE = re.compile(
    r"^(?P<flow>export|import):(?P<scope>all|hsn_\d{8}):"
    r"(?P<metric>value_usd_mn|value_inr_cr|quantity)$"
)
_AMFI_KEY_RE = re.compile(r"^export:amfi_(?P<label>[a-z0-9_]+):value_inr_cr$")
_INVALID_YOY_COLUMN_RE = re.compile(r"(yoy|unit_price_change)", re.IGNORECASE)

_TYPE_ALIASES = {
    "TIMESTAMP WITH TIME ZONE": "TIMESTAMPTZ",
    "TIMESTAMP WITHOUT TIME ZONE": "TIMESTAMP",
    "DOUBLE PRECISION": "DOUBLE",
}


@dataclass(frozen=True, slots=True)
class GateIssue:
    gate: str
    code: str
    message: str
    severity: Literal["fail", "warn"] = "fail"
    context: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "gate": self.gate,
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "context": self.context,
        }


@dataclass(frozen=True, slots=True)
class GateReport:
    issues: tuple[GateIssue, ...]
    reconciliation: tuple[ReconciliationCheck, ...]
    drift_report: dict[str, Any]

    @property
    def failures(self) -> tuple[GateIssue, ...]:
        return tuple(issue for issue in self.issues if issue.severity == "fail")

    @property
    def ok(self) -> bool:
        return not self.failures


def _normalise_type(value: str) -> str:
    upper = " ".join(value.upper().split())
    return _TYPE_ALIASES.get(upper, upper)


def _rows(
    connection: duckdb.DuckDBPyConnection, sql: str, params: list[Any] | None = None
) -> list[tuple[Any, ...]]:
    return connection.execute(sql, params or []).fetchall()


def _scalar(
    connection: duckdb.DuckDBPyConnection, sql: str, params: list[Any] | None = None
) -> Any:
    row = connection.execute(sql, params or []).fetchone()
    return None if row is None else row[0]


def _generated_at(snapshot: date) -> str:
    return datetime.combine(snapshot, time.min).isoformat(timespec="seconds") + "Z"


def _table_specs() -> tuple[tuple[str, TableSpec], ...]:
    return (
        ("fact_trade_hsn", FACT_TRADE_HSN_TABLE),
        ("fact_institutional_flows", FACT_INSTITUTIONAL_FLOWS_TABLE),
        ("meta_provenance", META_PROVENANCE_TABLE),
    )


def check_schema_contract(connection: duckdb.DuckDBPyConnection) -> list[GateIssue]:
    """Strict columns/types, non-null primary keys, and non-negative measures."""
    issues: list[GateIssue] = []
    for table, spec in _table_specs():
        try:
            description = connection.execute(
                f"DESCRIBE SELECT * FROM {table}"  # noqa: S608
            ).fetchall()
        except duckdb.Error as exc:  # pragma: no cover - defensive
            issues.append(GateIssue(GATE_SCHEMA, "TABLE_MISSING", f"{table} is unavailable: {exc}"))
            continue
        observed = [(str(row[0]), _normalise_type(str(row[1]))) for row in description]
        expected = [(column.name, column.duckdb_type.upper()) for column in spec.columns]
        if observed != expected:
            issues.append(
                GateIssue(
                    GATE_SCHEMA,
                    "COLUMN_CONTRACT_MISMATCH",
                    f"{table} columns do not match the frozen TableSpec",
                    context={
                        "observed": [name for name, _ in observed],
                        "expected": [name for name, _ in expected],
                        "observed_types": dict(observed),
                        "expected_types": dict(expected),
                    },
                )
            )

        key_columns = ", ".join(f'"{name}"' for name in spec.primary_key)
        duplicate_count = _scalar(
            connection,
            f"SELECT count(*) FROM (SELECT {key_columns} FROM {table} "  # noqa: S608
            f"GROUP BY {key_columns} HAVING count(*) > 1)",
        )
        if duplicate_count:
            issues.append(
                GateIssue(
                    GATE_SCHEMA,
                    "DUPLICATE_PRIMARY_KEY",
                    f"{table} has {duplicate_count} duplicate primary keys",
                    context={"primary_key": list(spec.primary_key)},
                )
            )
        null_predicate = " OR ".join(f'"{name}" IS NULL' for name in spec.primary_key)
        null_count = _scalar(
            connection,
            f"SELECT count(*) FROM {table} WHERE {null_predicate}",  # noqa: S608
        )
        if null_count:
            issues.append(
                GateIssue(
                    GATE_SCHEMA,
                    "NULL_PRIMARY_KEY",
                    f"{table} has {null_count} rows with a null primary key",
                    context={"primary_key": list(spec.primary_key)},
                )
            )

        non_negative = [
            column.name
            for column in spec.columns
            if column.name in {"quantity", "auc_or_aum_inr_cr", "value_usd_mn", "value_inr_cr"}
        ]
        for column in non_negative:
            bad = _scalar(
                connection,
                f'SELECT count(*) FROM {table} WHERE "{column}" < 0',  # noqa: S608
            )
            if bad:
                issues.append(
                    GateIssue(
                        GATE_SCHEMA,
                        "NEGATIVE_MEASURE",
                        f"{table}.{column} has {bad} negative values",
                        context={"column": column},
                    )
                )

    issues.extend(_schema_domain_issues(connection))
    return issues


def _schema_domain_issues(connection: duckdb.DuckDBPyConnection) -> list[GateIssue]:
    issues: list[GateIssue] = []
    trade_predicates = (
        ("HSN_CODE_PATTERN", "NOT regexp_matches(hsn_code, '^\\d{8}$')"),
        ("PARTNER_ISO2_PATTERN", "NOT regexp_matches(partner_iso2, '^[A-Z]{2}$')"),
        ("FLOW_DIRECTION_DOMAIN", "flow_direction NOT IN ('export', 'import')"),
        (
            "TAXONOMY_DOMAIN",
            "hs_taxonomy NOT IN ('itc_hs_2017', 'itc_hs_2022', 'itc_hs_2026')",
        ),
        (
            "UNIT_CODE_DOMAIN",
            "unit_code NOT IN ('KGM', 'NOS', 'LTR', 'MTR', 'SQM', 'GRM', 'TNE', "
            "'DOZ', 'SET', 'UNT', 'MLT')",
        ),
        ("DATA_STATUS_DOMAIN", "data_status NOT IN ('final', 'provisional', 'revised')"),
        ("PERIOD_NOT_MONTH_START", "period_month <> date_trunc('month', period_month)"),
        ("INDIA_TOTAL_IN_FACTS", "partner_iso2 = 'IN'"),
        (
            "TAXONOMY_AFTER_2026",
            "period_month >= DATE '2026-04-01' AND hs_taxonomy <> 'itc_hs_2026'",
        ),
        (
            "TAXONOMY_BEFORE_2026",
            "period_month < DATE '2026-04-01' AND hs_taxonomy = 'itc_hs_2026'",
        ),
        (
            "IMPLIED_PRICE_WITHOUT_QUANTITY",
            "(quantity IS NULL OR quantity <= 0) AND implied_unit_price_usd IS NOT NULL",
        ),
        (
            "NON_FINITE_TRADE_VALUE",
            "isnan(value_usd_mn) OR isinf(value_usd_mn) "
            "OR isnan(value_inr_cr) OR isinf(value_inr_cr)",
        ),
    )
    flow_predicates = (
        (
            "SECTOR_ID_PATTERN",
            "NOT regexp_matches(canonical_sector_id, '^sec:[a-z0-9]+(?:-[a-z0-9]+)*$')",
        ),
        (
            "FLOW_INSTRUMENT_DOMAIN",
            "instrument_class NOT IN ('equity', 'debt', 'hybrid', 'money_market')",
        ),
        (
            "FLOW_CADENCE_DOMAIN",
            "cadence NOT IN ('daily', 'weekly', 'fortnightly', 'monthly', 'quarterly', 'annual')",
        ),
        ("FLOW_DATA_STATUS_DOMAIN", "data_status NOT IN ('final', 'provisional', 'revised')"),
        (
            "FLOW_PERIOD_NOT_MONTH_END",
            "cadence = 'monthly' AND period_end_date <> last_day(period_end_date)",
        ),
        ("NON_FINITE_NET_FLOW", "isnan(net_flow_inr_cr) OR isinf(net_flow_inr_cr)"),
    )
    provenance_predicates = (
        (
            "PROVENANCE_ID_PATTERN",
            "NOT regexp_matches(provenance_id, '^prov:[A-Za-z0-9][A-Za-z0-9._:-]*$')",
        ),
        (
            "LICENSE_DOMAIN",
            "license_spdx_or_id NOT IN ('DGCA-Website-Attributed-Reuse', 'GODL-India', "
            "'Upstream-Attributed-NonCommercial-Research')",
        ),
        (
            "DGCA_LICENSE_SOURCE_MISMATCH",
            "license_spdx_or_id = 'DGCA-Website-Attributed-Reuse' AND ("
            f"NOT regexp_matches(provenance_id, '{DGCA_PROVENANCE_PATTERN}') OR "
            f"NOT regexp_matches(source_portal, '{DGCA_PORTAL_PATTERN}'))",
        ),
        (
            "CONFIDENCE_DOMAIN",
            "confidence_flag NOT IN ('reconciled', 'high', 'medium', 'low')",
        ),
        ("RAW_SHA256_PATTERN", "NOT regexp_matches(raw_payload_sha256, '^[a-f0-9]{64}$')"),
        ("PARSER_GIT_SHA_PATTERN", "NOT regexp_matches(parser_git_sha, '^[a-f0-9]{40}$')"),
        (
            "PARSER_VERSION_PATTERN",
            "NOT regexp_matches(parser_version, '^\\d+\\.\\d+\\.\\d+$')",
        ),
        ("SOURCE_PORTAL_NOT_HTTPS", "source_portal NOT LIKE 'https://%'"),
    )
    for table, predicates in (
        ("fact_trade_hsn", trade_predicates),
        ("fact_institutional_flows", flow_predicates),
        ("meta_provenance", provenance_predicates),
    ):
        for code, predicate in predicates:
            try:
                count = _scalar(
                    connection,
                    f"SELECT count(*) FROM {table} WHERE {predicate}",  # noqa: S608
                )
            except duckdb.Error as exc:
                issues.append(GateIssue(GATE_SCHEMA, "DOMAIN_CHECK_ERROR", f"{table}: {exc}"))
                continue
            if count:
                issues.append(
                    GateIssue(
                        GATE_SCHEMA,
                        code,
                        f"{table} has {count} rows violating {code}",
                        context={"predicate": predicate},
                    )
                )
    return issues


# ---------------------------------------------------------------------------
# Reconciliation
# ---------------------------------------------------------------------------


def _trade_totals(connection: duckdb.DuckDBPyConnection) -> dict[tuple[str, str], float]:
    create_trade_effective_view(connection)
    rows = _rows(
        connection,
        """
        SELECT flow_direction, 'value_usd_mn', sum(value_usd_mn)
        FROM trade_effective GROUP BY 1
        UNION ALL
        SELECT flow_direction, 'value_inr_cr', sum(value_inr_cr)
        FROM trade_effective GROUP BY 1
        UNION ALL
        SELECT flow_direction, 'quantity', sum(quantity)
        FROM trade_effective GROUP BY 1
        """,
    )
    return {(str(flow), str(metric)): float(value or 0.0) for flow, metric, value in rows}


def _trade_hsn_totals(
    connection: duckdb.DuckDBPyConnection, hsn_code: str
) -> dict[tuple[str, str], float]:
    create_trade_effective_view(connection)
    rows = _rows(
        connection,
        """
        SELECT flow_direction, 'value_usd_mn', sum(value_usd_mn)
        FROM trade_effective WHERE hsn_code = ? GROUP BY 1
        UNION ALL
        SELECT flow_direction, 'value_inr_cr', sum(value_inr_cr)
        FROM trade_effective WHERE hsn_code = ? GROUP BY 1
        UNION ALL
        SELECT flow_direction, 'quantity', sum(quantity)
        FROM trade_effective WHERE hsn_code = ? GROUP BY 1
        """,
        [hsn_code, hsn_code, hsn_code],
    )
    return {(str(flow), str(metric)): float(value or 0.0) for flow, metric, value in rows}


def _flow_totals(connection: duckdb.DuckDBPyConnection) -> dict[tuple[str, date, str, str], float]:
    rows = _rows(
        connection,
        """
        SELECT source_id, period_end_date, instrument_class, 'net_flow', sum(net_flow_inr_cr)
        FROM fact_institutional_flows GROUP BY 1, 2, 3
        UNION ALL
        SELECT source_id, period_end_date, instrument_class, 'auc',
               sum(coalesce(auc_or_aum_inr_cr, 0.0))
        FROM fact_institutional_flows GROUP BY 1, 2, 3
        """,
    )
    return {
        (str(source), period, str(instrument), str(measure)): float(value or 0.0)
        for source, period, instrument, measure, value in rows
    }


def _flow_row_counts(
    connection: duckdb.DuckDBPyConnection,
) -> dict[tuple[str, date, str, str], int]:
    """Count the sector rows behind each flow total for rounding envelopes."""
    rows = _rows(
        connection,
        """
        SELECT source_id, period_end_date, instrument_class, 'net_flow',
               count(net_flow_inr_cr)
        FROM fact_institutional_flows GROUP BY 1, 2, 3
        UNION ALL
        SELECT source_id, period_end_date, instrument_class, 'auc',
               count(auc_or_aum_inr_cr)
        FROM fact_institutional_flows GROUP BY 1, 2, 3
        """,
    )
    return {
        (str(source), period, str(instrument), str(measure)): int(value or 0)
        for source, period, instrument, measure, value in rows
    }


def _period_from_key_yyyymmdd(text: str) -> date:
    return date(int(text[:4]), int(text[5:7]), int(text[8:10]))


def _amfi_computed(connection: duckdb.DuckDBPyConnection, period: date, label: str) -> float | None:
    """Return the AMFI fact total for a grand-total or bucket label."""
    if label in {
        "fund_of_funds_domestic_net_inflow",
        "fund_of_funds_domestic_aum",
        "sip_contribution",
    }:
        return None
    if "overseas" in label or "skipped" in label:
        return None
    measure = "aum" if label.endswith("_aum") else "net_flow"
    column = "auc_or_aum_inr_cr" if measure == "aum" else "net_flow_inr_cr"
    bucket = next(
        (candidate for candidate in AMFI_BUCKETS if label.startswith(f"{candidate}_")),
        None,
    )
    where = ""
    if bucket is not None:
        where = "AND canonical_sector_id = ?"
    query = (
        f"SELECT COALESCE(SUM({column}), 0.0) "  # noqa: S608
        "FROM fact_institutional_flows "
        "WHERE source_id = 'amfi_monthly' AND period_end_date = ? "
        f"{where}"
    )
    params: list[Any] = [period]
    if bucket is not None:
        params.append(f"sec:amfi-{bucket}")
    row = connection.execute(query, params).fetchone()
    return float(row[0]) if row is not None else 0.0


def _published_index(
    totals: tuple[PublishedTotal, ...],
) -> tuple[dict[tuple[str, str, date | None], float], list[PublishedTotal]]:
    indexed: dict[tuple[str, str, date | None], float] = {}
    unknown: list[PublishedTotal] = []
    for total in totals:
        if not any(
            pattern.match(total.key) for pattern in (_NSDL_KEY_RE, _TRADE_KEY_RE, _AMFI_KEY_RE)
        ):
            unknown.append(total)
            continue
        indexed[(total.source_id, total.key, total.period_end_date)] = total.value
    return indexed, unknown


def _reconciliation_tolerance(
    published: float,
    *,
    floor: float,
    row_count: int | None = None,
) -> float:
    """Return the allowed absolute delta for one published total.

    Non-integer sources keep the relative tolerance plus their rounding floor.
    Integer-rounded NSDL totals use the exact worst-case envelope: each of the
    ``row_count`` sector rows and the published total can be off by at most 0.5.
    """
    relative = TOLERANCE * abs(published)
    if row_count is not None:
        return max(relative, 0.5 * (row_count + 1))
    return max(relative, floor)


def _reconciliation_check(
    *,
    dataset: str,
    published: float,
    computed: float,
    floor: float,
    period: date | None = None,
    derived: bool = False,
    note: str | None = None,
    row_count: int | None = None,
) -> tuple[ReconciliationCheck, bool]:
    delta = abs(computed - published)
    tolerance = _reconciliation_tolerance(published, floor=floor, row_count=row_count)
    delta_pct = (delta / abs(published) * 100.0) if published else (0.0 if computed == 0 else 100.0)
    status: Literal["pass", "warn", "fail"] = "pass" if delta <= tolerance else "fail"
    check = ReconciliationCheck(
        dataset=dataset,
        published_total_usd_mn=published,
        computed_total_usd_mn=computed,
        delta_pct=delta_pct,
        status=status,
    )
    return check, status == "pass"


def check_reconciliation_sum(
    connection: duckdb.DuckDBPyConnection,
    published_totals: tuple[PublishedTotal, ...] = (),
    snapshot: date | None = None,
) -> tuple[list[GateIssue], list[ReconciliationCheck]]:
    """Reconcile TradeStat, NSDL, and AMFI against published totals."""
    issues: list[GateIssue] = []
    checks: list[ReconciliationCheck] = []
    _, unknown = _published_index(published_totals)
    for total in unknown:
        issues.append(
            GateIssue(
                GATE_RECONCILIATION,
                "UNSUPPORTED_TOTAL_KEY",
                f"published total key does not match a known adapter grammar: {total.key}",
                severity="warn",
                context={"source_id": total.source_id, "key": total.key},
            )
        )

    trade_totals = _trade_totals(connection)
    trade_published: dict[str, float] = {}
    trade_hsn_published: dict[tuple[str, str, str], float] = {}
    for total in published_totals:
        if snapshot is not None and total.period_end_date > snapshot:
            continue
        match = _TRADE_KEY_RE.fullmatch(total.key)
        if match is None:
            continue
        direction = match.group("flow")
        metric = match.group("metric")
        scope = match.group("scope")
        if scope == "all":
            key = f"{direction}:all:{metric}"
            trade_published[key] = trade_published.get(key, 0.0) + total.value
        else:
            hsn = scope.removeprefix("hsn_")
            trade_hsn_published[(direction, hsn, metric)] = (
                trade_hsn_published.get((direction, hsn, metric), 0.0) + total.value
            )

    for direction in ("export", "import"):
        for metric in ("value_usd_mn", "value_inr_cr", "quantity"):
            key = f"{direction}:all:{metric}"
            computed = trade_totals.get((direction, metric), 0.0)
            published = trade_published.get(key)
            derived = published is None
            if published is None:
                published = computed
            check, passed = _reconciliation_check(
                dataset=f"tradestat_{direction}",
                published=published,
                computed=computed,
                floor=TRADE_ROUNDING_FLOOR_USD_MN if metric == "quantity" else 0.0,
            )
            if metric == "value_usd_mn":
                checks.append(check)
            if not passed:
                issues.append(
                    GateIssue(
                        GATE_RECONCILIATION,
                        "TRADESTAT_TOTAL_MISMATCH",
                        f"{key} differs from the published total",
                        context={
                            "published": published,
                            "computed": computed,
                            "delta_pct": check.delta_pct,
                            "derived": derived,
                        },
                    )
                )

    for (direction, hsn, metric), published in sorted(trade_hsn_published.items()):
        computed = _trade_hsn_totals(connection, hsn).get((direction, metric), 0.0)
        check, passed = _reconciliation_check(
            dataset=f"tradestat_{direction}_{hsn}_{metric}",
            published=published,
            computed=computed,
            floor=TRADE_ROUNDING_FLOOR_USD_MN if metric == "quantity" else 0.0,
        )
        if not passed:
            issues.append(
                GateIssue(
                    GATE_RECONCILIATION,
                    "TRADESTAT_HSN_TOTAL_MISMATCH",
                    f"{direction} {hsn} {metric} differs from the computed HSN total",
                    context={
                        "published": published,
                        "computed": computed,
                        "delta_pct": check.delta_pct,
                    },
                )
            )

    flow_totals = _flow_totals(connection)
    flow_row_counts = _flow_row_counts(connection)
    nsdl_published_net = 0.0
    nsdl_published_auc = 0.0
    nsdl_computed_net = 0.0
    nsdl_computed_auc = 0.0
    nsdl_net_rows = 0
    nsdl_auc_rows = 0
    nsdl_seen = False
    amfi_grand_published_net = 0.0
    amfi_grand_published_aum = 0.0
    amfi_computed_net = 0.0
    amfi_computed_aum = 0.0
    amfi_seen = False
    overseas_net: dict[date, float] = {}
    overseas_aum: dict[date, float] = {}

    for total in published_totals:
        if snapshot is not None and total.period_end_date > snapshot:
            continue
        nsdl_match = _NSDL_KEY_RE.fullmatch(total.key)
        if nsdl_match is not None:
            klass = nsdl_match.group("klass")
            if klass == "reported":
                continue
            key_period = _period_from_key_yyyymmdd(nsdl_match.group("period"))
            measure = nsdl_match.group("measure")
            computed = flow_totals.get((total.source_id, key_period, klass, measure), 0.0)
            row_count = flow_row_counts.get((total.source_id, key_period, klass, measure), 0)
            check, passed = _reconciliation_check(
                dataset=f"nsdl_fpi_{klass}_{measure}",
                published=total.value,
                computed=computed,
                floor=NSDL_ROUNDING_FLOOR_INR_CR,
                period=key_period,
                row_count=row_count,
            )
            checks.append(check)
            nsdl_seen = True
            if measure == "net_flow":
                nsdl_published_net += total.value
                nsdl_computed_net += computed
                nsdl_net_rows += row_count
            else:
                nsdl_published_auc += total.value
                nsdl_computed_auc += computed
                nsdl_auc_rows += row_count
            abs_delta = abs(computed - total.value)
            abs_tol = _reconciliation_tolerance(
                total.value,
                floor=NSDL_ROUNDING_FLOOR_INR_CR,
                row_count=row_count,
            )
            context = {
                "published": total.value,
                "computed": computed,
                "abs_delta": abs_delta,
                "row_count": row_count,
                "abs_tol": abs_tol,
                "delta_pct": check.delta_pct,
                "period": key_period.isoformat(),
            }
            if not passed:
                issues.append(
                    GateIssue(
                        GATE_RECONCILIATION,
                        "NSDL_TOTAL_MISMATCH",
                        f"{total.key} differs from the computed class total",
                        context=context,
                    )
                )
            elif abs_delta > 0 and abs_delta <= 0.5 * (row_count + 1):
                issues.append(
                    GateIssue(
                        GATE_RECONCILIATION,
                        "NSDL_TOTAL_ROUNDING",
                        f"{total.key} is within the NSDL integer-rounding envelope",
                        severity="warn",
                        context=context,
                    )
                )
            continue

        amfi_match = _AMFI_KEY_RE.fullmatch(total.key)
        if amfi_match is not None:
            label = amfi_match.group("label")
            if label == "sip_contribution" or label.startswith("fund_of_funds_domestic_"):
                # SIP is optional and usually absent; domestic FoF is already
                # included in the underlying scheme rows.
                continue
            if "overseas" in label or "skipped" in label:
                if label.endswith("_aum"):
                    overseas_aum[total.period_end_date] = (
                        overseas_aum.get(total.period_end_date, 0.0) + total.value
                    )
                else:
                    overseas_net[total.period_end_date] = (
                        overseas_net.get(total.period_end_date, 0.0) + total.value
                    )
                continue
            metric = "aum" if label.endswith("_aum") else "net_flow"
            bucket = next(
                (candidate for candidate in AMFI_BUCKETS if label.startswith(f"{candidate}_")),
                None,
            )
            computed = _amfi_computed(connection, total.period_end_date, label)
            if computed is None:
                continue
            base_computed = computed
            if label.startswith("grand_total_"):
                if metric == "net_flow":
                    computed += overseas_net.get(total.period_end_date, 0.0)
                    amfi_grand_published_net += total.value
                    amfi_computed_net += base_computed
                else:
                    computed += overseas_aum.get(total.period_end_date, 0.0)
                    amfi_grand_published_aum += total.value
                    amfi_computed_aum += base_computed
                amfi_seen = True
            check, passed = _reconciliation_check(
                dataset=f"amfi_monthly_{label}",
                published=total.value,
                computed=computed,
                floor=AMFI_ROUNDING_FLOOR_INR_CR,
                period=total.period_end_date,
            )
            checks.append(check)
            if not passed:
                issues.append(
                    GateIssue(
                        GATE_RECONCILIATION,
                        "AMFI_TOTAL_MISMATCH",
                        f"{total.key} differs from the computed AMFI total",
                        context={
                            "published": total.value,
                            "computed": computed,
                            "delta_pct": check.delta_pct,
                            "period": total.period_end_date.isoformat(),
                            "bucket": bucket,
                        },
                    )
                )

    total_overseas_net = sum(overseas_net.values())
    total_overseas_aum = sum(overseas_aum.values())

    if not nsdl_seen:
        nsdl_computed_net = sum(
            value
            for (src, _p, _instrument, measure), value in flow_totals.items()
            if src == "nsdl_fpi_sectoral" and measure == "net_flow"
        )
        nsdl_computed_auc = sum(
            value
            for (src, _p, _instrument, measure), value in flow_totals.items()
            if src == "nsdl_fpi_sectoral" and measure == "auc"
        )
        nsdl_published_net = nsdl_computed_net
        nsdl_published_auc = nsdl_computed_auc

    if not amfi_seen:
        amfi_computed_net = sum(
            value
            for (src, _p, _instrument, measure), value in flow_totals.items()
            if src == "amfi_monthly" and measure == "net_flow"
        )
        amfi_computed_aum = sum(
            value
            for (src, _p, _instrument, measure), value in flow_totals.items()
            if src == "amfi_monthly" and measure == "auc"
        )
        amfi_grand_published_net = amfi_computed_net + total_overseas_net
        amfi_grand_published_aum = amfi_computed_aum + total_overseas_aum

    checks.append(
        _reconciliation_check(
            dataset="amfi_net_inflow",
            published=amfi_grand_published_net,
            computed=amfi_computed_net + total_overseas_net,
            floor=AMFI_ROUNDING_FLOOR_INR_CR,
        )[0]
    )
    checks.append(
        _reconciliation_check(
            dataset="amfi_aum",
            published=amfi_grand_published_aum,
            computed=amfi_computed_aum + total_overseas_aum,
            floor=AMFI_ROUNDING_FLOOR_INR_CR,
        )[0]
    )
    checks.append(
        _reconciliation_check(
            dataset="nsdl_net_flow",
            published=nsdl_published_net,
            computed=nsdl_computed_net,
            floor=NSDL_ROUNDING_FLOOR_INR_CR,
            row_count=nsdl_net_rows,
        )[0]
    )
    checks.append(
        _reconciliation_check(
            dataset="nsdl_auc",
            published=nsdl_published_auc,
            computed=nsdl_computed_auc,
            floor=NSDL_ROUNDING_FLOOR_INR_CR,
            row_count=nsdl_auc_rows,
        )[0]
    )

    unique: dict[str, ReconciliationCheck] = {}
    for check in checks:
        unique.setdefault(check.dataset, check)
    return issues, list(unique.values())


# ---------------------------------------------------------------------------
# Taxonomy continuity
# ---------------------------------------------------------------------------


def _transition_rows(
    connection: duckdb.DuckDBPyConnection,
) -> list[tuple[str, date, str, str]]:
    return [
        (str(hsn), period, str(unit), str(taxonomy))
        for hsn, period, unit, taxonomy in _rows(
            connection,
            """
            SELECT hsn_code, period_month, unit_code, max(hs_taxonomy)
            FROM fact_trade_hsn
            GROUP BY hsn_code, period_month, unit_code
            ORDER BY hsn_code, period_month, unit_code
            """,
        )
    ]


def _unit_transitions(
    connection: duckdb.DuckDBPyConnection,
) -> list[tuple[str, date, date, str, str]]:
    rows = _transition_rows(connection)
    transitions: list[tuple[str, date, date, str, str]] = []
    previous: dict[str, tuple[date, str]] = {}
    for hsn, period, unit, _taxonomy in rows:
        prior = previous.get(hsn)
        if prior is not None and prior[1] != unit:
            transitions.append((hsn, prior[0], period, prior[1], unit))
        previous[hsn] = (period, unit)
    return transitions


def check_taxonomy_continuity(
    connection: duckdb.DuckDBPyConnection,
    registry: Registry,
    snapshot: date,
) -> tuple[list[GateIssue], dict[str, Any]]:
    """Detect unmapped sectors, unknown AMFI buckets, and unit transitions."""
    issues: list[GateIssue] = []
    nsdl_unmapped: list[dict[str, str]] = []
    amfi_unknown: list[dict[str, str]] = []

    sector_rows = _rows(
        connection,
        "SELECT DISTINCT source_id, canonical_sector_id FROM fact_institutional_flows "
        "ORDER BY source_id, canonical_sector_id",
    )
    registry_ids = registry.sector_ids
    for source, sector in sector_rows:
        source_text = str(source)
        sector_text = str(sector)
        if source_text == "amfi_monthly":
            if sector_text in registry_ids or sector_text in AMFI_SECTOR_IDS:
                continue
            amfi_unknown.append({"source_id": source_text, "sector_id": sector_text})
            issues.append(
                GateIssue(
                    GATE_TAXONOMY,
                    "AMFI_UNKNOWN_BUCKET",
                    f"AMFI fact uses unknown bucket {sector_text}",
                    context={"source_id": source_text, "sector_id": sector_text},
                )
            )
        else:
            if sector_text in registry_ids:
                continue
            nsdl_unmapped.append({"source_id": source_text, "sector_id": sector_text})
            issues.append(
                GateIssue(
                    GATE_TAXONOMY,
                    "NSDL_UNMAPPED_SECTOR",
                    f"{source_text} fact uses unmapped sector {sector_text}",
                    context={"source_id": source_text, "sector_id": sector_text},
                )
            )

    try:
        label_rows = _rows(
            connection,
            "SELECT DISTINCT sector_label FROM raw_nsdl_labels ORDER BY 1",
        )
    except duckdb.Error:
        label_rows = []
    for (label,) in label_rows:
        label_text = str(label)
        if label_text.casefold().strip() not in registry.nsdl_label_to_sector:
            issues.append(
                GateIssue(
                    GATE_TAXONOMY,
                    "NSDL_UNMAPPED_LABEL",
                    f"raw NSDL sector label {label_text!r} is not in registry/sectors.yaml",
                    context={"sector_label": label_text},
                )
            )

    transitions: list[dict[str, Any]] = []
    for hsn, previous_period, current_period, from_unit, to_unit in _unit_transitions(connection):
        candidates = [
            row
            for row in registry.concordance
            if (row.from_hsn_code == hsn or row.to_hsn_code == hsn)
            and row.effective_from <= current_period.isoformat()
        ]
        matched = [
            row
            for row in candidates
            if row.unit_code_changed
            and {row.from_unit_code, row.to_unit_code} == {from_unit, to_unit}
        ]
        status = "matched" if matched else "unmapped"
        transitions.append(
            {
                "hsn_code": hsn,
                "from_month": previous_period.isoformat(),
                "to_month": current_period.isoformat(),
                "from_unit_code": from_unit,
                "to_unit_code": to_unit,
                "status": status,
                "concordance_rows": len(candidates),
            }
        )
        if not matched:
            if candidates:
                issues.append(
                    GateIssue(
                        GATE_TAXONOMY,
                        "TRADESTAT_UNIT_TRANSITION_UNMAPPED",
                        f"{hsn} changes {from_unit}->{to_unit} on "
                        f"{current_period.isoformat()} but no matching concordance row exists",
                        context={
                            "hsn_code": hsn,
                            "from_month": previous_period.isoformat(),
                            "to_month": current_period.isoformat(),
                            "from_unit_code": from_unit,
                            "to_unit_code": to_unit,
                            "concordance_rows": len(candidates),
                        },
                    )
                )
            else:
                issues.append(
                    GateIssue(
                        GATE_TAXONOMY,
                        "TRADESTAT_UNIT_TRANSITION_UNREGISTERED",
                        f"{hsn} changes {from_unit}->{to_unit} on "
                        f"{current_period.isoformat()} without any registry concordance row",
                        severity="warn",
                        context={
                            "hsn_code": hsn,
                            "from_unit_code": from_unit,
                            "to_unit_code": to_unit,
                        },
                    )
                )

    report = {
        "schema_version": SCHEMA_VERSION,
        "snapshot_date": snapshot.isoformat(),
        "generated_at_utc": _generated_at(snapshot),
        "status": "fail" if any(issue.severity == "fail" for issue in issues) else "pass",
        "checks": {
            "nsdl_sector_labels": {
                "status": "fail" if nsdl_unmapped else "pass",
                "unmapped": nsdl_unmapped,
            },
            "amfi_buckets": {
                "status": "fail" if amfi_unknown else "pass",
                "allowed": sorted(AMFI_SECTOR_IDS),
                "unknown": amfi_unknown,
            },
            "tradestat_unit_transitions": {
                "status": (
                    "fail"
                    if any(issue.code == "TRADESTAT_UNIT_TRANSITION_UNMAPPED" for issue in issues)
                    else "pass"
                ),
                "observed": transitions,
            },
        },
        "issues": [issue.as_dict() for issue in issues],
    }
    return issues, report


def write_drift_report(path: Path, report: dict[str, Any]) -> None:
    """Write deterministic machine-readable drift output."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


# ---------------------------------------------------------------------------
# Unit-price integrity
# ---------------------------------------------------------------------------


def check_unit_price_integrity(
    connection: duckdb.DuckDBPyConnection,
    registry: Registry,
) -> list[GateIssue]:
    """Block cross-unit YoY unit-price math and validate implied prices."""
    issues: list[GateIssue] = []
    description = connection.execute("DESCRIBE SELECT * FROM fact_trade_hsn").fetchall()
    columns = {str(row[0]) for row in description}
    derived_columns = sorted(column for column in columns if _INVALID_YOY_COLUMN_RE.search(column))
    if derived_columns:
        for column in derived_columns:
            count = _scalar(
                connection,
                f'SELECT count(*) FROM fact_trade_hsn WHERE "{column}" IS NOT NULL',  # noqa: S608
            )
            if count:
                issues.append(
                    GateIssue(
                        GATE_UNIT_PRICE,
                        "PRE_COMPUTED_YOY_UNIT_PRICE",
                        f"fact_trade_hsn carries non-null {column}; "
                        "YoY unit-price math must be suppressed across unit changes",
                        context={"column": column, "rows": count},
                    )
                )

    mismatched = _scalar(
        connection,
        """
        SELECT count(*)
        FROM fact_trade_hsn
        WHERE quantity > 0
          AND implied_unit_price_usd IS NOT NULL
          AND abs(implied_unit_price_usd - value_usd_mn * 1000000.0 / quantity)
              > greatest(0.01, abs(value_usd_mn * 1000000.0 / quantity) * 0.001)
        """,
    )
    if mismatched:
        issues.append(
            GateIssue(
                GATE_UNIT_PRICE,
                "IMPLIED_UNIT_PRICE_MISMATCH",
                f"{mismatched} trade rows have an implied unit price inconsistent "
                "with value and quantity",
                context={"rows": mismatched},
            )
        )

    invalid_pairs = _scalar(
        connection,
        """
        SELECT count(*)
        FROM fact_trade_hsn current
        JOIN fact_trade_hsn previous
          ON current.hsn_code = previous.hsn_code
         AND current.partner_iso2 = previous.partner_iso2
         AND current.flow_direction = previous.flow_direction
         AND previous.period_month = current.period_month - INTERVAL 1 YEAR
        WHERE current.unit_code <> previous.unit_code
          AND current.implied_unit_price_usd IS NOT NULL
          AND previous.implied_unit_price_usd IS NOT NULL
        """,
    )
    if derived_columns and invalid_pairs:
        issues.append(
            GateIssue(
                GATE_UNIT_PRICE,
                "YOY_UNIT_PRICE_ACROSS_UNIT_BREAK",
                f"{invalid_pairs} year-over-year pairs cross a unit-code change",
                context={"pairs": invalid_pairs, "columns": derived_columns},
            )
        )

    for hsn, previous_period, current_period, from_unit, to_unit in _unit_transitions(connection):
        registered = any(
            (row.from_hsn_code == hsn or row.to_hsn_code == hsn)
            and row.effective_from <= current_period.isoformat()
            and row.unit_code_changed
            and {row.from_unit_code, row.to_unit_code} == {from_unit, to_unit}
            for row in registry.concordance
        )
        if not registered:
            issues.append(
                GateIssue(
                    GATE_UNIT_PRICE,
                    "UNIT_BREAK_NOT_REGISTERED",
                    f"{hsn} changes {from_unit}->{to_unit} on "
                    f"{current_period.isoformat()} without a unit-code concordance row",
                    severity="warn",
                    context={
                        "hsn_code": hsn,
                        "from_month": previous_period.isoformat(),
                        "to_month": current_period.isoformat(),
                        "from_unit_code": from_unit,
                        "to_unit_code": to_unit,
                    },
                )
            )
    return issues


def check_slice_unit_integrity(api_dir: Path) -> list[GateIssue]:
    """Validate compiled HSN slices suppress YoY across unit/taxonomy breaks."""
    issues: list[GateIssue] = []
    hsn_dir = api_dir / "hsn"
    if not hsn_dir.is_dir():
        return issues
    for path in sorted(hsn_dir.glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        points = {point["month"]: point for point in payload.get("timeseries", [])}
        for point in payload.get("timeseries", []):
            month = date.fromisoformat(point["month"])
            prior_month = date(month.year - 1, month.month, 1).isoformat()
            prior = points.get(prior_month)
            comparable = bool(point.get("comparable_yoy"))
            yoy_values = [
                point.get("yoy_export_pct"),
                point.get("yoy_import_pct"),
            ]
            if not comparable and any(value is not None for value in yoy_values):
                issues.append(
                    GateIssue(
                        GATE_UNIT_PRICE,
                        "SLICE_YOY_NOT_SUPPRESSED",
                        f"{path.name} {point['month']} carries YoY values while "
                        "comparable_yoy is false",
                        context={"file": path.name, "month": point["month"]},
                    )
                )
            if comparable:
                if prior is None:
                    issues.append(
                        GateIssue(
                            GATE_UNIT_PRICE,
                            "SLICE_YOY_WITHOUT_PRIOR",
                            f"{path.name} {point['month']} is marked comparable without "
                            "a prior-year point",
                            context={"file": path.name, "month": point["month"]},
                        )
                    )
                elif prior.get("unit_code") != point.get("unit_code") or prior.get(
                    "hs_taxonomy"
                ) != point.get("hs_taxonomy"):
                    issues.append(
                        GateIssue(
                            GATE_UNIT_PRICE,
                            "SLICE_YOY_ACROSS_UNIT_BREAK",
                            f"{path.name} {point['month']} compares across "
                            f"{prior.get('unit_code')}->{point.get('unit_code')} or "
                            "a taxonomy break",
                            context={"file": path.name, "month": point["month"]},
                        )
                    )
    return issues


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------


def run_gates(
    connection: duckdb.DuckDBPyConnection,
    registry: Registry,
    snapshot: date,
    published_totals: tuple[PublishedTotal, ...],
    drift_path: Path,
) -> GateReport:
    """Run all four gates, write drift_report.json, and raise on failures."""
    schema_issues = check_schema_contract(connection)
    reconciliation_issues, reconciliation = check_reconciliation_sum(
        connection, published_totals, snapshot
    )
    taxonomy_issues, drift_report = check_taxonomy_continuity(connection, registry, snapshot)
    unit_issues = check_unit_price_integrity(connection, registry)

    issues: list[GateIssue] = []
    for gate, gate_issues in (
        (GATE_SCHEMA, schema_issues),
        (GATE_RECONCILIATION, reconciliation_issues),
        (GATE_TAXONOMY, taxonomy_issues),
        (GATE_UNIT_PRICE, unit_issues),
    ):
        issues.extend(gate_issues)
        drift_report.setdefault("gates", {})[gate] = {
            "status": "fail"
            if any(issue.severity == "fail" for issue in gate_issues)
            else ("warn" if gate_issues else "pass"),
            "issues": [issue.as_dict() for issue in gate_issues],
        }
    drift_report["status"] = "fail" if any(issue.severity == "fail" for issue in issues) else "pass"
    drift_report["issues"] = [issue.as_dict() for issue in issues]
    write_drift_report(drift_path, drift_report)

    report = GateReport(
        issues=tuple(issues),
        reconciliation=tuple(reconciliation),
        drift_report=drift_report,
    )
    if report.failures:
        gate = report.failures[0].gate
        raise GateFailure(gate, report.failures)
    return report


def refresh_drift_report(
    drift_path: Path,
    report: GateReport,
    extra_issues: tuple[GateIssue, ...] = (),
) -> GateReport:
    """Attach post-export slice issues to the drift report."""
    if not extra_issues:
        return report
    issues = (*report.issues, *extra_issues)
    drift = dict(report.drift_report)
    gates = dict(drift.get("gates", {}))
    gates[GATE_UNIT_PRICE] = {
        "status": "fail" if any(issue.severity == "fail" for issue in extra_issues) else "pass",
        "issues": [issue.as_dict() for issue in extra_issues],
    }
    drift["gates"] = gates
    drift["status"] = "fail" if any(issue.severity == "fail" for issue in issues) else "pass"
    drift["issues"] = [issue.as_dict() for issue in issues]
    write_drift_report(drift_path, drift)
    updated = GateReport(
        issues=tuple(issues),
        reconciliation=report.reconciliation,
        drift_report=drift,
    )
    if updated.failures:
        raise GateFailure(updated.failures[0].gate, updated.failures)
    return updated


__all__ = [
    "GATE_RECONCILIATION",
    "GATE_SCHEMA",
    "GATE_TAXONOMY",
    "GATE_UNIT_PRICE",
    "TOLERANCE",
    "GateFailure",
    "GateIssue",
    "GateReport",
    "check_reconciliation_sum",
    "check_schema_contract",
    "check_slice_unit_integrity",
    "check_taxonomy_continuity",
    "check_unit_price_integrity",
    "refresh_drift_report",
    "run_gates",
    "write_drift_report",
]
