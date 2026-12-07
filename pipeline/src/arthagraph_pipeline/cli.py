"""Command-line entry point for the ArthaGraph pipeline.

Step 0 freezes contracts and fixtures only. The deterministic DuckDB build lands in
Wave 1 (wt/pipeline-duckdb); this CLI keeps the root ``justfile`` contract stable.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from arthagraph_pipeline import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="arthagraph",
        description="ArthaGraph deterministic data pipeline",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    build = subparsers.add_parser("build", help="Compile static data slices and Parquet Gold")
    build.add_argument("--from-fixtures", action="store_true", help="Build from golden fixtures")
    build.add_argument("--out-dir", default="dist-data", help="Output directory")
    build.add_argument("--snapshot", default="2026-11-30", help="Snapshot date (YYYY-MM-DD)")
    build.add_argument("--verify-checksums", action="store_true", help="Verify artifact checksums")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "build":
        print(
            "arthagraph build is not implemented in Step 0; "
            "the deterministic pipeline lands in Wave 1 (wt/pipeline-duckdb).",
            file=sys.stderr,
        )
        return 2
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
