"""Build orchestration: gates first, then Gold and static artifacts."""

from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
from arthagraph_contracts.api_models import ReleaseManifest

from .errors import PipelineError
from .export import (
    Artifact,
    check_slice_artifacts,
    verify_manifest,
    write_diff,
    write_gold_parquet,
    write_manifest,
    write_slices,
    write_sqlite,
)
from .gates import (
    GateReport,
    check_slice_unit_integrity,
    refresh_drift_report,
    run_gates,
)
from .inputs import discover_inputs, prepare_connection
from .registry import load_registry


@dataclass(frozen=True, slots=True)
class BuildResult:
    snapshot: date
    out_dir: Path
    manifest: ReleaseManifest
    manifest_path: Path
    manifest_sha256: str
    artifacts: tuple[Artifact, ...]
    gate_report: GateReport
    row_counts: dict[str, int] = field(default_factory=dict)

    def summary(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "snapshot": self.snapshot.isoformat(),
            "out_dir": str(self.out_dir),
            "release_id": self.manifest.release_id,
            "manifest": str(self.manifest_path),
            "manifest_sha256": self.manifest_sha256,
            "row_counts": self.row_counts,
            "files": [
                {
                    "path": artifact.path.relative_to(self.out_dir).as_posix(),
                    "schema_name": artifact.schema_name,
                    "records": artifact.records,
                }
                for artifact in self.artifacts
            ],
            "gates": {
                "issues": len(self.gate_report.issues),
                "failures": len(self.gate_report.failures),
                "drift_report": str(self.out_dir / "v1" / "releases" / "drift_report.json"),
            },
            "reconciliation": [
                check.model_dump(mode="json") for check in self.gate_report.reconciliation
            ],
        }


def repository_root() -> Path:
    return Path(__file__).resolve().parents[3]


def default_registry_dir() -> Path:
    return repository_root() / "registry"


def default_bronze_dir() -> Path:
    return repository_root() / "contracts" / "fixtures"


def default_contracts_dir() -> Path:
    return repository_root() / "contracts"


def _clean_output(out_dir: Path) -> None:
    root = repository_root().resolve()
    if out_dir.resolve() in {root, Path("/")}:
        raise PipelineError(f"refusing to clean unsafe output directory: {out_dir}")
    for name in ("v1", "api"):
        target = out_dir / name
        if target.exists():
            shutil.rmtree(target)
    out_dir.mkdir(parents=True, exist_ok=True)


def _contracts_schemas_dir(registry_dir: Path, contracts_dir: Path | None) -> Path:
    if contracts_dir is not None:
        candidate = contracts_dir / "jsonschema"
        if candidate.is_dir():
            return candidate
        if contracts_dir.name == "jsonschema" and contracts_dir.is_dir():
            return contracts_dir
        raise PipelineError(f"JSON Schema directory not found: {candidate}")
    sibling = registry_dir.parent / "contracts" / "jsonschema"
    if sibling.is_dir():
        return sibling
    fallback = default_contracts_dir() / "jsonschema"
    if fallback.is_dir():
        return fallback
    raise PipelineError("could not locate contracts/jsonschema")


def build_pipeline(
    *,
    bronze_dir: Path | str | None = None,
    registry_dir: Path | str | None = None,
    out_dir: Path | str = "dist-data",
    snapshot: str | date = "2026-11-30",
    contracts_dir: Path | str | None = None,
    verify_checksums: bool = False,
) -> BuildResult:
    """Run one deterministic Silver-to-Gold build."""
    snapshot_date = date.fromisoformat(snapshot) if isinstance(snapshot, str) else snapshot
    bronze_path = Path(bronze_dir) if bronze_dir is not None else default_bronze_dir()
    registry_path = Path(registry_dir) if registry_dir is not None else default_registry_dir()
    output_path = Path(out_dir)
    if not output_path.is_absolute():
        output_path = Path.cwd() / output_path
    contracts_path = Path(contracts_dir) if contracts_dir is not None else None
    schemas_dir = _contracts_schemas_dir(registry_path, contracts_path)

    _clean_output(output_path)
    bundle = discover_inputs(bronze_path, snapshot_date)
    registry = load_registry(registry_path)
    connection = prepare_connection(bundle, snapshot_date)
    try:
        gate_report = run_gates(
            connection,
            registry,
            snapshot_date,
            bundle.published_totals,
            output_path / "v1" / "releases" / "drift_report.json",
        )

        artifacts: list[Artifact] = []
        artifacts.extend(write_gold_parquet(connection, output_path))
        artifacts.append(write_sqlite(connection, output_path))
        artifacts.append(write_diff(connection, output_path, snapshot_date))
        artifacts.extend(
            write_slices(
                connection,
                registry,
                output_path,
                snapshot_date,
                schemas_dir,
                sip_available=_sip_available(bundle.published_totals),
            )
        )

        check_slice_artifacts(output_path, schemas_dir)
        slice_issues = check_slice_unit_integrity(output_path / "api" / "v1")
        if slice_issues:
            gate_report = refresh_drift_report(
                output_path / "v1" / "releases" / "drift_report.json",
                gate_report,
                tuple(slice_issues),
            )

        drift_path = output_path / "v1" / "releases" / "drift_report.json"
        artifacts.append(Artifact(path=drift_path, schema_name="DriftReport", records=1))
        manifest = write_manifest(
            connection,
            output_path,
            snapshot_date,
            gate_report.reconciliation,
            schemas_dir,
        )
        manifest_path = output_path / "v1" / "releases" / "manifest.json"
        manifest_sha = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
        # The canonical manifest lives under /v1/releases/manifest.json; the
        # consumer/MCP alias keeps the historical releases/latest.json shape
        # under /api/v1 so web and MCP read one static tree.
        latest_path = output_path / "api" / "v1" / "releases" / "latest.json"
        latest_path.parent.mkdir(parents=True, exist_ok=True)
        latest_path.write_bytes(manifest_path.read_bytes())
        artifacts.append(Artifact(manifest_path, "ReleaseManifest", len(manifest.files)))
        artifacts.append(Artifact(latest_path, "ReleaseManifest", len(manifest.files)))

        if verify_checksums:
            errors = verify_manifest(output_path)
            if errors:
                raise PipelineError("checksum verification failed: " + "; ".join(errors))

        row_counts = {
            "fact_trade_hsn": _count(connection, "fact_trade_hsn"),
            "fact_institutional_flows": _count(connection, "fact_institutional_flows"),
            "meta_provenance": _count(connection, "meta_provenance"),
        }
        return BuildResult(
            snapshot=snapshot_date,
            out_dir=output_path,
            manifest=manifest,
            manifest_path=manifest_path,
            manifest_sha256=manifest_sha,
            artifacts=tuple(artifacts),
            gate_report=gate_report,
            row_counts=row_counts,
        )
    finally:
        connection.close()


def _sip_available(published: tuple[Any, ...]) -> bool:
    return any(
        getattr(record, "key", "") == "export:amfi_sip_contribution:value_inr_cr"
        for record in published
    )


def _count(connection: duckdb.DuckDBPyConnection, table: str) -> int:
    row = connection.execute(f"SELECT count(*) FROM {table}").fetchone()  # noqa: S608
    return int(row[0]) if row else 0


__all__ = [
    "BuildResult",
    "build_pipeline",
    "default_bronze_dir",
    "default_contracts_dir",
    "default_registry_dir",
    "repository_root",
]
