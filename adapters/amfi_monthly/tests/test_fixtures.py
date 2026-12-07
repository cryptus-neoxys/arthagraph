"""Fixture integrity and deterministic-regeneration tests."""

from __future__ import annotations

import gzip
import zipfile
from pathlib import Path

from adapters.amfi_monthly.fixtures.generate_fixtures import FIXTURE_NAMES, build_all

from .conftest import FIXTURE_DIR


def test_committed_fixtures_match_the_generator(tmp_path: Path) -> None:
    generated = build_all(tmp_path)
    assert set(generated) == set(FIXTURE_NAMES)
    for name, payload in generated.items():
        committed = FIXTURE_DIR / name
        assert committed.is_file()
        assert committed.read_bytes() == payload


def test_fixtures_are_valid_xlsx_packages() -> None:
    for name in FIXTURE_NAMES:
        path = FIXTURE_DIR / name
        assert zipfile.is_zipfile(path)
        with zipfile.ZipFile(path) as archive:
            assert "xl/workbook.xml" in archive.namelist()
            assert "xl/worksheets/sheet1.xml" in archive.namelist()


def test_fixtures_stay_inside_gzip_budget() -> None:
    for name in FIXTURE_NAMES:
        payload = (FIXTURE_DIR / name).read_bytes()
        assert len(gzip.compress(payload, compresslevel=9, mtime=0)) < 25_000
