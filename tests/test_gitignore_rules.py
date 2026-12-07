"""Regression guards for repository ignore rules.

The Step 0 .gitignore inherited unanchored Python template rules such as ``lib/``
and ``build/``. Those rules silently swallowed source directories in subprojects,
including ``web/src/lib``. These tests keep the landmines out and prove that the
source artifacts which must always be tracked are present in a clean checkout.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

FORBIDDEN_UNANCHORED = {
    "bin/",
    "build/",
    "downloads/",
    "eggs/",
    "htmlcov/",
    "include/",
    "lib/",
    "lib64/",
    "parts/",
    "sdist/",
    "share/",
    "site/",
    "var/",
    "wheels/",
}


def ignore_rules(path: Path) -> list[str]:
    rules: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        rules.append(line)
    return rules


def test_root_gitignore_has_no_unanchored_landmines() -> None:
    rules = ignore_rules(ROOT / ".gitignore")
    assert not FORBIDDEN_UNANCHORED.intersection(rules)


def test_scoped_gitignores_are_root_anchored() -> None:
    for name in ("web/.gitignore", "og-gen/.gitignore", "mcp/.gitignore"):
        rules = ignore_rules(ROOT / name)
        assert rules, f"{name} should not be empty"
        for rule in rules:
            assert rule.startswith("/"), f"{name} rule must be anchored: {rule}"


def test_source_artifacts_are_present_for_clean_archives() -> None:
    required = (
        ROOT / "web/src/lib/data.ts",
        ROOT / "web/src/lib/types.ts",
        ROOT / "contracts/fixtures/fact_trade_hsn.parquet",
        ROOT / "og-gen/fonts/Inter-Regular.ttf",
        ROOT / ".agents/skills/arthagraph-data-hygiene/SKILL.md",
    )
    for path in required:
        assert path.is_file(), f"required source artifact missing: {path.relative_to(ROOT)}"


def test_one_canonical_skill_tree() -> None:
    assert (ROOT / ".agents/skills/arthagraph-data-hygiene/SKILL.md").is_file()
    assert not (ROOT / ".opencode/skills").exists()
    assert not (ROOT / ".github/skills/impeccable").exists()
    assert not (ROOT / ".github/agents").exists()
    assert not (ROOT / ".github/hooks/impeccable.json").exists()


def test_web_package_keeps_merged_duckdb_pin() -> None:
    package = json.loads((ROOT / "web/package.json").read_text(encoding="utf-8"))
    dependencies = package["dependencies"]
    assert dependencies["@duckdb/duckdb-wasm"] == "1.29.0"
    assert "minisearch" in dependencies
    assert "uplot" in dependencies
