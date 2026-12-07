"""Parse MoCI TradeStat MEIDB monthly 8-digit ITC-HS trade artifacts.

The parser accepts either a single saved HTML page or the JSON manifest emitted
by :mod:`adapters.tradestat_meidb.fetch`. It enforces the ArthaGraph TradeStat
invariants:

* rows key on ``(hs_taxonomy, hsn_code, partner_iso2, period_month, flow_direction)``;
* ``hsn_code`` is always an eight-character zero-padded string;
* ``itc_hs_2026`` applies from 2026-04-01, earlier periods stay ``itc_hs_2022``;
* India total rows move to ``published_grand_totals`` and never become facts;
* units are normalised to UN/CEFACT codes;
* an implied unit price exists only for a strictly positive quantity.

Nothing in this module performs network access or writes Gold data.
"""

from __future__ import annotations

import calendar
import json
import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any

from arthagraph_contracts.models import (
    HS_2026_EFFECTIVE_FROM,
    DataStatus,
    FactTradeHsn,
    FlowDirection,
    HsTaxonomy,
    ParseResult,
    UnitCode,
    normalize_hsn_code,
)
from pydantic import ValidationError
from selectolax.lexbor import LexborHTMLParser

from .partners import WORLD_PARTNER, country_to_iso2
from .units import normalize_unit_code

# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------


class ReportKind(StrEnum):
    """Metric reported by a TradeStat MEIDB page."""

    VALUE_USD_MN = "value_usd_mn"
    VALUE_INR_CR = "value_inr_cr"
    QUANTITY = "quantity"


@dataclass(frozen=True, slots=True)
class PortalStamp:
    """Publication metadata scraped from the portal header."""

    last_updated: date | None = None
    available_from: date | None = None
    available_to: date | None = None
    revised_final_through: date | None = None
    final_through: date | None = None

    def status_for(self, period_month: date) -> DataStatus:
        """Return the revision status implied by the portal stamp."""

        month = date(period_month.year, period_month.month, 1)
        if self.revised_final_through is not None and month <= self.revised_final_through:
            return DataStatus.REVISED
        if self.final_through is not None and month <= self.final_through:
            return DataStatus.FINAL
        return DataStatus.PROVISIONAL


_MONTH_LOOKUP: dict[str, int] = {}
for _number in range(1, 13):
    _MONTH_LOOKUP[calendar.month_abbr[_number].upper()] = _number
    _MONTH_LOOKUP[calendar.month_name[_number].upper()] = _number


def parse_portal_stamp(text: str) -> PortalStamp:
    """Extract the portal's last-updated and revision-window metadata."""

    if not isinstance(text, str):
        return PortalStamp()
    flat = " ".join(text.replace("\xa0", " ").split())

    last_updated_match = _search(
        r"Data\s+last\s+updated\s+on\s*:\s*(\d{1,2}/\d{1,2}/\d{4})",
        flat,
        flags=re.IGNORECASE,
    )
    last_updated = (
        _parse_dmy(last_updated_match.group(1)) if last_updated_match is not None else None
    )
    available_from: date | None = None
    available_to: date | None = None
    available = _search(
        r"Data\s+available\s*:\s*([A-Za-z]{3,9})\s+(\d{4})\s+to\s+([A-Za-z]{3,9})\s+(\d{4})",
        flat,
        flags=re.IGNORECASE,
    )
    if available is not None:
        available_from = _month_date(available.group(1), available.group(2))
        available_to = _month_date(available.group(3), available.group(4))

    revised = _search(
        r"\(R\)\s*Revised(?:\s+Final)?\s+upto\s+([A-Za-z]{3,9})\s+(\d{4})",
        flat,
        flags=re.IGNORECASE,
    )
    final = _search(
        r"\(F\)\s*Final\s+upto\s+([A-Za-z]{3,9})\s+(\d{4})",
        flat,
        flags=re.IGNORECASE,
    )
    return PortalStamp(
        last_updated=last_updated,
        available_from=available_from,
        available_to=available_to,
        revised_final_through=(
            _month_date(revised.group(1), revised.group(2)) if revised is not None else None
        ),
        final_through=_month_date(final.group(1), final.group(2)) if final is not None else None,
    )


