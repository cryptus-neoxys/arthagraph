"""Parse AMFI monthly workbooks into typed institutional-flow facts.

AMFI has published the same monthly report as both legacy OLE ``.xls`` files and
zip-based ``.xlsx`` files behind an ``.xls`` URL. ``python-calamine`` handles both,
but the loader first tries the path-based reader and then falls back to a byte
stream so a zip payload with an ``.xls`` name still opens.

Header rows move between releases and merged group headers shift columns. This
module therefore locates the header by anchor tokens (``Scheme Category`` or
``Scheme Name``, ``Net Inflow``, and ``Net Assets Under Management``) instead of
hardcoding a row or column number.
"""

from __future__ import annotations

import calendar
import io
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Final

from arthagraph_contracts import (
    DataStatus,
    FactInstitutionalFlow,
    InstrumentClass,
    ParseResult,
)
from python_calamine import CalamineError, CalamineWorkbook

from .constants import CADENCE, SOURCE_ID

_CATEGORY_ANCHORS: Final = (
    "scheme category",
    "scheme name",
    "category of the scheme",
    "type and category",
)
_NET_FLOW_ANCHORS: Final = ("net inflow",)
_AUM_ANCHORS: Final = ("net assets under management", "net assets under mgmt", "aum")
_AVERAGE_AUM_ANCHORS: Final = ("average net assets",)

_HEADER_SCAN_ROWS: Final = 40
_TAIL_SCAN_ROWS: Final = 12
_MAX_LABEL_LENGTH_FOR_ROW: Final = 120

_MONTH_LOOKUP: Final[dict[str, int]] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}
_MONTH_ALTERNATION = (
    "jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    "aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
)
_TITLE_PERIOD_RE = re.compile(
    rf"\b(?P<month>{_MONTH_ALTERNATION})\s+(?P<year>(?:19|20)\d{{2}})\b",
    re.I,
)
_HEADER_DATE_RE = re.compile(
    rf"\b(?P<month>{_MONTH_ALTERNATION})\s+\d{{1,2}},\s*(?P<year>(?:19|20)\d{{2}})\b",
    re.I,
)
_FILENAME_PERIOD_RE = re.compile(
    r"am(?P<month>jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)"
    r"(?P<year>(?:19|20)\d{2})repo",
    re.I,
)
_YEAR_MONTH_FILENAME_RE = re.compile(r"(?P<year>(?:19|20)\d{2})[-_](?P<month>0[1-9]|1[0-2])")
_SIP_RE = re.compile(r"\bsip\b")
_ROMAN_SECTION_RE = re.compile(r"^[IVXLC]+$")
_PARENT_MARKER_RE = re.compile(r"^[ABC]$")
_MISSING_MARKERS = frozenset({"", "-", "--", "na", "n/a", "#n/a", "nil", "none"})
_NUMBER_STRIP_RE = re.compile(r"[,\s₹]")
_CURRENCY_PREFIX_RE = re.compile(r"^(?:rs\.?|inr)\s*", re.IGNORECASE)
_UNIT_SUFFIX_RE = re.compile(
    r"\s*(?:inr|crore|cr|lakh|million|billion|%)$",
    re.IGNORECASE,
)

BUCKET_ORDER: Final = ("debt", "equity", "hybrid", "index", "etf", "sectoral")
_SECTOR_BY_BUCKET: Final = {bucket: f"sec:amfi-{bucket}" for bucket in BUCKET_ORDER}
_INSTRUMENT_ORDER: Final = {
    InstrumentClass.EQUITY: 0,
    InstrumentClass.DEBT: 1,
    InstrumentClass.HYBRID: 2,
    InstrumentClass.MONEY_MARKET: 3,
}


class AmfiParseError(RuntimeError):
    """Raised when a workbook is unreadable or its required anchors are missing."""


@dataclass(frozen=True, slots=True)
class HeaderLayout:
    """Column positions discovered from one workbook header row."""

    row_index: int
    category_col: int
    net_flow_col: int
    aum_col: int
    average_aum_col: int | None


@dataclass(frozen=True, slots=True)
class _ReportSheet:
    name: str
    rows: list[list[object]]
    header: HeaderLayout


