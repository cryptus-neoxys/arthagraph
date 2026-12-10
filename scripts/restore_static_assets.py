#!/usr/bin/env python3
"""Reattach the hidden deployment files to a downloaded web artifact."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path


def restore(dist_dir: Path, assetsignore: Path) -> None:
    if not (dist_dir / "_headers").is_file():
        raise SystemExit(f"{dist_dir}/_headers is missing; the Astro build must emit it")
    if not assetsignore.is_file():
        raise SystemExit(f"{assetsignore} is missing")
    shutil.copyfile(assetsignore, dist_dir / ".assetsignore")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist-dir", type=Path, required=True)
    parser.add_argument("--assetsignore", type=Path, required=True)
    args = parser.parse_args(argv)
    restore(args.dist_dir, args.assetsignore)
    return 0


if __name__ == "__main__":
    sys.exit(main())
