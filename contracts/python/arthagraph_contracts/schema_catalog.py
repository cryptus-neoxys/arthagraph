"""Canonical schema catalog and deterministic JSON Schema export."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from .api_models import (
    DivergenceCardData,
    DivergencePoint,
    EntityHsnExposure,
    EntityRef,
    EntitySlice,
    EntityTradePoint,
    HsnPartnerRow,
    HsnSlice,
    HsnTaxonomyTransition,
    HsnTradePoint,
    ReconciliationCheck,
    ReleaseCoverage,
    ReleaseFile,
    ReleaseManifest,
    SearchIndexEntry,
    SearchIndexFile,
    SectorFlowPoint,
    SectorMetrics,
    SectorSlice,
)
from .models import (
    SCHEMA_VERSION,
    FactInstitutionalFlow,
    FactTradeHsn,
    MetaProvenance,
    RegistryEntity,
    RegistryHsnConcordance,
    RegistryHsnMapping,
    RegistrySector,
)

SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"
SCHEMA_BASE_URL = "https://arthagraph.dev/schemas"

SCHEMA_MODELS: dict[str, type[BaseModel]] = {
    model.__name__: model
    for model in (
        FactInstitutionalFlow,
        FactTradeHsn,
        MetaProvenance,
        RegistrySector,
        RegistryEntity,
        RegistryHsnMapping,
        RegistryHsnConcordance,
        SectorFlowPoint,
        SectorMetrics,
        EntityRef,
        DivergencePoint,
        DivergenceCardData,
        SectorSlice,
        EntityHsnExposure,
        EntityTradePoint,
        EntitySlice,
        HsnTradePoint,
        HsnPartnerRow,
        HsnTaxonomyTransition,
        HsnSlice,
        ReleaseFile,
        ReleaseCoverage,
        ReconciliationCheck,
        ReleaseManifest,
        SearchIndexEntry,
        SearchIndexFile,
    )
}


def snake_case(name: str) -> str:
    """Convert a CamelCase model name to lower snake_case."""
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def schema_file_name(model_name: str) -> str:
    """Return the deterministic file name for a model schema."""
    return f"{snake_case(model_name)}.schema.json"


def schema_id(model_name: str) -> str:
    """Return the stable ``$id`` for a model schema."""
    return f"{SCHEMA_BASE_URL}/{schema_file_name(model_name)}"


def build_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Build one Draft 2020-12 schema with stable metadata."""
    schema = model.model_json_schema(by_alias=True)
    schema["$id"] = schema_id(model.__name__)
    schema["$schema"] = SCHEMA_DIALECT
    schema["title"] = model.__name__
    return schema


def _dump_json(value: Any) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def export_schemas(output_dir: Path) -> dict[str, dict[str, str]]:
    """Write every schema and an index to ``output_dir``.

    Returns the ``schemas`` mapping stored in ``index.json``. The output has no
    wall-clock values, so repeated runs produce byte-identical files.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    index_entries: dict[str, dict[str, str]] = {}
    for model_name in sorted(SCHEMA_MODELS):
        model = SCHEMA_MODELS[model_name]
        file_name = schema_file_name(model_name)
        payload = _dump_json(build_schema(model))
        (output_dir / file_name).write_bytes(payload)
        index_entries[model_name] = {
            "file": file_name,
            "title": model.__name__,
            "sha256": hashlib.sha256(payload).hexdigest(),
        }

    index = {
        "schema_version": SCHEMA_VERSION,
        "schemas": index_entries,
    }
    (output_dir / "index.json").write_bytes(_dump_json(index))
    return index_entries


__all__ = [
    "SCHEMA_BASE_URL",
    "SCHEMA_DIALECT",
    "SCHEMA_MODELS",
    "build_schema",
    "export_schemas",
    "schema_file_name",
    "schema_id",
    "snake_case",
]
