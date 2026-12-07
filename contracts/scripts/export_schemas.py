#!/usr/bin/env python3
"""Export deterministic JSON Schemas for every frozen contract model."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACTS_SRC = REPO_ROOT / "contracts" / "python"
if str(CONTRACTS_SRC) not in sys.path:
    sys.path.insert(0, str(CONTRACTS_SRC))

from arthagraph_contracts.schema_catalog import SCHEMA_MODELS, export_schemas  # noqa: E402

SCHEMA_OUTPUT_DIR = REPO_ROOT / "contracts" / "jsonschema"


def main() -> int:
    """Write all schemas and report the deterministic output location."""
    entries = export_schemas(SCHEMA_OUTPUT_DIR)
    print(f"Wrote {len(entries)} schemas to {SCHEMA_OUTPUT_DIR.relative_to(REPO_ROOT)}")
    print(f"Total contract models: {len(SCHEMA_MODELS)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
