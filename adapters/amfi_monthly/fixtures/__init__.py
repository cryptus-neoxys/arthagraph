"""Synthetic AMFI monthly workbook fixtures and their deterministic generator."""

from __future__ import annotations

from .generate_fixtures import (
    FIXTURE_NAMES,
    build_all,
    build_fixture_bytes,
)

__all__ = ["FIXTURE_NAMES", "build_all", "build_fixture_bytes"]
