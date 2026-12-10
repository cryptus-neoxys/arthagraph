"""Thin Python reader for ``config/platform.json``.

Every Python component (CI helper scripts, pipeline utilities, tests) reads the
same non-secret manifest. Keep this module dependency free: it must import from a
bare checkout before ``uv sync`` runs.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CONFIG_PATH = Path(__file__).resolve().with_name("platform.json")


@dataclass(frozen=True, slots=True)
class PlatformPaths:
    """Canonical public path prefixes served by the static site and R2."""

    api: str
    data: str
    wasm: str
    raw: str
    snapshots: str


@dataclass(frozen=True, slots=True)
class PlatformGuardrails:
    """Hard limits shared by the build, publish, and monitoring jobs."""

    max_worker_asset_bytes: int
    max_slice_gzip_bytes: int
    max_search_index_gzip_bytes: int
    reconciliation_tolerance: float
    freshness_sla_days: int
    r2_free_tier_warn_gb: int


@dataclass(frozen=True, slots=True)
class PlatformEnvironment:
    """One named deployment target."""

    name: str
    site_origin: str
    worker_name: str
    r2_base_url: str


def load_platform(path: Path | None = None) -> dict[str, Any]:
    """Load and shape-check the canonical manifest."""
    source = path or CONFIG_PATH
    payload = json.loads(source.read_text(encoding="utf-8"))
    for key in ("paths", "guardrails", "environments", "overrides", "default_environment"):
        if key not in payload:
            raise ValueError(f"config/platform.json is missing {key!r}")
    if not {"local", "staging", "production"}.issubset(payload["environments"]):
        raise ValueError("config/platform.json must define local, staging, and production")
    if payload["default_environment"] not in payload["environments"]:
        raise ValueError("config/platform.json default_environment is not a known target")
    return payload


PLATFORM = load_platform()
PATHS = PlatformPaths(**PLATFORM["paths"])
GUARDRAILS = PlatformGuardrails(**PLATFORM["guardrails"])
ENVIRONMENTS: dict[str, PlatformEnvironment] = {
    name: PlatformEnvironment(name=name, **target)
    for name, target in PLATFORM["environments"].items()
}
OVERRIDES: dict[str, str] = dict(PLATFORM["overrides"])
DEFAULT_ENVIRONMENT: str = PLATFORM["default_environment"]


def resolve_environment(
    name: str | None = None,
    env: Mapping[str, str] | None = None,
) -> PlatformEnvironment:
    """Resolve a named target, applying explicit environment-variable overrides.

    Precedence: function argument, then ``ARTHAGRAPH_ENV``, then the manifest's
    ``default_environment``. Non-empty ``PUBLIC_SITE_URL``, ``R2_PUBLIC_URL``,
    and ``CF_WORKER_NAME`` override the manifest values for that target.
    """
    values = os.environ if env is None else env
    selected = (name or values.get("ARTHAGRAPH_ENV") or DEFAULT_ENVIRONMENT).strip()
    if selected not in ENVIRONMENTS:
        allowed = ", ".join(sorted(ENVIRONMENTS))
        raise ValueError(f"unknown platform environment {selected!r}; expected one of {allowed}")
    target = ENVIRONMENTS[selected]
    return PlatformEnvironment(
        name=target.name,
        site_origin=(values.get(OVERRIDES["site_origin"]) or target.site_origin)
        .strip()
        .rstrip("/"),
        worker_name=(values.get(OVERRIDES["worker_name"]) or target.worker_name).strip(),
        r2_base_url=(values.get(OVERRIDES["r2_base_url"]) or target.r2_base_url)
        .strip()
        .rstrip("/"),
    )


def snapshot_prefix(release_id: str) -> str:
    """Immutable R2 prefix for one release id, without a trailing slash."""
    if not release_id or "/" in release_id or ".." in release_id:
        raise ValueError(f"invalid release id: {release_id!r}")
    return f"{PATHS.snapshots}/{release_id}"