def taxonomy_for_period(period_month: date) -> HsTaxonomy:
    """Return the ITC-HS edition for a first-of-month date."""

    month = date(period_month.year, period_month.month, 1)
    if month >= HS_2026_EFFECTIVE_FROM:
        return HsTaxonomy.ITC_HS_2026
    return HsTaxonomy.ITC_HS_2022


def parse_decimal(value: str) -> float | None:
    """Parse a TradeStat numeric cell, tolerating commas and currency marks."""

    if not isinstance(value, str):
        return None
    text = " ".join(value.replace("\xa0", " ").split())
    if not text or text in {"-", "\u2013", "\u2014", "NA", "N/A", "*"}:
        return None
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1]
    text = text.replace(",", "").replace("\u20b9", "").replace("$", "").replace(" ", "")
    try:
        parsed = float(text)
    except ValueError:
        return None
    return -parsed if negative else parsed


def implied_unit_price_usd(value_usd_mn: float | None, quantity: float | None) -> float | None:
    """Compute the implied USD unit price, or ``None`` for non-positive quantity."""

    if value_usd_mn is None or quantity is None or quantity <= 0:
        return None
    price = value_usd_mn * 1_000_000.0 / quantity
    if not math.isfinite(price):
        return None
    return round(price, 6)


# ---------------------------------------------------------------------------
# Internal page model
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _PageSpec:
    path: Path
    period_month: date | None = None
    flow_direction: FlowDirection | None = None
    report: ReportKind | None = None
    page_kind: str | None = None
    data_status: DataStatus | None = None
    hsn_code: str | None = None


@dataclass(frozen=True, slots=True)
class _ParsedRow:
    period_month: date
    flow_direction: FlowDirection
    report: ReportKind
    hsn_code: str
    partner_iso2: str
    value: float
    unit_code: UnitCode | None
    data_status: DataStatus


@dataclass(frozen=True, slots=True)
class _ParsedTotal:
    flow_direction: FlowDirection
    report: ReportKind
    value: float
    scope: str = "all"


@dataclass(slots=True)
class _WarningCollector:
    messages: list[str] = field(default_factory=list)
    skipped: Counter[str] = field(default_factory=Counter)
    labels: dict[str, Counter[str]] = field(default_factory=dict)

    def skip(self, reason: str, count: int = 1) -> None:
        self.skipped[reason] += count

    def skip_label(self, category: str, label: str, *, dropped: bool = True) -> None:
        if dropped:
            self.skipped[category] += 1
        self.labels.setdefault(category, Counter())[label] += 1

    def warn(self, message: str) -> None:
        self.messages.append(message)

    def result(self) -> tuple[tuple[str, ...], dict[str, int], dict[str, Counter[str]]]:
        return tuple(self.messages), dict(self.skipped), self.labels


@dataclass(frozen=True, slots=True)
class _PageFacts:
    rows: tuple[_ParsedRow, ...]
    totals: tuple[_ParsedTotal, ...]
    warnings: tuple[str, ...]
    skipped_row_count: int
    skip_counts: tuple[tuple[str, int], ...] = ()
    unmapped_labels: tuple[tuple[str, str, int], ...] = ()


@dataclass(slots=True)
class _Accumulator:
    values: dict[ReportKind, float] = field(default_factory=dict)
    unit_code: UnitCode | None = None
    statuses: set[DataStatus] = field(default_factory=set)


_MONTHLY_HEADER_RE = re.compile(r"\b([A-Za-z]{3})-(\d{4})\b")
_INDIA_TOTAL_RE = re.compile(r"india['\u2019]?s\s+total\s+(export|import)", re.IGNORECASE)


def _search(pattern: str, text: str, *, flags: int = 0) -> re.Match[str] | None:
    return re.search(pattern, text, flags)


def _parse_dmy(value: str | None) -> date | None:
    if value is None:
        return None
    day, month, year = value.split("/")
    try:
        return date(int(year), int(month), int(day))
    except ValueError:
        return None


