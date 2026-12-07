"""Shared builders for NSDL adapter tests."""

from __future__ import annotations

from datetime import date
from html import escape
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
STANDARD_FIXTURE = FIXTURES / "nsdl_fortnightly_2026-11-30.html"
DRIFT_FIXTURE = FIXTURES / "nsdl_fortnightly_2026-11-30_renamed-sector.html"
TEST_REGISTRY = FIXTURES / "sectors_test.yaml"

REPORT_PERIOD_END = date(2026, 11, 30)

LEAF_LABELS = (
    "Equity",
    "Debt General Limit",
    "Debt VRR",
    "Debt-FAR",
    "Hybrid",
    "Equity",
    "Debt General Limit",
    "Hybrid",
    "Solution oriented",
    "Other",
    "AIF",
    "Total",
)
GROUP_LABELS = (
    '<td>Equity</td><td colspan="3">Debt</td><td>Hybrid</td>'
    '<td colspan="5">Mutual Funds</td>'
    "<td>Alternative Investment Funds (AIFs)</td><td></td>"
)
BLOCK_HEADINGS = (
    "AUC as on November 15, 2026",
    "Net Investment November 01-15, 2026",
    "Net Investment November 16-30, 2026",
    "AUC as on November 30, 2026",
)


def format_inr(value: int) -> str:
    """Format an integer with thousands separators, as NSDL publishes it."""
    return f"{value:,}"


def build_report_html(
    rows: list[tuple[str, tuple[int, ...], tuple[int, ...]]],
) -> str:
    """Build a minimal four-block NSDL report.

    ``rows`` contains ``(sector_label, latest_net_components, auc_components)``
    where each component tuple is the twelve INR-crore columns for a block.
    Earlier comparison blocks are zero-filled. The Grand Total row is computed
    from the supplied sectors, so reconciliation is exact.
    """
    header = []
    header.append(
        "<tr><td></td><td></td>"
        + "".join(f'<td colspan="24">{escape(heading)}</td>' for heading in BLOCK_HEADINGS)
        + "</tr>"
    )
    header.append(
        "<tr><td></td><td></td>"
        + ('<td colspan="12">IN INR Cr.</td><td colspan="12">IN USD Mn</td>') * 4
        + "</tr>"
    )
    header.append("<tr><td></td><td></td>" + GROUP_LABELS * 8 + "</tr>")
    header.append(
        "<tr><td>Sr. No.</td><td>Sectors</td>"
        + "".join(f"<td>{escape(label)}</td>" for label in LEAF_LABELS) * 8
        + "</tr>"
    )

    body = []
    totals = [0] * 96
    for serial, (label, net, auc) in enumerate(rows, start=1):
        inr_blocks = [tuple([0] * 12), tuple([0] * 12), net, auc]
        values = _block_values(inr_blocks)
        for index, value in enumerate(values):
            totals[index] += value
        body.append(
            f"<tr><td>{serial}</td><td>{escape(label)}</td>"
            + "".join(f"<td>{format_inr(value)}</td>" for value in values)
            + "</tr>"
        )

    grand_total = (
        "<tr><td></td><td>Grand Total</td>"
        + "".join(f"<td>{format_inr(value)}</td>" for value in totals)
        + "</tr>"
    )
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<title>NSDL : Fortnightly Sector-wise FII Investment data</title></head>"
        "<body><div id='dvFortnightly'><table>"
        + "".join(header)
        + "".join(body)
        + grand_total
        + "</table></div></body></html>"
    )


def _block_values(inr_blocks: list[tuple[int, ...]]) -> list[int]:
    values: list[int] = []
    for block in inr_blocks:
        if len(block) != 12:
            raise ValueError("each block needs twelve INR columns")
        values.extend(block)
        values.extend(block)  # the USD block mirrors INR in these fixtures
    return values


def net_components(equity: int, debt: tuple[int, int, int], hybrid: int) -> tuple[int, ...]:
    """Return twelve net-investment components with mutual funds and AIFs zero."""
    return (equity, *debt, hybrid, 0, 0, 0, 0, 0, 0, equity + sum(debt) + hybrid)


def auc_components(equity: int, debt: tuple[int, int, int], hybrid: int) -> tuple[int, ...]:
    """Return twelve AUC components with mutual funds and AIFs zero."""
    return (equity, *debt, hybrid, 0, 0, 0, 0, 0, 0, equity + sum(debt) + hybrid)
