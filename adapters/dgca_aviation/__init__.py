"""Offline intake of reviewed national observations from DGCA monthly reports."""

import csv
import io
import re
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class AviationFact:
    period_month: str
    metric_id: str
    value: Decimal
    unit: str


_HEADER = ["period_month", "scope", "basis", "measure", "value", "unit"]
_MEASURES = {
    ("passengers_carried", "lakh passengers"): ("dgca.domestic_passengers", "passengers", 100_000),
    ("passengers_carried", "passengers"): ("dgca.domestic_passengers", "passengers", 1),
    ("passenger_load_factor", "percent"): ("dgca.domestic_load_factor", "percent", 1),
}


def parse_monthly_csv(raw: bytes, *, period_month: str) -> tuple[AviationFact, ...]:
    """Parse one reviewed month, never roll up carriers or substitute YTD data."""
    if not re.fullmatch(r"[1-9][0-9]{3}-(?:0[1-9]|1[0-2])", period_month):
        raise ValueError("expected YYYY-MM")
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    if next(reader, None) != _HEADER:
        raise ValueError("unexpected DGCA transcription header")
    facts = {}
    for row in reader:
        if len(row) != len(_HEADER):
            raise ValueError(f"wrong column count on line {reader.line_num}")
        period, scope, basis, measure, token, unit = row
        if (period, scope, basis) != (period_month, "scheduled_domestic_total", "month"):
            raise ValueError("expected requested single month and published national total")
        spec = _MEASURES.get((measure, unit))
        if spec is None or not re.fullmatch(r"[0-9]{1,15}(?:\.[0-9]{1,8})?", token):
            raise ValueError("unexpected measure, unit, or number")
        key, normalized_unit, factor = spec
        value = Decimal(token) * factor
        if normalized_unit == "passengers" and value != value.to_integral_value():
            raise ValueError("fractional passenger")
        if normalized_unit == "percent" and value > 100:
            raise ValueError("PLF exceeds 100 percent")
        if key in facts:
            raise ValueError("duplicate national metric")
        facts[key] = AviationFact(period, key, value, normalized_unit)
    if not facts:
        raise ValueError("no national observations")
    return tuple(facts[key] for key in sorted(facts))
