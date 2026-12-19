"""Read PPAC's publicly displayed product-wise quantity report, without live fetching."""

import calendar
import json
import math
import re
from dataclasses import dataclass

SOURCE_URL = "https://ppac.gov.in/consumption/products-wise"
ENDPOINT = "https://ppac.gov.in/AjaxController/getConsumptionPetroleumProductsData"
TERMS_URL = "https://ppac.gov.in/website-policies"
PRODUCTS = {"LPG": "ppac.lpg", "MS": "ppac.petrol", "ATF": "ppac.atf", "HSD": "ppac.diesel"}


@dataclass(frozen=True)
class FuelObservation:
    month: str
    metric_id: str
    value: float
    unit: str = "thousand_metric_tonnes"


def parse_ppac(raw: bytes, *, fiscal_start_year: int) -> list[FuelObservation]:
    """Parse reportBy=1/pageId=43; FY must come from the archived POST parameters."""
    if not 1900 <= fiscal_start_year <= 9998:
        raise ValueError("invalid fiscal start year")
    result = json.loads(raw).get("result")
    if not isinstance(result, dict):
        raise ValueError("expected PPAC result keyed by row number")
    seen: set[str] = set()
    out: list[FuelObservation] = []
    for row in result.values():
        if not isinstance(row, dict):
            raise ValueError("invalid PPAC row")
        title = row.get("title")
        if title not in PRODUCTS:
            continue
        if title in seen:
            raise ValueError(f"duplicate product: {title}")
        seen.add(title)
        for m in range(1, 13):
            field = calendar.month_name[m].lower()
            if field not in row:
                raise ValueError(f"missing {field} column for {title}")
            cell = row[field]
            if cell is None or cell == "":
                continue
            if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", str(cell)):
                raise ValueError(f"invalid {field} quantity for {title}: {cell!r}")
            value = float(cell)
            if not math.isfinite(value):
                raise ValueError("non-finite quantity")
            month = f"{fiscal_start_year + (m < 4):04d}-{m:02d}"
            out.append(FuelObservation(month, PRODUCTS[title], value))
    if seen != set(PRODUCTS):
        raise ValueError(f"missing products: {sorted(set(PRODUCTS) - seen)}")
    return sorted(out, key=lambda item: (item.month, item.metric_id))
