"""Compile normalized monthly observations for private, local inspection only."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

_PPAC = {"ppac.gov.in", "www.ppac.gov.in"}
_DGCA = {"dgca.gov.in", "www.dgca.gov.in", "public-prd-dgca.s3.ap-south-1.amazonaws.com"}
_SPEC = {
    **{
        f"ppac.{fuel}": ("thousand_metric_tonnes", _PPAC)
        for fuel in ("lpg", "petrol", "atf", "diesel")
    },
    "dgca.domestic_passengers": ("passengers", _DGCA),
    "dgca.domestic_load_factor": ("percent", _DGCA),
}
_KEYS = {"month", "metric_id", "unit", "value", "source_url"}


def _validate(row: object, snapshot: date) -> dict:
    if not isinstance(row, dict) or set(row) != _KEYS:
        raise ValueError("observation fields must be month, metric_id, unit, value, source_url")
    month, metric, url, number = (row[k] for k in ("month", "metric_id", "source_url", "value"))
    if not isinstance(month, str) or not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month):
        raise ValueError("month must be YYYY-MM")
    if date.fromisoformat(month + "-01") > snapshot:
        raise ValueError("month after snapshot")
    if not isinstance(metric, str) or metric not in _SPEC:
        raise ValueError("unknown metric_id")
    unit, hosts = _SPEC[metric]
    if row["unit"] != unit:
        raise ValueError(f"incorrect unit for {metric}")
    if not isinstance(url, str) or re.search(r"[\s\\\x00-\x1f\x7f]", url):
        raise ValueError("invalid source_url")
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc.lower() not in hosts or parsed.path in ("", "/"):
        raise ValueError(f"source_url must identify an official report for {metric}")
    if (
        type(number) not in (float, int)
        or number < 0
        or (isinstance(number, float) and not math.isfinite(number))
    ):
        raise ValueError("expected a finite, nonnegative number")
    if unit == "passengers" and int(number) != number:
        raise ValueError("fractional passenger count")
    if unit == "percent" and number > 100:
        raise ValueError("load factor exceeds 100 percent")
    return row


def preview_activity(inputs: Sequence[Path], out_dir: Path, snapshot: date) -> Path:
    """No network access, deployment registration, or public-build output."""
    root = out_dir.resolve()
    if {".git", "dist-data", "dist", "public"} & set(root.parts):
        raise ValueError("use a private preview directory, not a public or release tree")
    target = root / "activity" / "energy-aviation.json"
    if target.resolve() != target:
        raise ValueError("preview output must not follow symlinks")
    rows = {}
    for path in inputs:
        batch = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(batch, list):
            raise ValueError(f"{path.name}: expected an array of normalized observations")
        for index, raw in enumerate(batch):
            try:
                row = _validate(raw, snapshot)
            except ValueError as exc:
                raise ValueError(f"{path.name}[{index}]: {exc}") from exc
            key = (row["month"], row["metric_id"])
            if key in rows:
                raise ValueError(f"duplicate observation: {key}")
            rows[key] = row
    if not rows:
        raise ValueError("no observations supplied")
    payload = {
        "observations": [rows[key] for key in sorted(rows)],
        "schema_version": "1.0.0",
        "snapshot_date": snapshot.isoformat(),
    }
    data = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    target.parent.mkdir(exist_ok=True, parents=True)
    with NamedTemporaryFile(dir=target.parent, delete=False) as handle:
        handle.write(data.encode("utf-8"))
    Path(handle.name).replace(target)
    return target