def _month_date(name: str, year: str) -> date | None:
    number = _MONTH_LOOKUP.get(name.upper())
    if number is None:
        return None
    try:
        return date(int(year), number, 1)
    except ValueError:
        return None


def _month_date_from_token(name: str, year: str) -> date | None:
    number = _MONTH_LOOKUP.get(name.upper()[:3])
    if number is None:
        return None
    try:
        return date(int(year), number, 1)
    except ValueError:
        return None


def _first_of_month(value: date) -> date:
    return date(value.year, value.month, 1)


def _clean_header(value: str) -> str:
    return " ".join(value.replace("\xa0", " ").split())


def _header_index(headers: Sequence[str], names: set[str]) -> int | None:
    for index, header in enumerate(headers):
        if _clean_header(header).casefold() in names:
            return index
    return None


@dataclass(frozen=True, slots=True)
class _MonthlyHeader:
    index: int
    month: date
    status: DataStatus | None


def _monthly_headers(headers: Sequence[str]) -> tuple[_MonthlyHeader, ...]:
    found: list[_MonthlyHeader] = []
    for index, header in enumerate(headers):
        cleaned = _clean_header(header)
        match = _MONTHLY_HEADER_RE.search(cleaned)
        if match is None:
            continue
        month = _month_date_from_token(match.group(1), match.group(2))
        if month is None:
            continue
        upper = cleaned.upper()
        status = (
            DataStatus.REVISED if "(R)" in upper else DataStatus.FINAL if "(F)" in upper else None
        )
        found.append(_MonthlyHeader(index=index, month=month, status=status))
    return tuple(found)


def _current_monthly_header(headers: Sequence[str]) -> _MonthlyHeader | None:
    monthly = _monthly_headers(headers)
    if not monthly:
        return None
    return max(monthly, key=lambda item: (item.month, item.index))


def _detect_total(cells: Sequence[str]) -> tuple[bool, FlowDirection | None]:
    for cell in cells:
        match = _INDIA_TOTAL_RE.fullmatch(_clean_header(cell))
        if match is not None:
            return True, FlowDirection(match.group(1).lower())
    if any(_clean_header(cell).casefold() == "total" for cell in cells):
        return True, None
    return False, None


def _cell(cells: Sequence[str], index: int | None) -> str:
    if index is None or index < 0 or index >= len(cells):
        return ""
    return cells[index]


def _infer_flow(path: Path, text: str) -> FlowDirection | None:
    name = path.name.casefold()
    if "import" in name:
        return FlowDirection.IMPORT
    if "export" in name:
        return FlowDirection.EXPORT
    lowered = text.casefold()
    if "india's total import" in lowered or "india\u2019s total import" in lowered:
        return FlowDirection.IMPORT
    if "india's total export" in lowered or "india\u2019s total export" in lowered:
        return FlowDirection.EXPORT
    return None


def _infer_report(path: Path, unit_index: int | None) -> ReportKind | None:
    if unit_index is not None:
        return ReportKind.QUANTITY
    name = path.name.casefold()
    if "value_inr_cr" in name or "_inr" in name:
        return ReportKind.VALUE_INR_CR
    if "quantity" in name or "_qty" in name:
        return ReportKind.QUANTITY
    if "value_usd_mn" in name or "value" in name:
        return ReportKind.VALUE_USD_MN
    return None


_PAGE_UNIT_RE = re.compile(
    r"Commodity:\s*\d{6,8}\b.{0,400}?\bUnit:\s*([A-Za-z0-9]+)",
    re.IGNORECASE,
)


def _page_unit_label(text: str) -> str | None:
    """Read the page-level unit some partner pages publish in their header."""
    compact = " ".join(text.split())
    match = _PAGE_UNIT_RE.search(compact)
    return match.group(1) if match is not None else None


