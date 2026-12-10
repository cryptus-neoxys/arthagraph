"""Parse NSDL fortnightly sector-wise FPI HTML reports.

The report is a wide HTML table. Each row is a published sector and each row
carries four measurement blocks, each with INR crore and USD million columns.
This adapter models the two blocks needed for contract facts: the latest
fortnight's net investment and the assets under custody (AUC) at period end.

Only directly published instrument classes are turned into facts: equity,
aggregate debt (General Limit + VRR + FAR), and hybrid. Mutual-fund and AIF
sub-columns are not allocated to an instrument class by guesswork; their values
stay inside the reported Grand Total and a warning records the exclusion.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any, Literal

from arthagraph_contracts import (
    DataStatus,
    FactInstitutionalFlow,
    InstrumentClass,
    ParseResult,
)
from selectolax.lexbor import LexborHTMLParser

from config.platform import GUARDRAILS

from .constants import (
    CADENCE,
    GRAND_TOTAL_NAMESPACE,
    GRAND_TOTAL_PREFIX,
    SOURCE_ID,
)
from .sectors import (
    SectorRegistry,
    UnmappedSectorError,
    load_sector_registry,
    normalize_label,
)

RECONCILIATION_TOLERANCE = GUARDRAILS.reconciliation_tolerance
RECONCILIATION_ROUNDING_INR_CR = 1.0
_GT_KEY_RE = re.compile(
    r"^import:fpi_(?P<klass>equity|debt|hybrid)_"
    r"(?P<measure>net_flow|auc)_(?P<period>\d{4}_\d{2}_\d{2}):value_inr_cr$"
)
_MONTHS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
_NET_HEADING_RE = re.compile(
    r"net\s+investment\s+([A-Za-z]+)\s+(\d{1,2})\s*[-\u2013\u2014]\s*"
    r"(\d{1,2})\s*,?\s*(\d{4})",
    re.IGNORECASE,
)
_AUC_HEADING_RE = re.compile(
    r"auc\s+as\s+on\s+([A-Za-z]+)\s+(\d{1,2})\s*,?\s*(\d{4})",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
_SAFE_EMPTY_VALUES = frozenset({"", "-", "\u2013", "\u2014", "na", "n/a", "nil"})

_INSTRUMENT_ORDER = (InstrumentClass.EQUITY, InstrumentClass.DEBT, InstrumentClass.HYBRID)
_DEBT_OFFSETS = (1, 2, 3)
_EQUITY_OFFSET = 0
_HYBRID_OFFSET = 4
_TOTAL_OFFSET = 11


class ParseError(ValueError):
    """Base error for an unparseable NSDL report."""


class ReportLayoutError(ParseError):
    """Raised when the published table shape no longer matches the parser."""


class MissingGrandTotalError(ReportLayoutError):
    """Raised when the report does not publish a Grand Total row."""


@dataclass(frozen=True, slots=True)
class _Block:
    kind: Literal["auc", "net"]
    start: int
    header: str
    period_end: date


@dataclass(frozen=True, slots=True)
class _Layout:
    blocks: tuple[_Block, ...]
    latest_net: _Block
    latest_auc: _Block
    width: int

    @property
    def period_end(self) -> date:
        return self.latest_auc.period_end


@dataclass(frozen=True, slots=True)
class _SectorRow:
    serial: str
    label: str
    values: tuple[str, ...]


def parse_report(
    raw_path: Path,
    provenance_id: str,
    sector_registry: SectorRegistry | Path | str | None = None,
) -> ParseResult:
    """Parse a downloaded NSDL report from disk."""
    html = Path(raw_path).read_text(encoding="utf-8-sig")
    return parse_report_html(html, provenance_id, sector_registry=sector_registry)


def parse(
    raw_path: Path,
    provenance_id: str,
    sector_registry: SectorRegistry | Path | str | None = None,
) -> ParseResult:
    """Module-level alias used by simple callers and the adapter."""
    return parse_report(raw_path, provenance_id, sector_registry)


def parse_report_html(
    html: str,
    provenance_id: str,
    sector_registry: SectorRegistry | Path | str | None = None,
) -> ParseResult:
    """Parse an NSDL report HTML document into typed facts and totals."""
    parser = LexborHTMLParser(html)
    _table, header_index, rows = _find_report_table(parser)
    layout = _read_layout(rows, header_index)
    sector_rows, grand_total = _read_data_rows(rows, header_index, layout.width)
    if grand_total is None:
        raise MissingGrandTotalError("NSDL report has no Grand Total row")
    if not sector_rows:
        raise ReportLayoutError("NSDL report has a Grand Total but no sector rows")

    labels = [row.label for row in sector_rows]
    registry = _coerce_registry(sector_registry)
    resolved = registry.resolve_all(labels)
    _reject_duplicate_labels(labels)
    period_end = layout.period_end

    grouped: dict[str, list[_SectorRow]] = {}
    for sector_row in sector_rows:
        grouped.setdefault(resolved[sector_row.label], []).append(sector_row)

    aggregates: dict[tuple[str, InstrumentClass], list[float]] = {}
    for sector_id in sorted(grouped):
        for sector_row in grouped[sector_id]:
            values = list(sector_row.values)
            for instrument_class in _INSTRUMENT_ORDER:
                net_flow = _class_value(values, layout.latest_net, instrument_class)
                auc = _class_value(values, layout.latest_auc, instrument_class)
                if auc < 0:
                    raise ReportLayoutError(
                        f"negative AUC {auc!r} for sector {sector_row.label!r} "
                        f"and {instrument_class.value}"
                    )
                accumulator = aggregates.setdefault((sector_id, instrument_class), [0.0, 0.0])
                accumulator[0] += net_flow
                accumulator[1] += auc

    facts: list[FactInstitutionalFlow] = []
    for sector_id in sorted(grouped):
        for instrument_class in _INSTRUMENT_ORDER:
            net_flow, auc = aggregates[(sector_id, instrument_class)]
            facts.append(
                FactInstitutionalFlow(
                    period_end_date=period_end,
                    cadence=CADENCE,
                    source_id=SOURCE_ID,
                    canonical_sector_id=sector_id,
                    instrument_class=instrument_class,
                    net_flow_inr_cr=round(net_flow, 6),
                    auc_or_aum_inr_cr=round(auc, 6),
                    data_status=DataStatus.PROVISIONAL,
                    provenance_id=provenance_id,
                )
            )

    totals = _published_totals(grand_total, layout)
    warnings = list(_warnings(grand_total, layout))
    for sector_id, rows in sorted(grouped.items()):
        if len(rows) > 1:
            warnings.append(
                "merged NSDL labels "
                + ", ".join(repr(row.label) for row in rows)
                + f" into {sector_id}"
            )
    result = ParseResult(
        provenance_id=provenance_id,
        rows=tuple(facts),
        published_grand_totals=totals,
        warnings=tuple(dict.fromkeys(warnings)),
        skipped_row_count=0,
    )
    drift = reconciliation_errors(result)
    mismatches = {key: error for key, error in drift.items() if error > RECONCILIATION_TOLERANCE}
    if mismatches:
        detail = ", ".join(f"{key}={error:.6%}" for key, error in sorted(mismatches.items()))
        result = replace(
            result,
            warnings=(*result.warnings, f"grand-total reconciliation drift: {detail}"),
        )
    return result


def reconciliation_errors(result: ParseResult) -> dict[str, float]:
    """Return relative reconciliation error for each modelled class total.

    Published totals are rounded to whole INR crore, so a one-crore absolute
    difference is treated as rounding rather than drift. Anything above that
    floor is expressed relative to the published total and compared with the
    contract's 0.05% tolerance.
    """
    actual: dict[tuple[str, str], float] = {}
    for row in result.rows:
        if not isinstance(row, FactInstitutionalFlow):
            continue
        key = (row.instrument_class.value, "net_flow")
        actual[key] = actual.get(key, 0.0) + row.net_flow_inr_cr
        auc_key = (row.instrument_class.value, "auc")
        actual[auc_key] = actual.get(auc_key, 0.0) + (row.auc_or_aum_inr_cr or 0.0)

    errors: dict[str, float] = {}
    for key, published in result.published_grand_totals.items():
        match = _GT_KEY_RE.fullmatch(key)
        if match is None:
            continue
        pair = (match.group("klass"), match.group("measure"))
        observed = actual.get(pair, 0.0)
        denominator = max(abs(published), 1.0)
        excess = max(0.0, abs(observed - published) - RECONCILIATION_ROUNDING_INR_CR)
        errors[key] = excess / denominator
    return errors


def _coerce_registry(
    registry: SectorRegistry | Path | str | None,
) -> SectorRegistry:
    if isinstance(registry, SectorRegistry):
        return registry
    return load_sector_registry(registry)


def _find_report_table(parser: LexborHTMLParser) -> tuple[Any, int, list[Any]]:
    for table in parser.css("table"):
        rows = table.css("tr")
        header_index = _find_header_index(rows)
        if header_index is None:
            continue
        row_text = " ".join(_clean(row.text(separator=" ")) for row in rows).casefold()
        if "grand total" in row_text:
            return table, header_index, rows
    raise ReportLayoutError(
        "could not find the NSDL sector table (expected an 'Sr. No.' / 'Sectors' "
        "header and a 'Grand Total' row)"
    )


def _find_header_index(rows: list[Any]) -> int | None:
    for index, row in enumerate(rows[:12]):
        keys = {_header_key(_clean(cell.text(separator=" "))) for cell in row.css("td, th")}
        if "sr no" in keys and "sectors" in keys:
            return index
    return None


def _read_layout(rows: list[Any], header_index: int) -> _Layout:
    if header_index < 1:
        raise ReportLayoutError("NSDL report has no measurement header rows")

    block_row_index = None
    for index in range(header_index):
        row_text = rows[index].text(separator=" ").casefold()
        if "auc as on" in row_text or "net investment" in row_text:
            block_row_index = index
            break
    if block_row_index is None:
        raise ReportLayoutError("NSDL report has no AUC or net-investment headings")

    blocks: list[_Block] = []
    for column, span, text in _iter_spans(rows[block_row_index]):
        if column < 2 or not text:
            continue
        if span != 24:
            raise ReportLayoutError(
                f"unexpected {span}-column measurement block at column {column}: {text!r}"
            )
        if text.casefold().startswith("auc as on"):
            kind: Literal["auc", "net"] = "auc"
            period = _parse_auc_heading(text)
        elif text.casefold().startswith("net investment"):
            kind = "net"
            period = _parse_net_heading(text)
        else:
            raise ReportLayoutError(f"unknown measurement block heading: {text!r}")
        blocks.append(_Block(kind=kind, start=column, header=text, period_end=period))

    if len(blocks) != 4:
        raise ReportLayoutError(f"expected four 24-column measurement blocks, found {len(blocks)}")
    expected_start = 2
    for block in blocks:
        if block.start != expected_start:
            raise ReportLayoutError(
                f"measurement block starts at {block.start}, expected {expected_start}"
            )
        expected_start += 24

    net_blocks = [block for block in blocks if block.kind == "net"]
    auc_blocks = [block for block in blocks if block.kind == "auc"]
    if not net_blocks or not auc_blocks:
        raise ReportLayoutError("NSDL report must contain net-investment and AUC blocks")
    latest_net = net_blocks[-1]
    latest_auc = auc_blocks[-1]
    if latest_net.period_end != latest_auc.period_end:
        raise ReportLayoutError(
            "latest net-investment period and AUC period disagree: "
            f"{latest_net.period_end.isoformat()} != {latest_auc.period_end.isoformat()}"
        )

    currency_row_index = block_row_index + 1
    if currency_row_index >= header_index:
        raise ReportLayoutError("NSDL report has no INR/USD currency header row")
    _validate_currency_row(rows[currency_row_index], blocks)

    leaf_cells = _expanded_cells(rows[header_index])
    width = len(leaf_cells)
    if width != 2 + 4 * 24:
        raise ReportLayoutError(f"expected {2 + 4 * 24} header columns, found {width}")
    _validate_leaf_labels(leaf_cells, blocks)
    return _Layout(
        blocks=tuple(blocks),
        latest_net=latest_net,
        latest_auc=latest_auc,
        width=width,
    )


def _validate_currency_row(row: Any, blocks: list[_Block]) -> None:
    spans = {column: text for column, _, text in _iter_spans(row)}
    for block in blocks:
        inr = spans.get(block.start, "").casefold()
        usd = spans.get(block.start + 12, "").casefold()
        if "inr" not in inr:
            raise ReportLayoutError(f"block at column {block.start} is missing its INR Cr column")
        if "usd" not in usd:
            raise ReportLayoutError(f"block at column {block.start} is missing its USD Mn column")


def _validate_leaf_labels(cells: list[str], blocks: list[_Block]) -> None:
    for block in blocks:
        labels = [_header_key(label) for label in cells[block.start : block.start + 12]]
        expected = [
            "equity",
            "debt general limit",
            "debt vrr",
            "debt far",
            "hybrid",
            "equity",
            "debt general limit",
            "hybrid",
            "solution oriented",
            "other",
            "aif",
            "total",
        ]
        if labels != expected:
            raise ReportLayoutError(
                f"unexpected leaf columns for block at {block.start}: {labels!r}"
            )


def _read_data_rows(
    rows: list[Any], header_index: int, width: int
) -> tuple[list[_SectorRow], list[str] | None]:
    sector_rows: list[_SectorRow] = []
    grand_total: list[str] | None = None
    body = rows[header_index + 1 :]
    for index, row in enumerate(body):
        cells = _row_values(row, width)
        if not any(cells):
            continue
        label = _clean(cells[1])
        if not label:
            continue
        if label.casefold() == "grand total":
            if grand_total is not None:
                raise ReportLayoutError("NSDL report contains more than one Grand Total row")
            grand_total = cells
            for trailing in body[index + 1 :]:
                if any(_row_values(trailing, width)):
                    raise ReportLayoutError(
                        "NSDL report contains unexpected content after the Grand Total row"
                    )
            break
        serial = _clean(cells[0])
        if _NUMBER_RE.fullmatch(serial) is None or "." in serial:
            raise ReportLayoutError(
                f"expected a numeric serial before sector {label!r}, got {serial!r}"
            )
        sector_rows.append(_SectorRow(serial=serial, label=label, values=tuple(cells)))
    return sector_rows, grand_total


def _row_values(row: Any, width: int) -> list[str]:
    cells = _expanded_cells(row)
    if len(cells) > width:
        raise ReportLayoutError(
            f"data row has {len(cells)} cells, wider than the {width}-column header"
        )
    return cells + [""] * (width - len(cells))


def _class_value(values: list[str], block: _Block, instrument_class: InstrumentClass) -> float:
    if instrument_class is InstrumentClass.EQUITY:
        return _number(values, block.start + _EQUITY_OFFSET)
    if instrument_class is InstrumentClass.DEBT:
        return sum(_number(values, block.start + offset) for offset in _DEBT_OFFSETS)
    if instrument_class is InstrumentClass.HYBRID:
        return _number(values, block.start + _HYBRID_OFFSET)
    raise ReportLayoutError(f"unsupported instrument class: {instrument_class!r}")


def _published_totals(grand_total: list[str], layout: _Layout) -> dict[str, float]:
    totals: dict[str, float] = {}
    for measure, block in (("net_flow", layout.latest_net), ("auc", layout.latest_auc)):
        for instrument_class in _INSTRUMENT_ORDER:
            totals[_grand_total_key(instrument_class.value, measure, layout.period_end)] = (
                _class_value(grand_total, block, instrument_class)
            )
        totals[_grand_total_key(None, measure, layout.period_end)] = _number(
            grand_total, block.start + _TOTAL_OFFSET
        )
    return dict(sorted(totals.items()))


def _warnings(grand_total: list[str], layout: _Layout) -> tuple[str, ...]:
    warnings: list[str] = []
    for measure, block in (("Net investment", layout.latest_net), ("AUC", layout.latest_auc)):
        modelled = sum(
            _class_value(grand_total, block, instrument_class)
            for instrument_class in _INSTRUMENT_ORDER
        )
        reported = _number(grand_total, block.start + _TOTAL_OFFSET)
        if abs(reported - modelled) > 0.0:
            warnings.append(
                f"{measure} grand total includes mutual-fund or AIF columns that are "
                "published only as totals, not allocated to fact rows"
            )
    return tuple(sorted(warnings))


def _grand_total_key(instrument_class: str | None, measure: str, period_end: date) -> str:
    subject = (
        f"{GRAND_TOTAL_PREFIX}_{instrument_class}_{measure}"
        if instrument_class is not None
        else f"{GRAND_TOTAL_PREFIX}_reported_{measure}"
    )
    return f"{GRAND_TOTAL_NAMESPACE}:{subject}_{period_end:%Y_%m_%d}:value_inr_cr"


def _number(values: list[str], index: int) -> float:
    text = _clean(values[index]).replace("\u2212", "-")
    if text.casefold() in _SAFE_EMPTY_VALUES:
        return 0.0
    compact = text.replace(",", "").replace(" ", "")
    if _NUMBER_RE.fullmatch(compact) is None:
        raise ReportLayoutError(f"cannot parse numeric value {values[index]!r}")
    return float(compact)


def _parse_auc_heading(text: str) -> date:
    match = _AUC_HEADING_RE.search(text)
    if match is None:
        raise ReportLayoutError(f"cannot read AUC date from heading {text!r}")
    month, day, year = match.groups()
    return _build_date(month, day, year, text)


def _parse_net_heading(text: str) -> date:
    match = _NET_HEADING_RE.search(text)
    if match is None:
        raise ReportLayoutError(f"cannot read net-investment period from heading {text!r}")
    month, _start_day, end_day, year = match.groups()
    return _build_date(month, end_day, year, text)


def _build_date(month: str, day: str, year: str, source: str) -> date:
    month_number = _MONTHS.get(month.strip(".").casefold()[:3])
    if month_number is None:
        raise ReportLayoutError(f"unknown month in heading {source!r}")
    try:
        return date(int(year), month_number, int(day))
    except ValueError as exc:
        raise ReportLayoutError(f"invalid date in heading {source!r}") from exc


def _iter_spans(row: Any) -> list[tuple[int, int, str]]:
    cells: list[tuple[int, int, str]] = []
    column = 0
    for cell in row.css("td, th"):
        span = _colspan(cell)
        cells.append((column, span, _clean(cell.text(separator=" "))))
        column += span
    return cells


def _expanded_cells(row: Any) -> list[str]:
    cells: list[str] = []
    for _, span, text in _iter_spans(row):
        cells.extend([text] * span)
    return cells


def _colspan(cell: Any) -> int:
    raw = cell.attrs.get("colspan")
    if raw is None:
        return 1
    try:
        span = int(raw)
    except (TypeError, ValueError) as exc:
        raise ReportLayoutError(f"invalid colspan value {raw!r}") from exc
    if span < 1:
        raise ReportLayoutError(f"invalid colspan value {raw!r}")
    return span


def _clean(text: str) -> str:
    return " ".join(text.split())


def _header_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()


def _reject_duplicate_labels(labels: list[str]) -> None:
    seen: set[str] = set()
    duplicates: list[str] = []
    for label in labels:
        key = normalize_label(label)
        if key in seen:
            duplicates.append(label)
        seen.add(key)
    if duplicates:
        raise ReportLayoutError(
            "NSDL report repeats sector row(s): " + ", ".join(repr(d) for d in sorted(duplicates))
        )


__all__ = [
    "RECONCILIATION_TOLERANCE",
    "MissingGrandTotalError",
    "ParseError",
    "ReportLayoutError",
    "UnmappedSectorError",
    "parse",
    "parse_report",
    "parse_report_html",
    "reconciliation_errors",
]
