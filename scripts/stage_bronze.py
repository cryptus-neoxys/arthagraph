#!/usr/bin/env python3
"""Stage adapter downloads into the pipeline's Bronze Parquet contract.

The adapters download raw HTML, workbooks, and manifests. The pipeline consumes
canonical Parquet tables (``fact_trade_hsn``, ``fact_institutional_flows``,
``meta_provenance``) plus an optional ``published_grand_totals.json``. This
script is the offline bridge between the two. It never calls a portal.

Metadata gaps in the adapters are handled as follows:

* NSDL sidecars carry ``source_authority`` and ``parser_version``; they are used
  verbatim. AMFI and TradeStat do not, so the canonical authority/version are
  derived from adapter constants or this module.
* AMFI names its payload digest ``sha256`` while NSDL calls it
  ``raw_payload_sha256``. Both are accepted. TradeStat manifests have no root
  digest, so the SHA-256 of the manifest bytes is the raw payload digest.
* ``confidence_flag`` is never written by an adapter sidecar. Per-source defaults
  are applied unless a sidecar supplies an explicit value.
* ``upstream_updated_date``, ``retrieved_at_utc``, source URL, license, and the
  raw payload digest are required. Missing or null values fail loudly instead of
  being guessed.

Every eligible artifact at or before the cutoff is aggregated, so a restored raw
archive becomes a multi-period Bronze history. Outputs are deterministic: facts
carry no wall-clock timestamps, duplicate keys resolve to the freshest
provenance, tables are written with ZSTD in the frozen ``TableSpec`` sort order,
and the summary is emitted as sorted JSON.
"""

# ruff: noqa: E402

from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import math
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import Enum
from pathlib import Path
from typing import Any, Final, cast

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import duckdb
from arthagraph_contracts import (
    FACT_INSTITUTIONAL_FLOWS_TABLE,
    FACT_TRADE_HSN_TABLE,
    META_PROVENANCE_TABLE,
    ConfidenceFlag,
    DataStatus,
    FactInstitutionalFlow,
    FactTradeHsn,
    LicenseId,
    MetaProvenance,
    ParseResult,
    TableSpec,
)

import adapters.amfi_monthly.parse as amfi_parse
import adapters.nsdl_fpi.parse as nsdl_parse
import adapters.tradestat_meidb.parse as tradestat_parse
from adapters.amfi_monthly.constants import ADAPTER_VERSION as AMFI_ADAPTER_VERSION
from adapters.amfi_monthly.constants import SOURCE_ID as AMFI_SOURCE_ID
from adapters.nsdl_fpi.constants import PARSER_VERSION as NSDL_PARSER_VERSION
from adapters.nsdl_fpi.constants import SOURCE_AUTHORITY as NSDL_SOURCE_AUTHORITY
from adapters.nsdl_fpi.constants import SOURCE_ID as NSDL_SOURCE_ID

DEFAULT_REGISTRY_DIR = REPO_ROOT / "registry"

TRADESTAT_SOURCE_ID: Final = "tradestat_meidb"
DEFAULT_PARSER_VERSION: Final = "0.1.0"

_MIN_DATETIME: Final = datetime.min.replace(tzinfo=UTC)
_STATUS_PRECEDENCE: Final[dict[DataStatus, int]] = {
    DataStatus.PROVISIONAL: 0,
    DataStatus.FINAL: 1,
    DataStatus.REVISED: 2,
}

SOURCE_AUTHORITY_FALLBACK: Final[dict[str, str]] = {
    NSDL_SOURCE_ID: NSDL_SOURCE_AUTHORITY,
    AMFI_SOURCE_ID: "Association of Mutual Funds in India",
    TRADESTAT_SOURCE_ID: "Directorate General of Commercial Intelligence and Statistics",
}
SOURCE_CONFIDENCE: Final[dict[str, ConfidenceFlag]] = {
    NSDL_SOURCE_ID: ConfidenceFlag.HIGH,
    AMFI_SOURCE_ID: ConfidenceFlag.HIGH,
    TRADESTAT_SOURCE_ID: ConfidenceFlag.RECONCILED,
}

_SHA256_RE = re.compile(r"^[a-f0-9]{64}$")
_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
_NSDL_FILENAME_RE = re.compile(
    r"FIIInvestSector_?(?P<month>[A-Za-z]+)(?P<day>\d{1,2})(?P<year>\d{4})\.html$",
    re.IGNORECASE,
)
_AMFI_FILENAME_RE = re.compile(
    r"am(?P<month>jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)"
    r"(?P<year>(?:19|20)\d{2})repo(?P<revised>revised)?",
    re.IGNORECASE,
)
_AMFI_YEAR_MONTH_RE = re.compile(
    r"(?P<year>(?:19|20)\d{2})[-_](?P<month>0[1-9]|1[0-2])",
    re.IGNORECASE,
)
_TRADESTAT_FILENAME_RE = re.compile(
    r"meidb_(?P<start>\d{4}-\d{2}-\d{2})_(?P<end>\d{4}-\d{2}-\d{2})\.json$"
)
_MONTH_NUMBERS: Final[dict[str, int]] = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "sept": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}


class StageBronzeError(RuntimeError):
    """Raised when a raw cache cannot be staged without guessing."""


class MissingSourceError(StageBronzeError):
    """Raised when a required adapter raw source has no usable artifact."""


