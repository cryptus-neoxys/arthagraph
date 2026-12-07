"""Concrete AMFI monthly adapter implementing the frozen ``AdapterProtocol``."""

from __future__ import annotations

from pathlib import Path

from arthagraph_contracts import (
    AdapterProtocol,
    Cadence,
    FetchPeriod,
    ParseResult,
    RawArtifact,
)

from .constants import CADENCE, LICENSE_ID, SOURCE_ID
from .fetch import (
    discover_workbooks,
    download_workbook,
    fetch_index_response,
    new_http_client,
    select_workbook,
)
from .parse import parse_workbook


class AmfiMonthlyAdapter(AdapterProtocol):
    """Fetch and parse the monthly AMFI industry flow workbook."""

    source_id = SOURCE_ID
    cadence = CADENCE
    license_id = LICENSE_ID

    def fetch(self, period: FetchPeriod, out_dir: Path) -> RawArtifact:
        """Discover the newest workbook inside ``period`` and cache it politely."""
        if period.cadence is not Cadence.MONTHLY:
            raise ValueError(f"AMFI monthly adapter does not support {period.cadence.value}")
        with new_http_client() as client:
            index_response = fetch_index_response(client=client)
            links = discover_workbooks(index_response.text)
            link = select_workbook(links, period)
            return download_workbook(link, out_dir, client=client)

    def parse(self, raw_path: Path, provenance_id: str) -> ParseResult:
        """Parse a cached workbook into typed facts and published totals."""
        return parse_workbook(raw_path, provenance_id)


__all__ = ["AmfiMonthlyAdapter"]