def _parse_page(spec: _PageSpec) -> _PageFacts:
    warnings = _WarningCollector()
    if not spec.path.exists():
        return _PageFacts(
            rows=(),
            totals=(),
            warnings=(f"missing page: {spec.path}",),
            skipped_row_count=0,
        )
    try:
        text = spec.path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return _PageFacts(
            rows=(),
            totals=(),
            warnings=(f"cannot read page {spec.path}: {exc}",),
            skipped_row_count=0,
        )

    parser = LexborHTMLParser(text)
    page_text = parser.text(separator="\n") or ""
    stamp = parse_portal_stamp(page_text)
    page_unit = _page_unit_label(page_text)
    page_unit_code = normalize_unit_code(page_unit) if page_unit is not None else None
    table = parser.css_first("table#example1") or parser.css_first("table")
    if table is None:
        return _PageFacts(
            rows=(),
            totals=(),
            warnings=(f"no data table in {spec.path.name}",),
            skipped_row_count=0,
        )

    rows = table.css("tr")
    if not rows:
        return _PageFacts(
            rows=(),
            totals=(),
            warnings=(f"empty data table in {spec.path.name}",),
            skipped_row_count=0,
        )
    header_position = 0
    header_row = rows[0]
    for position, row in enumerate(rows):
        if row.css_first("th") is not None:
            header_position = position
            header_row = row
            break
    headers = [_clean_header(cell.text(strip=True)) for cell in header_row.css("th,td")]
    current = _current_monthly_header(headers)
    if current is None:
        return _PageFacts(
            rows=(),
            totals=(),
            warnings=(f"no monthly value column in {spec.path.name}",),
            skipped_row_count=0,
        )

    hsn_index = _header_index(headers, {"hs code", "hscode", "hs_code", "hs"})
    fixed_hsn: str | None = None
    if hsn_index is None:
        if spec.hsn_code is None:
            return _PageFacts(
                rows=(),
                totals=(),
                warnings=(f"no HS code column in {spec.path.name}",),
                skipped_row_count=0,
            )
        try:
            fixed_hsn = normalize_hsn_code(spec.hsn_code)
        except ValueError:
            return _PageFacts(
                rows=(),
                totals=(),
                warnings=(f"invalid manifest HS code in {spec.path.name}",),
                skipped_row_count=0,
            )
    country_index = _header_index(headers, {"country", "partner", "country name"})
    unit_index = _header_index(headers, {"unit", "unit code"})

    flow = spec.flow_direction or _infer_flow(spec.path, text)
    if flow is None:
        return _PageFacts(
            rows=(),
            totals=(),
            warnings=(f"cannot determine export/import flow in {spec.path.name}",),
            skipped_row_count=0,
        )
    report = spec.report or _infer_report(spec.path, unit_index)
    if report is None:
        report = ReportKind.VALUE_USD_MN
        warnings.warn(f"assuming value_usd_mn report for {spec.path.name}")

    page_kind = spec.page_kind or ("partner" if country_index is not None else "world")
    if page_kind not in {"world", "partner"}:
        warnings.warn(f"unknown page kind {page_kind!r} in {spec.path.name}")
        page_kind = "world"

    period_month = _first_of_month(spec.period_month or current.month)
    if spec.period_month is not None and _first_of_month(spec.period_month) != current.month:
        warnings.warn(
            f"{spec.path.name} manifest period {period_month.isoformat()} "
            f"differs from header {current.month.isoformat()}"
        )
    data_status = spec.data_status or current.status or stamp.status_for(period_month)

    parsed_rows: list[_ParsedRow] = []
    totals: list[_ParsedTotal] = []
    for row in rows[header_position + 1 :]:
        cells = [cell.text(strip=True) for cell in row.css("th,td")]
        if not cells or not any(cells):
            continue
        is_total, total_direction = _detect_total(cells)
        if is_total:
            value = parse_decimal(_cell(cells, current.index))
            if value is None or value < 0:
                continue
            if total_direction is not None or page_kind == "world":
                scope = "all"
            elif fixed_hsn is not None:
                scope = f"hsn_{fixed_hsn}"
            else:
                warnings.warn(f"ignoring unscoped partner total in {spec.path.name}")
                continue
            totals.append(
                _ParsedTotal(
                    flow_direction=total_direction or flow,
                    report=report,
                    value=value,
                    scope=scope,
                )
            )
            continue

        raw_hsn = _cell(cells, hsn_index)
        if fixed_hsn is not None:
            hsn_code = fixed_hsn
        elif not raw_hsn:
            warnings.skip("row without an HS code")
            continue
        else:
            try:
                hsn_code = normalize_hsn_code(raw_hsn)
            except ValueError:
                warnings.skip("invalid HS code")
                continue

        value = parse_decimal(_cell(cells, current.index))
        if value is None:
            warnings.skip("missing monthly value")
            continue
        if value < 0:
            warnings.skip("negative monthly value")
            continue

        if page_kind == "partner":
            raw_partner = _clean_header(_cell(cells, country_index))
            partner = country_to_iso2(raw_partner)
            if partner is None:
                warnings.skip_label("partner", raw_partner)
                continue
        else:
            partner = WORLD_PARTNER

        unit_code: UnitCode | None = None
        if unit_index is not None:
            raw_unit = _clean_header(_cell(cells, unit_index))
            unit_code = normalize_unit_code(raw_unit)
            if unit_code is None:
                warnings.skip_label("unit", raw_unit, dropped=report is ReportKind.QUANTITY)
                if report is ReportKind.QUANTITY:
                    continue
        elif page_unit is not None:
            # Partner quantity pages publish the unit in the page header rather
            # than a table column, e.g. "Commodity: 29141100 ... Unit: KGS".
            unit_code = page_unit_code
            if unit_code is None:
                warnings.skip_label("unit", page_unit, dropped=report is ReportKind.QUANTITY)
                if report is ReportKind.QUANTITY:
                    continue
        if report is ReportKind.QUANTITY and unit_code is None:
            warnings.skip("quantity row without a unit")
            continue

        parsed_rows.append(
            _ParsedRow(
                period_month=period_month,
                flow_direction=flow,
                report=report,
                hsn_code=hsn_code,
                partner_iso2=partner,
                value=value,
                unit_code=unit_code,
                data_status=data_status,
            )
        )

    messages, skip_counts, labels = warnings.result()
    unmapped_labels = tuple(
        (category, label, count)
        for category, counts in sorted(labels.items())
        for label, count in sorted(counts.items())
    )
    return _PageFacts(
        rows=tuple(parsed_rows),
        totals=tuple(totals),
        warnings=messages,
        skipped_row_count=sum(skip_counts.values()),
        skip_counts=tuple(sorted(skip_counts.items())),
        unmapped_labels=unmapped_labels,
    )


