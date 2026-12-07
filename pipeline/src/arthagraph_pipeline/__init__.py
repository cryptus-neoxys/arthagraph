"""Deterministic DuckDB pipeline for ArthaGraph."""

from .build import BuildResult, build_pipeline

__version__ = "0.1.0"

__all__ = ["BuildResult", "__version__", "build_pipeline"]
