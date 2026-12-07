"""Shared paths and sample HTML for the AMFI monthly adapter tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from adapters.amfi_monthly import fetch

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures"
STANDARD_FIXTURE = FIXTURE_DIR / "amfi_monthly_standard.xlsx"
SHIFTED_FIXTURE = FIXTURE_DIR / "amfi_monthly_shifted.xlsx"

SAMPLE_INDEX_HTML = """
<html><body>
  <a href="https://portal.amfiindia.com/spages/amapr2025repo.xls">Excel</a>
  <a href="https://portal.amfiindia.com/spages/amsep2025repo.xls">Excel</a>
  <a href="https://portal.amfiindia.com/spages/amsep2025repo.xls">duplicate</a>
  <a href="https://portal.amfiindia.com/spages/amdec2021reporevised.xls">Excel</a>
  <a href="/spages/amjul2025repo.xlsx">Excel</a>
  <a href="https://example.com/not-a-workbook.xls">ignore</a>
  <a href="https://evil.example/spages/amaug2025repo.xls">ignore</a>
</body></html>
"""


@pytest.fixture
def standard_fixture() -> Path:
    return STANDARD_FIXTURE


@pytest.fixture
def shifted_fixture() -> Path:
    return SHIFTED_FIXTURE


@pytest.fixture(autouse=True)
def no_live_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep every fetch test offline and instantaneous."""

    def _fail(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("tests must not call the live AMFI portal")

    monkeypatch.setattr(fetch.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(fetch, "new_http_client", _fail)
    fetch.reset_politeness()


__all__ = [
    "FIXTURE_DIR",
    "SAMPLE_INDEX_HTML",
    "SHIFTED_FIXTURE",
    "STANDARD_FIXTURE",
]
