"""NSDL integer-rounding reconciliation envelope tests."""

from __future__ import annotations

from datetime import date

import duckdb
import pytest
from arthagraph_pipeline.gates import check_reconciliation_sum
from arthagraph_pipeline.inputs import PublishedTotal

ROWS = 25


def _connection() -> duckdb.DuckDBPyConnection:
    connection = duckdb.connect()
    connection.execute(
        """
        CREATE TABLE raw_trade (
            period_month DATE,
            flow_direction VARCHAR,
            hs_taxonomy VARCHAR,
            hsn_code VARCHAR,
            partner_iso2 VARCHAR,
            value_usd_mn DOUBLE,
            value_inr_cr DOUBLE,
            quantity DOUBLE,
            unit_code VARCHAR,
            _provenance_id VARCHAR
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE fact_institutional_flows (
            period_end_date DATE,
            cadence VARCHAR,
            source_id VARCHAR,
            canonical_sector_id VARCHAR,
            instrument_class VARCHAR,
            net_flow_inr_cr DOUBLE,
            auc_or_aum_inr_cr DOUBLE,
            data_status VARCHAR,
            _provenance_id VARCHAR
        )
        """
    )
    return connection


def _add_nsdl_rows(
    connection: duckdb.DuckDBPyConnection,
    *,
    period: date,
    instrument_class: str,
    measure: str,
    computed: float,
    rows: int = ROWS,
) -> None:
    values = [0.0] * rows
    values[-1] = computed
    connection.executemany(
        """
        INSERT INTO fact_institutional_flows VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                period,
                "fortnightly",
                "nsdl_fpi_sectoral",
                f"sec:test-{index:02d}",
                instrument_class,
                value if measure == "net_flow" else 0.0,
                value if measure == "auc" else 0.0,
                "provisional",
                "prov:test",
            )
            for index, value in enumerate(values)
        ],
    )


def _check(
    *,
    period: date,
    instrument_class: str,
    measure: str,
    computed: float,
    published: float,
    rows: int = ROWS,
) -> tuple[list, list]:
    connection = _connection()
    try:
        _add_nsdl_rows(
            connection,
            period=period,
            instrument_class=instrument_class,
            measure=measure,
            computed=computed,
            rows=rows,
        )
        total = PublishedTotal(
            source_id="nsdl_fpi_sectoral",
            period_end_date=period,
            key=(f"import:fpi_{instrument_class}_{measure}_{period:%Y_%m_%d}:value_inr_cr"),
            value=published,
        )
        return check_reconciliation_sum(connection, (total,), snapshot=period)
    finally:
        connection.close()


@pytest.mark.parametrize(
    ("period", "instrument_class", "computed", "published"),
    [
        (date(2025, 11, 30), "debt", -1726.0, -1724.0),
        (date(2025, 12, 31), "equity", -4793.0, -4790.0),
        (date(2026, 5, 31), "equity", -5919.0, -5915.0),
    ],
)
def test_nsdl_integer_rounding_cases_pass_with_warning(
    period: date,
    instrument_class: str,
    computed: float,
    published: float,
) -> None:
    issues, checks = _check(
        period=period,
        instrument_class=instrument_class,
        measure="net_flow",
        computed=computed,
        published=published,
    )

    assert not [issue for issue in issues if issue.severity == "fail"]
    warnings = [issue for issue in issues if issue.code == "NSDL_TOTAL_ROUNDING"]
    assert len(warnings) == 1
    context = warnings[0].context
    assert context["abs_delta"] == pytest.approx(abs(computed - published))
    assert context["row_count"] == ROWS
    assert context["abs_tol"] == pytest.approx(0.5 * (ROWS + 1))

    check = next(
        candidate
        for candidate in checks
        if candidate.dataset == f"nsdl_fpi_{instrument_class}_net_flow"
    )
    assert check.status == "pass"


def test_nsdl_zero_published_total_passes_without_division_error() -> None:
    issues, checks = _check(
        period=date(2026, 5, 31),
        instrument_class="equity",
        measure="net_flow",
        computed=3.0,
        published=0.0,
    )

    assert not [issue for issue in issues if issue.severity == "fail"]
    warnings = [issue for issue in issues if issue.code == "NSDL_TOTAL_ROUNDING"]
    assert len(warnings) == 1
    assert warnings[0].context["abs_delta"] == pytest.approx(3.0)
    assert warnings[0].context["abs_tol"] == pytest.approx(0.5 * (ROWS + 1))

    check = next(
        candidate for candidate in checks if candidate.dataset == "nsdl_fpi_equity_net_flow"
    )
    assert check.status == "pass"
    assert check.delta_pct == pytest.approx(100.0)


@pytest.mark.parametrize(
    ("instrument_class", "measure", "computed", "published", "abs_tol"),
    [
        ("debt", "net_flow", -1699.0, -1724.0, 0.5 * (ROWS + 1)),
        ("equity", "auc", 7_004_000.0, 7_000_000.0, 0.0005 * 7_000_000.0),
    ],
)
def test_nsdl_mismatch_beyond_tolerance_fails(
    instrument_class: str,
    measure: str,
    computed: float,
    published: float,
    abs_tol: float,
) -> None:
    issues, _checks = _check(
        period=date(2026, 5, 31),
        instrument_class=instrument_class,
        measure=measure,
        computed=computed,
        published=published,
    )

    failures = [issue for issue in issues if issue.code == "NSDL_TOTAL_MISMATCH"]
    assert len(failures) == 1
    assert failures[0].severity == "fail"
    context = failures[0].context
    assert context["abs_delta"] == pytest.approx(abs(computed - published))
    assert context["row_count"] == ROWS
    assert context["abs_tol"] == pytest.approx(abs_tol)


def test_nsdl_large_auc_delta_still_uses_relative_tolerance() -> None:
    issues, checks = _check(
        period=date(2026, 5, 31),
        instrument_class="equity",
        measure="auc",
        computed=7_001_000.0,
        published=7_000_000.0,
    )

    assert not [issue for issue in issues if issue.severity == "fail"]
    assert not [issue for issue in issues if issue.code == "NSDL_TOTAL_ROUNDING"]
    check = next(candidate for candidate in checks if candidate.dataset == "nsdl_fpi_equity_auc")
    assert check.status == "pass"
