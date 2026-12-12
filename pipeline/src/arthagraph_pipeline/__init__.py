"""Deterministic DuckDB pipeline for ArthaGraph."""

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from .build import BuildResult, build_pipeline  # noqa: E402

__version__ = "0.1.0"

__all__ = ["BuildResult", "__version__", "build_pipeline"]