@dataclass(frozen=True, slots=True)
class _NsdlArtifact:
    raw_path: Path
    metadata: Mapping[str, Any]
    period_end: date


@dataclass(frozen=True, slots=True)
class _AmfiArtifact:
    raw_path: Path
    metadata: Mapping[str, Any]
    period_end: date
    revised: bool


@dataclass(frozen=True, slots=True)
class _TradeStatArtifact:
    raw_path: Path
    metadata: Mapping[str, Any]
    period_end: date


@dataclass(frozen=True, slots=True)
class _StagedSource:
    source_id: str
    raw_path: Path
    period_end: date
    provenance: MetaProvenance
    result: ParseResult


# ---------------------------------------------------------------------------
# Small deterministic helpers
# ---------------------------------------------------------------------------


def _month_start(value: date) -> date:
    return date(value.year, value.month, 1)


def _month_end(value: date) -> date:
    return date(value.year, value.month, calendar.monthrange(value.year, value.month)[1])


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parser_git_sha(module: object) -> str:
    source = getattr(module, "__file__", None)
    if not isinstance(source, str) or not source:
        raise StageBronzeError(f"cannot locate parser source for {module!r}")
    return hashlib.sha256(Path(source).read_bytes()).hexdigest()[:40]


def _escape_sql_literal(value: str) -> str:
    return value.replace("'", "''")