@dataclass(slots=True)
class _Aggregate:
    net_flow: Decimal = Decimal(0)
    aum: Decimal = Decimal(0)
    has_net_flow: bool = False
    has_aum: bool = False

    def add(self, net_flow: Decimal | None, aum: Decimal | None) -> None:
        if net_flow is not None:
            self.net_flow += net_flow
            self.has_net_flow = True
        if aum is not None:
            self.aum += aum
            self.has_aum = True


@dataclass(slots=True)
class _ParseState:
    parent: str = ""
    section: str = ""
    warnings: list[str] = field(default_factory=list)
    skipped_row_count: int = 0
    totals: dict[str, float] = field(default_factory=dict)
    aggregates: dict[tuple[str, InstrumentClass], _Aggregate] = field(default_factory=dict)
    saw_grand_total: bool = False


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.replace("\u00a0", " ").strip()
    return str(value).strip()


def _norm(value: object) -> str:
    text = _text(value).casefold()
    text = re.sub(r"[^a-z0-9%+/().-]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _is_missing(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.replace("\u00a0", " ").strip().casefold() in _MISSING_MARKERS
    return False


def parse_number(value: object) -> Decimal | None:
    """Parse an AMFI numeric cell, tolerating commas, parentheses and blanks."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float | Decimal):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        return Decimal(str(value))
    if not isinstance(value, str):
        return None

    text = _text(value).rstrip(".,;")
    if not text or text.casefold() in _MISSING_MARKERS:
        return None

    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1]
    text = _CURRENCY_PREFIX_RE.sub("", text)
    text = _UNIT_SUFFIX_RE.sub("", text)
    text = _NUMBER_STRIP_RE.sub("", text)
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    if not number.is_finite():
        return None
    return -number if negative else number


def _is_blank_row(row: Iterable[object]) -> bool:
    return all(_is_missing(cell) for cell in row)


def _cell(row: list[object], index: int | None) -> object:
    if index is None or index < 0 or index >= len(row):
        return None
    return row[index]


def _find_column(
    row: list[object],
    anchors: tuple[str, ...],
    *,
    exclude: tuple[str, ...] = (),
) -> int | None:
    for anchor in anchors:
        for index, cell in enumerate(row):
            text = _norm(cell)
            if anchor in text and not any(blocked in text for blocked in exclude):
                return index
    return None


def find_header_layout(rows: list[list[object]]) -> HeaderLayout | None:
    """Locate the report header row using category, net-flow and AUM anchors."""
    best: HeaderLayout | None = None
    best_score = -1
    for row_index, row in enumerate(rows[:_HEADER_SCAN_ROWS]):
        category_col = _find_column(row, _CATEGORY_ANCHORS)
        net_flow_col = _find_column(row, _NET_FLOW_ANCHORS)
        aum_col = _find_column(row, _AUM_ANCHORS, exclude=("average",))
        if category_col is None or net_flow_col is None or aum_col is None:
            continue
        average_aum_col = _find_column(row, _AVERAGE_AUM_ANCHORS)
        score = 1 + (average_aum_col is not None)
        if score > best_score:
            best_score = score
            best = HeaderLayout(
                row_index=row_index,
                category_col=category_col,
                net_flow_col=net_flow_col,
                aum_col=aum_col,
                average_aum_col=average_aum_col,
            )
    return best


def _month_from_text(value: str) -> date | None:
    for regex in (_TITLE_PERIOD_RE, _HEADER_DATE_RE):
        match = regex.search(value)
        if match is None:
            continue
        month = _MONTH_LOOKUP[match.group("month").casefold()]
        return date(int(match.group("year")), month, 1)
    return None


def _period_from_filename(raw_path: Path) -> date | None:
    stem = raw_path.stem
    match = _FILENAME_PERIOD_RE.search(stem)
    if match is not None:
        month = _MONTH_LOOKUP[match.group("month").casefold()]
        return date(int(match.group("year")), month, 1)
    match = _YEAR_MONTH_FILENAME_RE.search(stem)
    if match is not None:
        return date(int(match.group("year")), int(match.group("month")), 1)
    return None


def infer_period_month(raw_path: Path, sheet_name: str, rows: list[list[object]]) -> date:
    """Infer the reporting month from the filename, sheet name, or first rows."""
    from_filename = _period_from_filename(raw_path)
    if from_filename is not None:
        return from_filename

    from_sheet = _month_from_text(sheet_name)
    if from_sheet is not None:
        return from_sheet

    for row in rows[:_TAIL_SCAN_ROWS]:
        for cell in row:
            from_cell = _month_from_text(_text(cell))
            if from_cell is not None:
                return from_cell

    raise AmfiParseError(
        f"could not infer the reporting month from {raw_path.name!r}; "
        "no filename, title, or header month matched"
    )


def period_end_date(month: date) -> date:
    """Return the final calendar day of the reporting month."""
    return date(month.year, month.month, calendar.monthrange(month.year, month.month)[1])


def load_workbook(raw_path: Path) -> CalamineWorkbook:
    """Open an ``.xls`` or ``.xlsx`` workbook, including mislabelled zip payloads."""
    if not raw_path.is_file():
        raise AmfiParseError(f"workbook does not exist: {raw_path}")
    try:
        return CalamineWorkbook.from_path(raw_path)
    except CalamineError:
        try:
            return CalamineWorkbook.from_filelike(io.BytesIO(raw_path.read_bytes()))
        except CalamineError as exc:
            raise AmfiParseError(f"could not read workbook {raw_path.name!r}: {exc}") from exc


def _sheet_rows(workbook: CalamineWorkbook, name: str) -> list[list[object]]:
    try:
        raw_rows = workbook.get_sheet_by_name(name).to_python()
    except CalamineError as exc:
        raise AmfiParseError(f"could not read sheet {name!r}: {exc}") from exc
    return [list(row) for row in raw_rows]


def _row_contains(row: Iterable[object], needle: str) -> bool:
    return any(needle in _norm(cell) for cell in row)


def _select_report_sheet(workbook: CalamineWorkbook) -> _ReportSheet:
    fallback: _ReportSheet | None = None
    for name in workbook.sheet_names:
        rows = _sheet_rows(workbook, name)
        header = find_header_layout(rows)
        if header is None:
            continue
        candidate = _ReportSheet(name=name, rows=rows, header=header)
        if fallback is None:
            fallback = candidate
        if any(_row_contains(row, "grand total") for row in rows):
            return candidate
    if fallback is None:
        raise AmfiParseError(
            "no sheet contained the Scheme Category/Scheme Name, Net Inflow, and "
            "Net Assets Under Management header anchors"
        )
    return fallback


def _row_marker(row: list[object], category_col: int) -> str:
    for index in range(max(category_col, 0)):
        text = _text(_cell(row, index))
        if not text:
            continue
        compact = text.rstrip(".")
        if re.fullmatch(r"[A-Z]{1,5}", compact) or re.fullmatch(r"[ivxlc]+", compact):
            return compact
    return ""


def _looks_like_note(label: str) -> bool:
    stripped = label.strip()
    if stripped.startswith(("*", "#")):
        return True
    normalised = _norm(stripped)
    return (
        "data in respect" in normalised
        or "for information only" in normalised
        or "include nfo" in normalised
        or len(stripped) > _MAX_LABEL_LENGTH_FOR_ROW
    )


def _is_subtotal(normalised_label: str) -> bool:
    return (
        normalised_label.startswith("sub total")
        or normalised_label.startswith("subtotal")
        or re.match(r"^total\b", normalised_label) is not None
    )


def _instrument_from_context(text: str, default: InstrumentClass) -> InstrumentClass:
    if "debt" in text:
        return InstrumentClass.DEBT
    if "hybrid" in text or "life cycle" in text:
        return InstrumentClass.HYBRID
    if "equity" in text:
        return InstrumentClass.EQUITY
    return default


def classify_bucket(
    parent: str,
    section: str,
    name: str,
) -> tuple[str, InstrumentClass] | None:
    """Map one AMFI row to an adapter-local asset-class bucket and instrument class."""
    context = _norm(f"{parent} {section}")
    label = _norm(name)
    text = f"{context} {label}".strip()

    if "etf" in label or "exchange traded" in context or "exchange traded" in label:
        if "debt" in label or "debt" in context:
            instrument = InstrumentClass.DEBT
        elif "hybrid" in label or "hybrid" in context:
            instrument = InstrumentClass.HYBRID
        elif "equity" in label or "equity" in context:
            instrument = InstrumentClass.EQUITY
        elif "other" in label or "gold" in label or "silver" in label or "overseas" in label:
            instrument = InstrumentClass.MONEY_MARKET
        else:
            instrument = InstrumentClass.EQUITY
        return ("etf", instrument)

    if "index fund" in text or "index funds" in context:
        return ("index", _instrument_from_context(label or context, InstrumentClass.EQUITY))

    if "sectoral" in label or "thematic" in label:
        return (
            "sectoral",
            _instrument_from_context(context, InstrumentClass.EQUITY),
        )

    # The parent AMFI section is authoritative for the asset class. A scheme such
    # as "Equity Savings Fund" sits under Hybrid Schemes and must stay hybrid.
    if "hybrid" in context or "life cycle" in context or "solution" in context:
        return ("hybrid", InstrumentClass.HYBRID)
    if "debt" in context or "income/debt" in context or "income debt" in context:
        return ("debt", InstrumentClass.DEBT)
    if "equity" in context or "growth/equity" in context or "growth equity" in context:
        return ("equity", InstrumentClass.EQUITY)

    if "debt" in label:
        return ("debt", InstrumentClass.DEBT)
    if "hybrid" in label:
        return ("hybrid", InstrumentClass.HYBRID)
    if "equity" in label:
        return ("equity", InstrumentClass.EQUITY)
    return None


def _to_float(value: Decimal) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise AmfiParseError(f"non-finite value produced from {value!r}")
    return result


def _to_non_negative_float(value: Decimal) -> float | None:
    if value < 0:
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def _record_warning(state: _ParseState, warning: str) -> None:
    if warning not in state.warnings:
        state.warnings.append(warning)


def _capture_total(
    state: _ParseState,
    row: list[object],
    header: HeaderLayout,
    label: str,
) -> None:
    net_flow = parse_number(_cell(row, header.net_flow_col))
    aum = parse_number(_cell(row, header.aum_col))
    if net_flow is not None:
        state.totals[f"export:amfi_{label}_net_inflow:value_inr_cr"] = _to_float(net_flow)
    else:
        _record_warning(state, f"{label} row did not publish a net inflow value")
    if aum is not None:
        aum_value = _to_non_negative_float(aum)
        if aum_value is None:
            _record_warning(state, f"{label} row published a negative AUM value")
        else:
            state.totals[f"export:amfi_{label}_aum:value_inr_cr"] = aum_value
    else:
        _record_warning(state, f"{label} row did not publish a net AUM value")


def _numeric_cell_problem(
    state: _ParseState,
    row: list[object],
    header: HeaderLayout,
    row_number: int,
    label: str,
) -> bool:
    net_raw = _cell(row, header.net_flow_col)
    aum_raw = _cell(row, header.aum_col)
    net_flow = parse_number(net_raw)
    aum = parse_number(aum_raw)
    problem = False
    if net_flow is None and not _is_missing(net_raw):
        _record_warning(state, f"unparseable net inflow in row {row_number}: {label!r}")
        problem = True
    if aum is None and not _is_missing(aum_raw):
        _record_warning(state, f"unparseable AUM in row {row_number}: {label!r}")
        problem = True
    return problem


def _parse_report_sheet(report: _ReportSheet, state: _ParseState) -> None:
    header = report.header
    for offset, row in enumerate(report.rows[header.row_index + 1 :], start=header.row_index + 2):
        if _is_blank_row(row):
            continue

        label = _text(_cell(row, header.category_col))
        if label and _looks_like_note(label):
            continue

        if state.saw_grand_total:
            if _row_contains(row, "fund of funds") and _row_contains(row, "domestic"):
                _capture_total(state, row, header, "fund_of_funds_domestic")
            continue
        if _row_contains(row, "grand total"):
            _capture_total(state, row, header, "grand_total")
            state.saw_grand_total = True
            continue
        if _row_contains(row, "fund of funds") and _row_contains(row, "overseas"):
            _capture_total(state, row, header, "fund_of_funds_overseas")
            continue
        if _row_contains(row, "fund of funds") and _row_contains(row, "domestic"):
            _capture_total(state, row, header, "fund_of_funds_domestic")
            continue

        if not label:
            continue
        normalised_label = _norm(label)
        if _is_subtotal(normalised_label):
            continue
        if _SIP_RE.search(normalised_label) and any(
            token in normalised_label for token in ("contribution", "collection", "inflow")
        ):
            continue

        marker = _row_marker(row, header.category_col)
        if _PARENT_MARKER_RE.fullmatch(marker):
            state.parent = label
            state.section = ""
        elif _ROMAN_SECTION_RE.fullmatch(marker):
            state.section = label

        if _numeric_cell_problem(state, row, header, offset, label):
            state.skipped_row_count += 1
            continue

        net_flow = parse_number(_cell(row, header.net_flow_col))
        aum = parse_number(_cell(row, header.aum_col))
        if net_flow is None and aum is None:
            continue

        assignment = classify_bucket(state.parent, state.section, label)
        if assignment is None:
            if net_flow == 0 and (aum is None or aum == 0):
                continue
            state.skipped_row_count += 1
            _record_warning(state, f"skipped unmapped row {offset}: {label!r}")
            continue

        aggregate = state.aggregates.setdefault(assignment, _Aggregate())
        aggregate.add(net_flow, aum)


def _extract_sip_total(
    workbook: CalamineWorkbook,
    report: _ReportSheet,
    state: _ParseState,
) -> None:
    sheet_names = [report.name]
    for name in workbook.sheet_names:
        if name != report.name and "sip" in _norm(name):
            sheet_names.append(name)

    candidates: list[tuple[str, Decimal]] = []
    for name in sheet_names:
        rows = report.rows if name == report.name else _sheet_rows(workbook, name)
        for row in rows:
            for index, cell in enumerate(row):
                text = _norm(cell)
                if not _SIP_RE.search(text):
                    continue
                if not any(token in text for token in ("contribution", "collection", "inflow")):
                    continue
                number = (
                    parse_number(_cell(row, report.header.net_flow_col))
                    if name == report.name
                    else None
                )
                if number is None:
                    for value in row[index + 1 :]:
                        number = parse_number(value)
                        if number is not None:
                            break
                if number is not None:
                    candidates.append((name, number))
                break

    if not candidates:
        _record_warning(
            state,
            "SIP contribution totals are not published in this workbook; no SIP total emitted",
        )
        return

    if len({number for _, number in candidates}) > 1:
        _record_warning(state, "multiple SIP contribution candidates found; using the first")
    _, sip_total = candidates[0]
    state.totals["export:amfi_sip_contribution:value_inr_cr"] = _to_float(sip_total)


def _build_facts(
    period_end: date,
    data_status: DataStatus,
    provenance_id: str,
    aggregates: Mapping[tuple[str, InstrumentClass], _Aggregate],
) -> tuple[FactInstitutionalFlow, ...]:
    ordered = sorted(
        aggregates.items(),
        key=lambda item: (
            BUCKET_ORDER.index(item[0][0]),
            _INSTRUMENT_ORDER[item[0][1]],
        ),
    )
    facts: list[FactInstitutionalFlow] = []
    for (bucket, instrument), aggregate in ordered:
        facts.append(
            FactInstitutionalFlow(
                period_end_date=period_end,
                cadence=CADENCE,
                source_id=SOURCE_ID,
                canonical_sector_id=_SECTOR_BY_BUCKET[bucket],
                instrument_class=instrument,
                net_flow_inr_cr=_to_float(aggregate.net_flow),
                auc_or_aum_inr_cr=(
                    _to_non_negative_float(aggregate.aum) if aggregate.has_aum else None
                ),
                data_status=data_status,
                provenance_id=provenance_id,
            )
        )
    return tuple(facts)


def parse_workbook(raw_path: Path, provenance_id: str) -> ParseResult:
    """Parse one AMFI monthly workbook into typed facts and published totals."""
    workbook = load_workbook(raw_path)
    report = _select_report_sheet(workbook)
    month = infer_period_month(raw_path, report.name, report.rows)
    status = DataStatus.REVISED if "revised" in raw_path.name.casefold() else DataStatus.FINAL

    state = _ParseState()
    _parse_report_sheet(report, state)
    _extract_sip_total(workbook, report, state)

    facts = _build_facts(period_end_date(month), status, provenance_id, state.aggregates)
    _record_warning(
        state,
        "sectoral/thematic rows are carved out of their parent asset class "
        "to avoid double counting",
    )
    return ParseResult(
        provenance_id=provenance_id,
        rows=facts,
        published_grand_totals=state.totals,
        warnings=tuple(sorted(state.warnings)),
        skipped_row_count=state.skipped_row_count,
    )


__all__ = [
    "BUCKET_ORDER",
    "AmfiParseError",
    "HeaderLayout",
    "classify_bucket",
    "find_header_layout",
    "infer_period_month",
    "load_workbook",
    "parse_number",
    "parse_workbook",
    "period_end_date",
]