# ---------------------------------------------------------------------------
# Manifest and entry point
# ---------------------------------------------------------------------------


def _parse_month(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return _first_of_month(parsed)


def _enum_value(enum_type: type[Any], value: Any) -> Any:
    if not isinstance(value, str):
        return None
    try:
        return enum_type(value)
    except ValueError:
        return None


def _load_manifest(path: Path) -> tuple[_PageSpec, ...]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("manifest root must be an object")
    files = data.get("files")
    if not isinstance(files, list):
        raise ValueError("manifest files must be an array")
    specs: list[_PageSpec] = []
    for entry in files:
        if not isinstance(entry, dict):
            continue
        raw_path = entry.get("path")
        if not isinstance(raw_path, str) or not raw_path:
            continue
        child = Path(raw_path)
        if not child.is_absolute():
            child = path.parent / child
        page_kind = entry.get("page_kind")
        hsn_code = entry.get("hsn_code")
        specs.append(
            _PageSpec(
                path=child,
                period_month=_parse_month(entry.get("period_month")),
                flow_direction=_enum_value(FlowDirection, entry.get("flow_direction")),
                report=_enum_value(ReportKind, entry.get("report")),
                page_kind=page_kind if page_kind in {"world", "partner"} else None,
                data_status=_enum_value(DataStatus, entry.get("data_status")),
                hsn_code=hsn_code if isinstance(hsn_code, str) else None,
            )
        )
    specs.sort(
        key=lambda spec: (
            spec.period_month or date.min,
            spec.flow_direction.value if spec.flow_direction is not None else "",
            spec.page_kind or "",
            spec.report.value if spec.report is not None else "",
            spec.path.name,
        )
    )
    return tuple(specs)


def _spec_from_html(path: Path) -> _PageSpec:
    sidecar = path.with_name(f"{path.stem}.meta.json")
    if not sidecar.exists():
        return _PageSpec(path=path)
    try:
        data = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _PageSpec(path=path)
    if not isinstance(data, dict):
        return _PageSpec(path=path)
    page_kind = data.get("page_kind")
    hsn_code = data.get("hsn_code")
    return _PageSpec(
        path=path,
        period_month=_parse_month(data.get("period_month")),
        flow_direction=_enum_value(FlowDirection, data.get("flow_direction")),
        report=_enum_value(ReportKind, data.get("report")),
        page_kind=page_kind if page_kind in {"world", "partner"} else None,
        data_status=_enum_value(DataStatus, data.get("data_status")),
        hsn_code=hsn_code if isinstance(hsn_code, str) else None,
    )


def _combine_status(statuses: set[DataStatus]) -> DataStatus:
    if DataStatus.REVISED in statuses:
        return DataStatus.REVISED
    if DataStatus.FINAL in statuses:
        return DataStatus.FINAL
    return DataStatus.PROVISIONAL


_LABEL_DESCRIPTIONS = {
    "partner": "unknown or non-country partner labels",
    "unit": "unknown unit labels",
}


def _top_labels(counts: Counter[str], limit: int = 5) -> str:
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:limit]
    return ", ".join(f"{label!r} ({count})" for label, count in ranked)


