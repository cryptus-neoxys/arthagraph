"""README asset guards.

GitHub renders relative README image links from the tracked tree. Generated cards
are checked in as a release snapshot, so every local image referenced by the
README must exist in a clean checkout.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMAGE_LINK = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")


def test_readme_local_images_exist() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    references = IMAGE_LINK.findall(readme)
    assert references, "README should contain at least one image reference"
    for reference in references:
        if reference.startswith(("http://", "https://", "data:")):
            continue
        path = (ROOT / reference).resolve()
        assert path.is_file(), f"README image missing from tracked tree: {reference}"