def _sidecar_path(raw_path: Path) -> Path | None:
    candidates = (
        raw_path.with_name(raw_path.name + ".meta.json"),
        raw_path.with_name(raw_path.stem + ".meta.json"),
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _load_json_object(path: Path, subject: str) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise StageBronzeError(f"{subject}: cannot read {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise StageBronzeError(f"{subject}: invalid JSON in {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise StageBronzeError(f"{subject}: metadata root in {path} must be an object")
    return cast(dict[str, Any], payload)


def _required_string(
    metadata: Mapping[str, Any],
    key: str,
    *,
    source: str,
    path: Path,
) -> str:
    value = metadata.get(key)
    if not isinstance(value, str) or not value.strip():
        raise StageBronzeError(f"{source}: missing required metadata field {key!r} in {path.name}")
    return value.strip()


def _required_datetime(
    metadata: Mapping[str, Any],
    key: str,
    *,
    source: str,
    path: Path,
) -> datetime:
    raw = _required_string(metadata, key, source=source, path=path)
    try:
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise StageBronzeError(
            f"{source}: invalid ISO-8601 datetime in {key!r} for {path.name}: {raw!r}"
        ) from exc
    if value.tzinfo is None or value.utcoffset() is None:
        raise StageBronzeError(f"{source}: {key!r} must be timezone-aware for {path.name}")
    return value.astimezone(UTC)


def _required_date(
    metadata: Mapping[str, Any],
    key: str,
    *,
    source: str,
    path: Path,
) -> date:
    raw = metadata.get(key)
    if not isinstance(raw, str) or not raw.strip():
        raise StageBronzeError(f"{source}: missing required metadata field {key!r} in {path.name}")
    try:
        return date.fromisoformat(raw[:10])
    except ValueError as exc:
        raise StageBronzeError(
            f"{source}: invalid ISO-8601 date in {key!r} for {path.name}: {raw!r}"
        ) from exc


def _period_from_month(value: date) -> date:
    month = _month_start(value)
    return _month_end(month)


def _nsdl_period(raw_path: Path, metadata: Mapping[str, Any]) -> date:
    raw = metadata.get("period_end")
    if isinstance(raw, str) and raw.strip():
        try:
            return date.fromisoformat(raw[:10])
        except ValueError as exc:
            raise StageBronzeError(
                f"{NSDL_SOURCE_ID}: invalid period_end in {raw_path.name}.meta.json: {raw!r}"
            ) from exc

    match = _NSDL_FILENAME_RE.search(raw_path.name)
    if match is None:
        raise StageBronzeError(
            f"{NSDL_SOURCE_ID}: missing required metadata field 'period_end' in "
            f"{raw_path.name}.meta.json and no date in the filename"
        )
    month = _MONTH_NUMBERS.get(match.group("month").casefold()[:3])
    if month is None:
        raise StageBronzeError(f"{NSDL_SOURCE_ID}: unknown month in {raw_path.name}")
    try:
        return date(int(match.group("year")), month, int(match.group("day")))
    except ValueError as exc:
        raise StageBronzeError(f"{NSDL_SOURCE_ID}: invalid date in {raw_path.name}") from exc


def _amfi_period(raw_path: Path, metadata: Mapping[str, Any]) -> date:
    raw = metadata.get("period_month")
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = date.fromisoformat(raw[:10])
        except ValueError as exc:
            raise StageBronzeError(
                f"{AMFI_SOURCE_ID}: invalid period_month in {raw_path.name}: {raw!r}"
            ) from exc
        return _month_start(parsed)

    match = _AMFI_YEAR_MONTH_RE.search(raw_path.stem)
    if match is not None:
        return date(int(match.group("year")), int(match.group("month")), 1)

    match = _AMFI_FILENAME_RE.search(raw_path.stem)
    if match is not None:
        month = _MONTH_NUMBERS.get(match.group("month").casefold())
        if month is not None:
            return date(int(match.group("year")), month, 1)

    raise StageBronzeError(
        f"{AMFI_SOURCE_ID}: missing required metadata field 'period_month' in "
        f"{raw_path.name} and no month in the filename"
    )


def _tradestat_manifest_period(raw_path: Path, metadata: Mapping[str, Any]) -> date:
    files = metadata.get("files")
    if not isinstance(files, list) or not files:
        raise StageBronzeError(
            f"{TRADESTAT_SOURCE_ID}: manifest {raw_path.name} has no files array"
        )

    months: list[date] = []
    for entry in files:
        if not isinstance(entry, dict):
            continue
        raw = entry.get("period_month")
        if not isinstance(raw, str) or not raw.strip():
            continue
        try:
            parsed = date.fromisoformat(raw[:10])
        except ValueError as exc:
            raise StageBronzeError(
                f"{TRADESTAT_SOURCE_ID}: invalid period_month {raw!r} in {raw_path.name}"
            ) from exc
        months.append(_month_start(parsed))

    if not months:
        match = _TRADESTAT_FILENAME_RE.search(raw_path.name)
        if match is None:
            raise StageBronzeError(
                f"{TRADESTAT_SOURCE_ID}: manifest {raw_path.name} has no period_month "
                "and no date range in the filename"
            )
        try:
            return _month_end(date.fromisoformat(match.group("start")))
        except ValueError as exc:
            raise StageBronzeError(
                f"{TRADESTAT_SOURCE_ID}: invalid date range in {raw_path.name}"
            ) from exc

    first = min(months)
    last = max(months)
    if first != last:
        raise StageBronzeError(
            f"{TRADESTAT_SOURCE_ID}: manifest {raw_path.name} spans multiple months: "
            f"{first.isoformat()} to {last.isoformat()}"
        )
    return _month_end(last)


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


def _discover_nsdl(raw_dir: Path, snapshot: date) -> list[_NsdlArtifact]:
    directory = raw_dir / "nsdl_fpi"
    candidates: list[_NsdlArtifact] = []
    errors: list[StageBronzeError] = []
    for raw_path in sorted(directory.glob("*.html")) if directory.is_dir() else ():
        meta_path = _sidecar_path(raw_path)
        if meta_path is None:
            continue
        try:
            metadata = _load_json_object(meta_path, NSDL_SOURCE_ID)
            period_end = _nsdl_period(raw_path, metadata)
        except StageBronzeError as exc:
            errors.append(exc)
            continue
        candidates.append(
            _NsdlArtifact(
                raw_path=raw_path,
                metadata=metadata,
                period_end=period_end,
            )
        )

    if not candidates:
        if errors:
            raise errors[0]
        raise MissingSourceError(
            f"{NSDL_SOURCE_ID}: no *.html artifact with a sibling *.meta.json in {directory}"
        )

    eligible = [candidate for candidate in candidates if candidate.period_end <= snapshot]
    if not eligible:
        latest = max(candidate.period_end for candidate in candidates)
        raise MissingSourceError(
            f"{NSDL_SOURCE_ID}: no report on or before snapshot {snapshot.isoformat()}; "
            f"latest available is {latest.isoformat()}"
        )
    # Keep one report per period. Re-downloading the same report under another
    # name must not create duplicate provenance ids or duplicate fact rows.
    by_period: dict[date, _NsdlArtifact] = {}
    for candidate in sorted(eligible, key=lambda item: (item.period_end, item.raw_path.name)):
        by_period[candidate.period_end] = candidate
    return [by_period[period] for period in sorted(by_period)]


def _discover_amfi(raw_dir: Path, snapshot: date) -> list[_AmfiArtifact]:
    directory = raw_dir / "amfi_monthly"
    candidates: list[_AmfiArtifact] = []
    errors: list[StageBronzeError] = []
    raw_paths: Sequence[Path] = ()
    if directory.is_dir():
        raw_paths = tuple(
            sorted(
                path
                for path in directory.iterdir()
                if path.is_file() and path.suffix.casefold() in {".xls", ".xlsx"}
            )
        )

    for raw_path in raw_paths:
        meta_path = _sidecar_path(raw_path)
        metadata: dict[str, Any] = {}
        if meta_path is not None:
            try:
                metadata = _load_json_object(meta_path, AMFI_SOURCE_ID)
            except StageBronzeError as exc:
                errors.append(exc)
                continue
        try:
            month = _amfi_period(raw_path, metadata)
        except StageBronzeError as exc:
            errors.append(exc)
            continue
        revised = "revised" in raw_path.name.casefold() or metadata.get("is_revised") is True
        candidates.append(
            _AmfiArtifact(
                raw_path=raw_path,
                metadata=metadata,
                period_end=_period_from_month(month),
                revised=revised,
            )
        )

    if not candidates:
        if errors:
            raise errors[0]
        raise MissingSourceError(f"{AMFI_SOURCE_ID}: no *.xls or *.xlsx artifact in {directory}")

    eligible = [candidate for candidate in candidates if candidate.period_end <= snapshot]
    if not eligible:
        latest = max(candidate.period_end for candidate in candidates)
        raise MissingSourceError(
            f"{AMFI_SOURCE_ID}: no workbook on or before snapshot {snapshot.isoformat()}; "
            f"latest available is {latest.isoformat()}"
        )
    # Keep the best workbook per month: a revision wins over the original.
    by_period: dict[date, _AmfiArtifact] = {}
    for candidate in sorted(
        eligible,
        key=lambda item: (
            item.period_end,
            item.revised,
            item.raw_path.name,
        ),
    ):
        by_period[candidate.period_end] = candidate
    return [by_period[period] for period in sorted(by_period)]


def _discover_tradestat(raw_dir: Path, snapshot: date) -> list[_TradeStatArtifact]:
    directory = raw_dir / "tradestat_meidb"
    candidates: list[_TradeStatArtifact] = []
    errors: list[StageBronzeError] = []
    raw_paths: Sequence[Path] = ()
    if directory.is_dir():
        raw_paths = tuple(sorted(directory.glob("meidb_*.json")))

    for raw_path in raw_paths:
        try:
            metadata = _load_json_object(raw_path, TRADESTAT_SOURCE_ID)
            period_end = _tradestat_manifest_period(raw_path, metadata)
        except StageBronzeError as exc:
            errors.append(exc)
            continue
        candidates.append(
            _TradeStatArtifact(
                raw_path=raw_path,
                metadata=metadata,
                period_end=period_end,
            )
        )

    if not candidates:
        if errors:
            raise errors[0]
        raise MissingSourceError(f"{TRADESTAT_SOURCE_ID}: no meidb_*.json manifest in {directory}")

    eligible = [candidate for candidate in candidates if candidate.period_end <= snapshot]
    if not eligible:
        latest = max(candidate.period_end for candidate in candidates)
        raise MissingSourceError(
            f"{TRADESTAT_SOURCE_ID}: no manifest on or before snapshot {snapshot.isoformat()}; "
            f"latest available is {latest.isoformat()}"
        )
    # One manifest per month keeps provenance ids unique when a re-fetch writes
    # a second copy of the same month under a different file name.
    by_period: dict[date, _TradeStatArtifact] = {}
    for candidate in sorted(eligible, key=lambda item: (item.period_end, item.raw_path.name)):
        by_period[candidate.period_end] = candidate
    return [by_period[period] for period in sorted(by_period)]


# ---------------------------------------------------------------------------
# Provenance
# ---------------------------------------------------------------------------


def _verified_payload_hash(
    raw_path: Path,
    metadata: Mapping[str, Any],
    keys: Sequence[str],
    *,
    source: str,
) -> str:
    expected: str | None = None
    for key in keys:
        raw = metadata.get(key)
        if isinstance(raw, str) and raw.strip():
            expected = raw.strip().casefold()
            break
    if expected is None:
        joined = " or ".join(repr(key) for key in keys)
        raise StageBronzeError(
            f"{source}: missing required metadata field {joined} for {raw_path.name}"
        )
    if _SHA256_RE.fullmatch(expected) is None:
        raise StageBronzeError(
            f"{source}: metadata digest for {raw_path.name} is not 64 lowercase hex characters"
        )
    actual = _sha256_file(raw_path)
    if actual != expected:
        raise StageBronzeError(
            f"{source}: raw payload digest mismatch for {raw_path.name}: "
            f"sidecar says {expected}, file is {actual}"
        )
    return actual


def _license_from_metadata(
    metadata: Mapping[str, Any],
    *,
    source: str,
    path: Path,
) -> LicenseId:
    raw = metadata.get("license_spdx_or_id")
    if not isinstance(raw, str) or not raw.strip():
        raise StageBronzeError(
            f"{source}: missing required metadata field 'license_spdx_or_id' in {path.name}"
        )
    try:
        return LicenseId(raw.strip())
    except ValueError as exc:
        raise StageBronzeError(f"{source}: unsupported license id {raw!r} in {path.name}") from exc


def _parser_version_from_metadata(
    metadata: Mapping[str, Any],
    fallback: str,
    *,
    source: str,
    path: Path,
) -> str:
    raw = metadata.get("parser_version")
    if raw is None:
        return fallback
    if not isinstance(raw, str) or _SEMVER_RE.fullmatch(raw.strip()) is None:
        raise StageBronzeError(
            f"{source}: parser_version in {path.name} must be semver, got {raw!r}"
        )
    return raw.strip()


def _confidence_from_metadata(
    metadata: Mapping[str, Any],
    default: ConfidenceFlag,
    *,
    source: str,
    path: Path,
) -> ConfidenceFlag:
    raw = metadata.get("confidence_flag")
    if raw is None:
        return default
    try:
        return ConfidenceFlag(raw)
    except ValueError as exc:
        raise StageBronzeError(f"{source}: unknown confidence_flag {raw!r} in {path.name}") from exc


def _build_provenance(
    *,
    source: str,
    raw_path: Path,
    metadata: Mapping[str, Any],
    provenance_id: str,
    payload_sha256: str,
    parser_module: object,
    parser_version_fallback: str,
) -> MetaProvenance:
    authority = metadata.get("source_authority")
    if not isinstance(authority, str) or not authority.strip():
        authority = SOURCE_AUTHORITY_FALLBACK[source]
    portal = metadata.get("source_url")
    if not isinstance(portal, str) or not portal.strip():
        portal = metadata.get("portal")
    if not isinstance(portal, str) or not portal.strip():
        raise StageBronzeError(
            f"{source}: missing required metadata field 'source_url' (or 'portal') "
            f"for {raw_path.name}"
        )
    try:
        return MetaProvenance(
            provenance_id=provenance_id,
            source_authority=authority.strip(),
            source_portal=portal.strip(),
            license_spdx_or_id=_license_from_metadata(
                metadata,
                source=source,
                path=raw_path,
            ),
            retrieved_at_utc=_required_datetime(
                metadata,
                "retrieved_at_utc",
                source=source,
                path=raw_path,
            ),
            upstream_updated_date=_required_date(
                metadata,
                "upstream_updated_date",
                source=source,
                path=raw_path,
            ),
            raw_payload_sha256=payload_sha256,
            parser_git_sha=_parser_git_sha(parser_module),
            parser_version=_parser_version_from_metadata(
                metadata,
                parser_version_fallback,
                source=source,
                path=raw_path,
            ),
            confidence_flag=_confidence_from_metadata(
                metadata,
                SOURCE_CONFIDENCE[source],
                source=source,
                path=raw_path,
            ),
        )
    except ValueError as exc:
        raise StageBronzeError(
            f"{source}: invalid provenance metadata for {raw_path.name}: {exc}"
        ) from exc


def _nsdl_provenance(artifact: _NsdlArtifact) -> MetaProvenance:
    return _build_provenance(
        source=NSDL_SOURCE_ID,
        raw_path=artifact.raw_path,
        metadata=artifact.metadata,
        provenance_id=f"prov:nsdl_live:{artifact.period_end.isoformat()}",
        payload_sha256=_verified_payload_hash(
            artifact.raw_path,
            artifact.metadata,
            ("raw_payload_sha256", "sha256"),
            source=NSDL_SOURCE_ID,
        ),
        parser_module=nsdl_parse,
        parser_version_fallback=NSDL_PARSER_VERSION,
    )


def _amfi_provenance(artifact: _AmfiArtifact) -> MetaProvenance:
    return _build_provenance(
        source=AMFI_SOURCE_ID,
        raw_path=artifact.raw_path,
        metadata=artifact.metadata,
        provenance_id=f"prov:amfi_live:{artifact.period_end.isoformat()}",
        payload_sha256=_verified_payload_hash(
            artifact.raw_path,
            artifact.metadata,
            ("raw_payload_sha256", "sha256"),
            source=AMFI_SOURCE_ID,
        ),
        parser_module=amfi_parse,
        parser_version_fallback=AMFI_ADAPTER_VERSION,
    )


def _verify_manifest_files(artifact: _TradeStatArtifact) -> None:
    files = artifact.metadata.get("files")
    if not isinstance(files, list):
        return
    for entry in files:
        if not isinstance(entry, dict):
            continue
        raw_path = entry.get("path")
        expected = entry.get("sha256")
        if not isinstance(raw_path, str) or not isinstance(expected, str):
            continue
        page_path = artifact.raw_path.parent / raw_path
        if not page_path.is_file():
            raise StageBronzeError(
                f"{TRADESTAT_SOURCE_ID}: manifest references missing page {raw_path}"
            )
        actual = _sha256_file(page_path)
        if actual != expected.strip().casefold():
            raise StageBronzeError(
                f"{TRADESTAT_SOURCE_ID}: page digest mismatch for {raw_path}: "
                f"manifest says {expected}, file is {actual}"
            )


def _tradestat_provenance(artifact: _TradeStatArtifact) -> MetaProvenance:
    _verify_manifest_files(artifact)
    payload_sha256 = _sha256_file(artifact.raw_path)
    return _build_provenance(
        source=TRADESTAT_SOURCE_ID,
        raw_path=artifact.raw_path,
        metadata=artifact.metadata,
        provenance_id=f"prov:tradestat_live:{artifact.period_end:%Y-%m}",
        payload_sha256=payload_sha256,
        parser_module=tradestat_parse,
        parser_version_fallback=DEFAULT_PARSER_VERSION,
    )


# ---------------------------------------------------------------------------
# Parsing and staging
# ---------------------------------------------------------------------------


def _parse_source(
    *,
    source: str,
    raw_path: Path,
    provenance_id: str,
    registry_path: Path | None = None,
) -> ParseResult:
    try:
        if source == NSDL_SOURCE_ID:
            if registry_path is None:
                raise StageBronzeError(f"{source}: a sector registry is required")
            result = nsdl_parse.parse_report(
                raw_path,
                provenance_id,
                sector_registry=registry_path,
            )
        elif source == AMFI_SOURCE_ID:
            result = amfi_parse.parse_workbook(raw_path, provenance_id)
        elif source == TRADESTAT_SOURCE_ID:
            result = tradestat_parse.parse_artifact(raw_path, provenance_id)
        else:
            raise StageBronzeError(f"unsupported source id: {source!r}")
    except StageBronzeError:
        raise
    except Exception as exc:
        raise StageBronzeError(f"{source}: failed to parse {raw_path}: {exc}") from exc

    if result.provenance_id != provenance_id:
        raise StageBronzeError(
            f"{source}: parser returned provenance {result.provenance_id!r}, "
            f"expected {provenance_id!r}"
        )
    return result


def _stage_nsdl(
    artifact: _NsdlArtifact,
    *,
    registry_path: Path,
) -> _StagedSource:
    provenance = _nsdl_provenance(artifact)
    result = _parse_source(
        source=NSDL_SOURCE_ID,
        raw_path=artifact.raw_path,
        provenance_id=provenance.provenance_id,
        registry_path=registry_path,
    )
    return _StagedSource(
        source_id=NSDL_SOURCE_ID,
        raw_path=artifact.raw_path,
        period_end=artifact.period_end,
        provenance=provenance,
        result=result,
    )


def _stage_amfi(artifact: _AmfiArtifact) -> _StagedSource:
    provenance = _amfi_provenance(artifact)
    result = _parse_source(
        source=AMFI_SOURCE_ID,
        raw_path=artifact.raw_path,
        provenance_id=provenance.provenance_id,
    )
    return _StagedSource(
        source_id=AMFI_SOURCE_ID,
        raw_path=artifact.raw_path,
        period_end=artifact.period_end,
        provenance=provenance,
        result=result,
    )


def _stage_tradestat(artifact: _TradeStatArtifact) -> _StagedSource:
    provenance = _tradestat_provenance(artifact)
    result = _parse_source(
        source=TRADESTAT_SOURCE_ID,
        raw_path=artifact.raw_path,
        provenance_id=provenance.provenance_id,
    )
    return _StagedSource(
        source_id=TRADESTAT_SOURCE_ID,
        raw_path=artifact.raw_path,
        period_end=artifact.period_end,
        provenance=provenance,
        result=result,
    )


def _filter_rows(
    staged: _StagedSource,
    snapshot: date,
) -> tuple[tuple[FactInstitutionalFlow, ...], tuple[FactTradeHsn, ...]]:
    flows: list[FactInstitutionalFlow] = []
    trades: list[FactTradeHsn] = []
    for row in staged.result.rows:
        if isinstance(row, FactInstitutionalFlow):
            if row.period_end_date <= snapshot:
                flows.append(row)
        elif isinstance(row, FactTradeHsn):
            if row.period_month <= _month_start(snapshot):
                trades.append(row)
        else:
            raise StageBronzeError(
                f"{staged.source_id}: unsupported fact type {type(row).__name__}"
            )
    return tuple(flows), tuple(trades)


def _flow_sort_key(row: FactInstitutionalFlow) -> tuple[Any, ...]:
    return (
        row.period_end_date,
        row.source_id,
        row.canonical_sector_id,
        row.instrument_class.value,
    )


def _trade_sort_key(row: FactTradeHsn) -> tuple[Any, ...]:
    return (
        row.period_month,
        row.hs_taxonomy.value,
        row.hsn_code,
        row.flow_direction.value,
        row.partner_iso2,
    )


def _flow_primary_key(row: FactInstitutionalFlow) -> tuple[Any, ...]:
    return (
        row.period_end_date,
        row.source_id,
        row.canonical_sector_id,
        row.instrument_class.value,
    )


def _trade_primary_key(row: FactTradeHsn) -> tuple[Any, ...]:
    return (
        row.hs_taxonomy.value,
        row.hsn_code,
        row.partner_iso2,
        row.period_month,
        row.flow_direction.value,
    )


def _assert_unique(keys: Sequence[tuple[Any, ...]], *, table: str) -> None:
    seen: set[tuple[Any, ...]] = set()
    duplicates: list[tuple[Any, ...]] = []
    for key in keys:
        if key in seen:
            duplicates.append(key)
        seen.add(key)
    if duplicates:
        raise StageBronzeError(
            f"{table}: duplicate primary keys after staging: "
            + ", ".join(repr(key) for key in sorted(duplicates)[:5])
        )


def _dedupe_rows[RowT](
    rows: Sequence[RowT],
    *,
    key: Callable[[RowT], tuple[Any, ...]],
    provenance_id: Callable[[RowT], str],
    status: Callable[[RowT], DataStatus],
    freshness: Mapping[str, tuple[date, datetime, str]],
) -> tuple[list[RowT], list[tuple[Any, ...]]]:
    """Keep one row per primary key, preferring the strongest revision status.

    Overlapping snapshots can repeat a fact key. A ``(R)`` revised row always
    beats an ``(F)`` final row for the same key, then the winner is deterministic
    by latest upstream update date, retrieval time, and provenance id.
    """
    winners: dict[tuple[Any, ...], RowT] = {}
    duplicates: list[tuple[Any, ...]] = []
    for row in rows:
        row_key = key(row)
        current = winners.get(row_key)
        if current is None:
            winners[row_key] = row
            continue
        duplicates.append(row_key)
        row_rank = (
            _STATUS_PRECEDENCE.get(status(row), 0),
            *freshness.get(provenance_id(row), (date.min, _MIN_DATETIME, "")),
        )
        current_rank = (
            _STATUS_PRECEDENCE.get(status(current), 0),
            *freshness.get(provenance_id(current), (date.min, _MIN_DATETIME, "")),
        )
        if row_rank > current_rank:
            winners[row_key] = row
    return list(winners.values()), duplicates


def _cell(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    return value


def _model_row(model: Any, table: TableSpec) -> dict[str, Any]:
    payload = model.model_dump(by_alias=True)
    return {column.name: _cell(payload[column.name]) for column in table.columns}


def _create_table(connection: duckdb.DuckDBPyConnection, table: TableSpec) -> None:
    columns = ", ".join(f'"{column.name}" {column.duckdb_type}' for column in table.columns)
    connection.execute(f'CREATE TABLE "{table.name}" ({columns})')


def _insert_rows(
    connection: duckdb.DuckDBPyConnection,
    table: TableSpec,
    rows: Sequence[Mapping[str, Any]],
) -> None:
    if not rows:
        return
    columns = ", ".join(f'"{column.name}"' for column in table.columns)
    placeholders = ", ".join("?" for _ in table.columns)
    values = [[row[column.name] for column in table.columns] for row in rows]
    connection.executemany(
        f'INSERT INTO "{table.name}" ({columns}) VALUES ({placeholders})',  # noqa: S608
        values,
    )


def _write_table(
    connection: duckdb.DuckDBPyConnection,
    table: TableSpec,
    rows: Sequence[Mapping[str, Any]],
    out_dir: Path,
) -> int:
    _create_table(connection, table)
    _insert_rows(connection, table, rows)
    count = connection.execute(
        f'SELECT count(*) FROM "{table.name}"'  # noqa: S608
    ).fetchone()
    if count is None:
        raise StageBronzeError(f"{table.name}: cannot count staged rows")

    target = out_dir / f"{table.name}.parquet"
    temporary = target.with_name(f".{target.name}.tmp")
    temporary.unlink(missing_ok=True)
    select_sql = ", ".join(f'"{column.name}"' for column in table.columns)
    sort_sql = ", ".join(f'"{key}"' for key in table.sort_keys)
    connection.execute(
        f'COPY (SELECT {select_sql} FROM "{table.name}" ORDER BY {sort_sql}) '  # noqa: S608
        f"TO '{_escape_sql_literal(str(temporary))}' "
        "(FORMAT PARQUET, COMPRESSION ZSTD)"
    )
    temporary.replace(target)
    return int(count[0])


def _build_published_totals(
    staged: Sequence[_StagedSource],
    snapshot: date,
) -> list[dict[str, Any]]:
    totals: list[dict[str, Any]] = []
    seen: set[tuple[str, date, str]] = set()
    for source in staged:
        for key in sorted(source.result.published_grand_totals):
            period_end = source.period_end
            if period_end > snapshot:
                continue
            identity = (source.source_id, period_end, key)
            if identity in seen:
                raise StageBronzeError(
                    f"{source.source_id}: duplicate published total {key!r} "
                    f"for {period_end.isoformat()}"
                )
            seen.add(identity)
            value = float(source.result.published_grand_totals[key])
            if not math.isfinite(value):
                raise StageBronzeError(
                    f"{source.source_id}: non-finite published total {key!r} "
                    f"for {period_end.isoformat()}"
                )
            totals.append(
                {
                    "source_id": source.source_id,
                    "period_end_date": period_end.isoformat(),
                    "key": key,
                    "value": value,
                    "provenance_id": source.provenance.provenance_id,
                }
            )
    totals.sort(key=lambda row: (row["source_id"], row["period_end_date"], row["key"]))
    return totals


def _write_json(path: Path, payload: Any) -> None:
    text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def stage_bronze(
    raw_dir: Path | str,
    out_dir: Path | str,
    registry_dir: Path | str,
    snapshot: date,
    *,
    allow_missing_source: bool = False,
) -> dict[str, Any]:
    """Stage adapter downloads into the pipeline Bronze contract.

    ``snapshot`` is an inclusive data cutoff. Every artifact at or before the
    cutoff is aggregated for each source, so a restored raw archive builds a
    multi-period history instead of only the latest snapshot. Every fact row is
    filtered to the cutoff, and duplicate primary keys across overlapping
    snapshots are resolved deterministically in favour of the freshest
    provenance. Missing sources raise :class:`MissingSourceError` unless
    ``allow_missing_source`` is true, in which case they are skipped and reported
    in the summary warnings.
    """

    raw_root = Path(raw_dir)
    output_root = Path(out_dir)
    registry_path = Path(registry_dir) / "sectors.yaml"
    staging_warnings: list[str] = []
    staged: list[_StagedSource] = []

    discoverers = (
        (NSDL_SOURCE_ID, lambda: _discover_nsdl(raw_root, snapshot)),
        (AMFI_SOURCE_ID, lambda: _discover_amfi(raw_root, snapshot)),
        (TRADESTAT_SOURCE_ID, lambda: _discover_tradestat(raw_root, snapshot)),
    )
    for source_id, discover in discoverers:
        try:
            artifacts = discover()
        except MissingSourceError as exc:
            if not allow_missing_source:
                raise
            staging_warnings.append(f"skipped missing source: {exc}")
            continue
        for artifact in artifacts:
            if source_id == NSDL_SOURCE_ID:
                staged.append(
                    _stage_nsdl(
                        cast(_NsdlArtifact, artifact),
                        registry_path=registry_path,
                    )
                )
            elif source_id == AMFI_SOURCE_ID:
                staged.append(_stage_amfi(cast(_AmfiArtifact, artifact)))
            else:
                staged.append(_stage_tradestat(cast(_TradeStatArtifact, artifact)))

    flows: list[FactInstitutionalFlow] = []
    trades: list[FactTradeHsn] = []
    source_warnings: list[str] = list(staging_warnings)
    for source in staged:
        source_flows, source_trades = _filter_rows(source, snapshot)
        dropped = len(source.result.rows) - len(source_flows) - len(source_trades)
        if dropped:
            source_warnings.append(
                f"{source.source_id}: dropped {dropped} row(s) after snapshot "
                f"{snapshot.isoformat()}"
            )
        flows.extend(source_flows)
        trades.extend(source_trades)
        source_warnings.extend(
            f"{source.source_id}: {warning}" for warning in source.result.warnings
        )

    freshness = {
        source.provenance.provenance_id: (
            source.provenance.upstream_updated_date,
            source.provenance.retrieved_at_utc,
            source.provenance.provenance_id,
        )
        for source in staged
    }
    flows, flow_duplicates = _dedupe_rows(
        flows,
        key=_flow_primary_key,
        provenance_id=lambda row: row.provenance_id,
        status=lambda row: row.data_status,
        freshness=freshness,
    )
    trades, trade_duplicates = _dedupe_rows(
        trades,
        key=_trade_primary_key,
        provenance_id=lambda row: row.provenance_id,
        status=lambda row: row.data_status,
        freshness=freshness,
    )
    if flow_duplicates:
        source_warnings.append(
            f"fact_institutional_flows: dropped {len(flow_duplicates)} duplicate primary "
            "key(s) from overlapping snapshots; "
            + ", ".join(repr(key) for key in sorted(flow_duplicates)[:5])
        )
    if trade_duplicates:
        source_warnings.append(
            f"fact_trade_hsn: dropped {len(trade_duplicates)} duplicate primary "
            "key(s) from overlapping snapshots; "
            + ", ".join(repr(key) for key in sorted(trade_duplicates)[:5])
        )

    flows.sort(key=_flow_sort_key)
    trades.sort(key=_trade_sort_key)
    _assert_unique([_flow_primary_key(row) for row in flows], table="fact_institutional_flows")
    _assert_unique([_trade_primary_key(row) for row in trades], table="fact_trade_hsn")
    _assert_unique(
        [(source.provenance.provenance_id,) for source in staged],
        table="meta_provenance",
    )

    provenance_rows = [
        _model_row(source.provenance, META_PROVENANCE_TABLE)
        for source in sorted(staged, key=lambda item: item.provenance.provenance_id)
    ]
    flow_rows = [_model_row(row, FACT_INSTITUTIONAL_FLOWS_TABLE) for row in flows]
    trade_rows = [_model_row(row, FACT_TRADE_HSN_TABLE) for row in trades]

    output_root.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    connection = duckdb.connect()
    try:
        connection.execute("SET threads = 1")
        connection.execute("SET preserve_insertion_order = true")
        connection.execute("SET TimeZone = 'UTC'")
        counts[FACT_INSTITUTIONAL_FLOWS_TABLE.name] = _write_table(
            connection,
            FACT_INSTITUTIONAL_FLOWS_TABLE,
            flow_rows,
            output_root,
        )
        counts[FACT_TRADE_HSN_TABLE.name] = _write_table(
            connection,
            FACT_TRADE_HSN_TABLE,
            trade_rows,
            output_root,
        )
        counts[META_PROVENANCE_TABLE.name] = _write_table(
            connection,
            META_PROVENANCE_TABLE,
            provenance_rows,
            output_root,
        )
    finally:
        connection.close()

    totals = _build_published_totals(staged, snapshot)
    _write_json(output_root / "published_grand_totals.json", totals)

    sources_summary: dict[str, Any] = {}
    for source in sorted(
        staged,
        key=lambda item: (item.source_id, item.period_end, item.provenance.provenance_id),
    ):
        source_flows, source_trades = _filter_rows(source, snapshot)
        entry = sources_summary.setdefault(
            source.source_id,
            {"artifacts": [], "period_end_dates": [], "provenance_ids": []},
        )
        entry["artifacts"].append(
            {
                "period_end_date": source.period_end.isoformat(),
                "provenance_id": source.provenance.provenance_id,
                "raw_path": str(source.raw_path),
                "rows": len(source_flows) + len(source_trades),
                "skipped_row_count": source.result.skipped_row_count,
                "warnings": sorted(source.result.warnings),
            }
        )
        entry["period_end_dates"].append(source.period_end.isoformat())
        entry["provenance_ids"].append(source.provenance.provenance_id)
    for entry in sources_summary.values():
        entry["artifact_count"] = len(entry["artifacts"])

    summary: dict[str, Any] = {
        "counts": counts,
        "provenance_ids": sorted(row["provenance_id"] for row in provenance_rows),
        "snapshot": snapshot.isoformat(),
        "sources": sources_summary,
        "totals_count": len(totals),
        "warnings": sorted(dict.fromkeys(source_warnings)),
    }
    return summary


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Stage downloaded NSDL, AMFI, and TradeStat raw artifacts into the "
            "pipeline Bronze Parquet contract."
        )
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        required=True,
        help="Raw cache root containing nsdl_fpi/, amfi_monthly/, and tradestat_meidb/.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        required=True,
        help="Destination directory for the three Bronze Parquet tables and totals JSON.",
    )
    parser.add_argument(
        "--registry-dir",
        type=Path,
        default=DEFAULT_REGISTRY_DIR,
        help="Registry directory containing sectors.yaml (default: repository registry/).",
    )
    parser.add_argument(
        "--snapshot",
        type=date.fromisoformat,
        required=True,
        help="Inclusive data cutoff as YYYY-MM-DD.",
    )
    parser.add_argument(
        "--allow-missing-source",
        action="store_true",
        help="Warn and skip a source with no usable artifact instead of failing.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        summary = stage_bronze(
            raw_dir=args.raw_dir,
            out_dir=args.out_dir,
            registry_dir=args.registry_dir,
            snapshot=args.snapshot,
            allow_missing_source=args.allow_missing_source,
        )
    except StageBronzeError as exc:
        print(json.dumps({"error": str(exc), "ok": False}, sort_keys=True), file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
