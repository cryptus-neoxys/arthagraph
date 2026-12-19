"""Command-line entry point for the ArthaGraph pipeline."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from arthagraph_pipeline import __version__
from arthagraph_pipeline.activity import preview_activity
from arthagraph_pipeline.build import (
    build_pipeline,
    default_bronze_dir,
    default_registry_dir,
)
from arthagraph_pipeline.errors import GateFailure, PipelineError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="arthagraph",
        description="ArthaGraph deterministic data pipeline",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    build = subparsers.add_parser("build", help="Compile static data slices and Parquet Gold")
    build.add_argument(
        "--bronze-dir",
        type=Path,
        default=None,
        help="Staged Bronze/Silver Parquet directory (default: contracts/fixtures)",
    )
    build.add_argument(
        "--registry-dir",
        type=Path,
        default=None,
        help="Human-reviewed registry directory (default: registry/)",
    )
    build.add_argument("--out-dir", type=Path, default=Path("dist-data"), help="Output directory")
    build.add_argument(
        "--snapshot",
        default="2026-11-30",
        help="Snapshot date (YYYY-MM-DD)",
    )
    build.add_argument("--from-fixtures", action="store_true", help="Build from golden fixtures")
    build.add_argument(
        "--verify-checksums",
        action="store_true",
        help="Verify every manifest SHA-256 after the build",
    )
    build.add_argument(
        "--contracts-dir",
        type=Path,
        default=None,
        help="Contracts root containing jsonschema/ (default: beside the registry)",
    )
    build.add_argument(
        "--json",
        action="store_true",
        help="Print the build summary as JSON (default when stdout is not a TTY)",
    )
    preview = subparsers.add_parser("preview-activity", help="Build a private activity preview")
    preview.add_argument("--input", type=Path, action="append", required=True)
    preview.add_argument("--out-dir", type=Path, required=True)
    preview.add_argument("--snapshot", type=date.fromisoformat, required=True)
    return parser


def _print_json(payload: dict[str, object]) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False))


def _run_build(args: argparse.Namespace) -> int:
    snapshot = date.fromisoformat(args.snapshot)
    bronze_dir: Path = args.bronze_dir or default_bronze_dir()
    registry_dir: Path = args.registry_dir or default_registry_dir()
    result = build_pipeline(
        bronze_dir=bronze_dir,
        registry_dir=registry_dir,
        out_dir=args.out_dir,
        snapshot=snapshot,
        contracts_dir=args.contracts_dir,
        verify_checksums=args.verify_checksums,
    )
    _print_json(result.summary())
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "preview-activity":
        try:
            path = preview_activity(args.input, args.out_dir, args.snapshot)
        except (OSError, ValueError) as exc:
            _print_json({"error": "preview_failure", "message": str(exc)})
            return 1
        _print_json({"private_preview": str(path)})
        return 0
    if args.command == "build":
        try:
            return _run_build(args)
        except GateFailure as exc:
            _print_json(
                {
                    "error": "gate_failure",
                    "gate": exc.gate,
                    "issues": [issue.as_dict() for issue in exc.issues],
                }
            )
            return 1
        except (PipelineError, ValueError) as exc:
            _print_json({"error": "pipeline_failure", "message": str(exc)})
            return 1
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
