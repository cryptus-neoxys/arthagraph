"""The artifact restore step is exercised on a real filesystem, not a YAML string."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.restore_static_assets import restore


def _dist(tmp_path: Path) -> Path:
    dist = tmp_path / "web" / "dist"
    dist.mkdir(parents=True)
    (dist / "_headers").write_text("/*\n", encoding="utf-8")
    return dist


def test_copies_assetsignore_into_the_artifact(tmp_path: Path) -> None:
    dist = _dist(tmp_path)
    source = tmp_path / "web" / "public" / ".assetsignore"
    source.parent.mkdir(parents=True)
    source.write_text("**/*.wasm\n", encoding="utf-8")

    restore(dist, source)

    assert (dist / ".assetsignore").read_text(encoding="utf-8") == "**/*.wasm\n"


def test_missing_generated_headers_fails(tmp_path: Path) -> None:
    dist = _dist(tmp_path)
    (dist / "_headers").unlink()
    source = tmp_path / ".assetsignore"
    source.write_text("", encoding="utf-8")

    with pytest.raises(SystemExit, match="_headers is missing"):
        restore(dist, source)
