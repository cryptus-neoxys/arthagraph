"""Protocol conformance tests for the AMFI monthly adapter."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from arthagraph_contracts import (
    AdapterProtocol,
    Cadence,
    FetchPeriod,
    LicenseId,
)

from adapters.amfi_monthly import (
    LICENSE_ID,
    SOURCE_ID,
    AmfiMonthlyAdapter,
)
from adapters.amfi_monthly.parse import parse_workbook

from .conftest import STANDARD_FIXTURE


def test_adapter_is_a_protocol_implementation() -> None:
    adapter = AmfiMonthlyAdapter()
    assert isinstance(adapter, AdapterProtocol)
    assert adapter.source_id == SOURCE_ID == "amfi_monthly"
    assert adapter.cadence is Cadence.MONTHLY
    assert adapter.license_id is LicenseId.UPSTREAM_ATTRIBUTED_NONCOMMERCIAL_RESEARCH
    assert LICENSE_ID is adapter.license_id


def test_adapter_parse_delegates_to_workbook_parser() -> None:
    adapter = AmfiMonthlyAdapter()
    result = adapter.parse(STANDARD_FIXTURE, "prov:amfi_monthly:2025-04-30")
    assert result.rows
    assert result.published_grand_totals
    assert result.rows == parse_workbook(STANDARD_FIXTURE, "prov:amfi_monthly:2025-04-30").rows


def test_adapter_fetch_rejects_non_monthly_cadence(tmp_path: Path) -> None:
    adapter = AmfiMonthlyAdapter()
    period = FetchPeriod(
        start=date(2025, 1, 1),
        end=date(2025, 12, 31),
        cadence=Cadence.DAILY,
    )
    with pytest.raises(ValueError):
        adapter.fetch(period, tmp_path)