def _skip_summary(
    skip_counts: Counter[str],
    unmapped: dict[str, Counter[str]],
) -> tuple[str, ...]:
    summaries: list[str] = []
    for category in sorted(unmapped):
        counts = unmapped[category]
        description = _LABEL_DESCRIPTIONS.get(category, category)
        seen = sum(counts.values())
        dropped = skip_counts.get(category, 0)
        shown = min(len(counts), 5)
        summaries.append(
            f"{seen} row(s) with {description} "
            f"({dropped} dropped, {len(counts)} distinct, top {shown}): {_top_labels(counts)}"
        )
    for reason, count in sorted(skip_counts.items()):
        if reason in unmapped:
            continue
        summaries.append(f"skipped {count} row(s): {reason}")
    return tuple(summaries)


def parse_artifact(raw_path: Path, provenance_id: str) -> ParseResult:
    """Parse one raw HTML page or a fetch manifest into contract facts."""

    raw_path = Path(raw_path)
    if not raw_path.exists():
        return ParseResult(
            provenance_id=provenance_id,
            rows=(),
            published_grand_totals={},
            warnings=(f"missing raw artifact: {raw_path}",),
        )

    warnings: list[str] = []
    if raw_path.suffix.casefold() == ".json":
        try:
            specs = _load_manifest(raw_path)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            return ParseResult(
                provenance_id=provenance_id,
                rows=(),
                published_grand_totals={},
                warnings=(f"invalid manifest {raw_path.name}: {exc}",),
            )
    else:
        specs = (_spec_from_html(raw_path),)

    accumulators: dict[tuple[date, FlowDirection, str, str], _Accumulator] = {}
    unit_map: dict[tuple[date, FlowDirection, str], UnitCode] = {}
    totals: dict[str, float] = {}
    skip_counts: Counter[str] = Counter()
    unmapped: dict[str, Counter[str]] = {}
    missing_units: Counter[str] = Counter()
    skipped = 0

    for spec in specs:
        page = _parse_page(spec)
        warnings.extend(page.warnings)
        skipped += page.skipped_row_count
        skip_counts.update(dict(page.skip_counts))
        for category, label, count in page.unmapped_labels:
            unmapped.setdefault(category, Counter())[label] += count
        for row in page.rows:
            if row.report is ReportKind.QUANTITY and row.unit_code is not None:
                unit_key = (row.period_month, row.flow_direction, row.hsn_code)
                existing_unit = unit_map.get(unit_key)
                if existing_unit is None:
                    unit_map[unit_key] = row.unit_code
                elif existing_unit is not row.unit_code:
                    warnings.append(
                        f"conflicting units for {row.hsn_code} {row.period_month.isoformat()}: "
                        f"{existing_unit.value} vs {row.unit_code.value}"
                    )
            key = (row.period_month, row.flow_direction, row.hsn_code, row.partner_iso2)
            accumulator = accumulators.setdefault(key, _Accumulator())
            if row.report in accumulator.values:
                if abs(accumulator.values[row.report] - row.value) > 1e-9:
                    warnings.append(
                        f"conflicting {row.report.value} for {row.hsn_code} "
                        f"{row.partner_iso2} {row.period_month.isoformat()}"
                    )
            else:
                accumulator.values[row.report] = row.value
            if row.unit_code is not None:
                if accumulator.unit_code is None:
                    accumulator.unit_code = row.unit_code
                elif accumulator.unit_code is not row.unit_code:
                    warnings.append(
                        f"conflicting units for fact {row.hsn_code} {row.partner_iso2} "
                        f"{row.period_month.isoformat()}"
                    )
            accumulator.statuses.add(row.data_status)

        for total in page.totals:
            total_key = f"{total.flow_direction.value}:{total.scope}:{total.report.value}"
            existing_total = totals.get(total_key)
            if existing_total is None:
                totals[total_key] = total.value
            elif abs(existing_total - total.value) > 1e-6:
                warnings.append(
                    f"conflicting published total {total_key}: {existing_total} vs {total.value}"
                )

    facts: list[FactTradeHsn] = []
    for key, accumulator in accumulators.items():
        period_month, flow, hsn_code, partner_iso2 = key
        value_usd_mn = accumulator.values.get(ReportKind.VALUE_USD_MN)
        value_inr_cr = accumulator.values.get(ReportKind.VALUE_INR_CR)
        if value_usd_mn is None or value_inr_cr is None:
            skipped += 1
            warnings.append(
                f"missing value metrics for {hsn_code} {partner_iso2} "
                f"{period_month.isoformat()} {flow.value}"
            )
            continue
        unit_code = accumulator.unit_code or unit_map.get((period_month, flow, hsn_code))
        if unit_code is None:
            # World pages publish some value rows without a quantity/unit page.
            # Keep the value for reconciliation under the generic UNT code
            # instead of dropping it; the summary warning preserves provenance.
            unit_code = UnitCode.UNT
            missing_units[hsn_code] += 1
        quantity = accumulator.values.get(ReportKind.QUANTITY)
        try:
            facts.append(
                FactTradeHsn(
                    period_month=period_month,
                    flow_direction=flow,
                    hs_taxonomy=taxonomy_for_period(period_month),
                    hsn_code=hsn_code,
                    partner_iso2=partner_iso2,
                    value_usd_mn=value_usd_mn,
                    value_inr_cr=value_inr_cr,
                    quantity=quantity,
                    unit_code=unit_code,
                    implied_unit_price_usd=implied_unit_price_usd(value_usd_mn, quantity),
                    data_status=_combine_status(accumulator.statuses),
                    provenance_id=provenance_id,
                )
            )
        except ValidationError as exc:
            skipped += 1
            warnings.append(
                f"invalid fact for {hsn_code} {partner_iso2} "
                f"{period_month.isoformat()}: {exc.errors()[0].get('msg', 'validation error')}"
            )

    facts.sort(
        key=lambda row: (
            row.period_month,
            row.hs_taxonomy.value,
            row.hsn_code,
            row.flow_direction.value,
            row.partner_iso2,
        )
    )
    warnings.extend(_skip_summary(skip_counts, unmapped))
    if missing_units:
        shown = min(len(missing_units), 5)
        warnings.append(
            f"missing unit for {sum(missing_units.values())} fact(s); using UNT "
            f"({len(missing_units)} distinct HSN, top {shown}): {_top_labels(missing_units)}"
        )
    return ParseResult(
        provenance_id=provenance_id,
        rows=tuple(facts),
        published_grand_totals=totals,
        warnings=tuple(dict.fromkeys(warnings)),
        skipped_row_count=skipped,
    )


__all__ = [
    "PortalStamp",
    "ReportKind",
    "implied_unit_price_usd",
    "parse_artifact",
    "parse_decimal",
    "parse_portal_stamp",
    "taxonomy_for_period",
]
