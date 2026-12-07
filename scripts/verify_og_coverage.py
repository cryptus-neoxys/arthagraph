#!/usr/bin/env python3
"""Verify that every emitted og:image points at a real 1200x630 OG card."""

from __future__ import annotations

import argparse
import json
import os
import struct
from pathlib import Path
from urllib.parse import urlparse

OG_IMAGE_PATTERNS = (
    '<meta property="og:image" content="',
    '<meta name="twitter:image" content="',
)


def png_size(path: Path) -> tuple[int, int]:
    header = path.read_bytes()[:24]
    if header[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    width, height = struct.unpack(">II", header[16:24])
    return width, height


def image_urls(html: str) -> list[str]:
    urls: list[str] = []
    for marker in OG_IMAGE_PATTERNS:
        start = 0
        while True:
            index = html.find(marker, start)
            if index < 0:
                break
            value_start = index + len(marker)
            value_end = html.find('"', value_start)
            if value_end > value_start:
                urls.append(html[value_start:value_end])
            start = value_end if value_end >= 0 else value_start
    # Preserve first occurrence order, drop exact duplicates.
    return list(dict.fromkeys(urls))


def verify(dist_dir: Path, site_hosts: set[str]) -> dict[str, object]:
    pages = sorted(dist_dir.rglob("*.html"))
    missing: list[dict[str, str]] = []
    wrong_size: list[dict[str, object]] = []
    seen: set[str] = set()
    for page in pages:
        for url in image_urls(page.read_text(encoding="utf-8")):
            parsed = urlparse(url)
            if parsed.scheme and parsed.netloc and parsed.netloc not in site_hosts:
                missing.append({"page": page.as_posix(), "url": url, "reason": "external host"})
                continue
            path = parsed.path.lstrip("/")
            if not path.startswith("og/"):
                missing.append({"page": page.as_posix(), "url": url, "reason": "outside /og"})
                continue
            target = dist_dir / path
            seen.add(path)
            if not target.is_file():
                missing.append({"page": page.as_posix(), "url": url, "reason": "file missing"})
                continue
            try:
                width, height = png_size(target)
            except ValueError:
                wrong_size.append({"page": page.as_posix(), "file": path, "reason": "not PNG"})
                continue
            if (width, height) != (1200, 630):
                wrong_size.append(
                    {"page": page.as_posix(), "file": path, "width": width, "height": height}
                )
    return {
        "status": "pass" if not missing and not wrong_size else "fail",
        "pages": len(pages),
        "images": len(seen),
        "missing": missing,
        "wrong_size": wrong_size,
        "default_card": (dist_dir / "og/default.png").is_file(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist-dir", type=Path, default=Path("web/dist"))
    parser.add_argument("--site-host", action="append", default=[])
    args = parser.parse_args(argv)
    hosts = set(args.site_host)
    if not hosts:
        configured = os.environ.get("PUBLIC_SITE_URL", "").strip()
        if configured:
            host = urlparse(configured).netloc
            if host:
                hosts = {host, host.removeprefix("www."), f"www.{host.removeprefix('www.')}"}
    if not hosts:
        hosts = {"arthagraph.dev", "www.arthagraph.dev"}
    result = verify(args.dist_dir, hosts)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
