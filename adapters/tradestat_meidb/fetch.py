"""Fetch MoCI TradeStat MEIDB monthly 8-digit ITC-HS pages.

The portal protects its POST forms with a Laravel CSRF token. This module opens
one :class:`httpx.Client` per fetch run, keeps the session cookies, and adopts
the fresh token the portal embeds in every response. The portal regenerates the
session after each ``POST``, so replaying the previous token would cost a
rejected request, a retry backoff, and an extra token ``GET`` before every page;
the response token keeps each ``POST`` first-try. When a response carries no
token the cache is cleared so the next page mints one with a ``GET`` instead of
replaying a token the portal has already rotated. Requests are spaced at least
four seconds apart with a small jitter and use the explicit :data:`FETCH_TIMEOUT`
socket timeout. Downloads are resumable through a checkpoint file and are
recorded in a deterministic JSON manifest that
:mod:`adapters.tradestat_meidb.parse` consumes. Every finished task prints one
flushed progress line to stderr.

Live network calls belong only in ``just probe`` or an explicit operator run.
Unit tests use ``httpx.MockTransport`` and never touch the portal.
"""

from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import secrets
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, ClassVar

import httpx
import yaml
from arthagraph_contracts.models import (
    AdapterProtocol,
    Cadence,
    FetchPeriod,
    FlowDirection,
    LicenseId,
    ParseResult,
    RawArtifact,
    normalize_hsn_code,
)
from selectolax.lexbor import LexborHTMLParser

from .parse import PortalStamp, ReportKind, parse_artifact, parse_portal_stamp

type MappingLike = dict[str, Any]

PORTAL_BASE = "https://tradestat.commerce.gov.in/"
MEIDB_ROOT = f"{PORTAL_BASE}meidb/"
EXPORT_ENDPOINT = f"{MEIDB_ROOT}commoditywise_export"
IMPORT_ENDPOINT = f"{MEIDB_ROOT}commoditywise_import"
PARTNER_EXPORT_ENDPOINT = f"{MEIDB_ROOT}commodity_wise_all_countries_export"
PARTNER_IMPORT_ENDPOINT = f"{MEIDB_ROOT}commodity_wise_all_countries_import"

DEFAULT_USER_AGENT = (
    "ArthaGraph/0.1 (+https://github.com/cryptus-neoxys/arthagraph; data@arthagraph.in)"
)
FETCH_TIMEOUT = httpx.Timeout(connect=15.0, read=45.0, write=15.0, pool=15.0)
MANIFEST_SCHEMA = "arthagraph.tradestat_meidb.manifest.v1"
CHECKPOINT_SCHEMA = "arthagraph.tradestat_meidb.checkpoint.v1"
DEFAULT_REGISTRY_DIR = Path(__file__).resolve().parents[2] / "registry"
HSN_MAPPINGS_DIRNAME = "hsn_to_entity"
GEO_BLOCK_STATUSES = frozenset({401, 403, 451})
TRANSIENT_STATUSES = frozenset({408, 425, 429})
_CSRF_MARKERS = (
    "csrf token mismatch",
    "tokenmismatch",
    "page expired",
)
_GEO_MARKERS = (
    "access denied",
    "blocked",
    "geographic restriction",
    "geo-block",
    "not available in your country",
    "outside india",
    "restricted country",
)
_REPORT_FORM_VALUES = {
    ReportKind.VALUE_USD_MN: "1",
    ReportKind.QUANTITY: "2",
    ReportKind.VALUE_INR_CR: "3",
}
_WORLD_REPORT_FIELDS = {
    FlowDirection.EXPORT: ("ddMonth", "ddYear", "ddCommodityLevel", "ddReportVal", "ddReportYear"),
    FlowDirection.IMPORT: (
        "imddMonth",
        "imddYear",
        "imddCommodityLevel",
        "imddReportVal",
        "imddReportYear",
    ),
}
_PARTNER_REPORT_FIELDS = {
    FlowDirection.EXPORT: (
        "cwacexHSCODE",
        "cwacexMonth",
        "cwacexYear",
        "cwacexReportVal",
        "cwacexReportYear",
    ),
    FlowDirection.IMPORT: (
        "cwacimHSCODE",
        "cwacimMonth",
        "cwacimYear",
        "cwacimReportVal",
        "cwacimReportYear",
    ),
}
_WORLD_ENDPOINTS = {
    FlowDirection.EXPORT: EXPORT_ENDPOINT,
    FlowDirection.IMPORT: IMPORT_ENDPOINT,
}
_PARTNER_ENDPOINTS = {
    FlowDirection.EXPORT: PARTNER_EXPORT_ENDPOINT,
    FlowDirection.IMPORT: PARTNER_IMPORT_ENDPOINT,
}


class TradeStatFetchError(RuntimeError):
    """Base error for a failed TradeStat fetch."""


class PortalAccessBlockedError(TradeStatFetchError):
    """The portal rejected the request as blocked or geo-restricted."""


class PortalEndpointError(TradeStatFetchError):
    """The portal responded with an unexpected HTTP status."""


def load_registry_hsn_codes(registry_dir: Path | None = None) -> tuple[str, ...]:
    """Return the sorted, de-duplicated HSN codes mapped in the registry.

    Reads every top-level ``hsn_to_entity/*.yaml`` file under ``registry_dir``
    and collects the ``hsn_code`` value of each row in the top-level
    ``mappings`` list. Drafts live in ``hsn_to_entity/drafts/`` and are ignored
    because only top-level files are globbed.

    Codes are normalised with
    :func:`arthagraph_contracts.models.normalize_hsn_code`, so short codes are
    zero-padded to eight digits. Values that cannot become an eight-digit code
    raise :class:`ValueError` with the offending file and row.
    """

    root = Path(registry_dir) if registry_dir is not None else DEFAULT_REGISTRY_DIR
    mappings_dir = root / HSN_MAPPINGS_DIRNAME
    if not mappings_dir.is_dir():
        raise ValueError(f"registry HSN mappings directory not found: {mappings_dir}")

    codes: set[str] = set()
    for path in sorted(mappings_dir.glob("*.yaml")):
        try:
            document = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise ValueError(f"{path}: invalid YAML: {exc}") from exc
        if not isinstance(document, dict) or not isinstance(document.get("mappings"), list):
            raise ValueError(f"{path}: expected a top-level 'mappings' list")
        for index, mapping in enumerate(document["mappings"]):
            if not isinstance(mapping, dict):
                raise ValueError(f"{path}: mappings[{index}] must be a mapping")
            raw = mapping.get("hsn_code")
            if not isinstance(raw, str):
                raise ValueError(
                    f"{path}: mappings[{index}] hsn_code must be a string, got {type(raw).__name__}"
                )
            try:
                code = normalize_hsn_code(raw)
            except ValueError as exc:
                raise ValueError(f"{path}: mappings[{index}] {exc}") from exc
            if len(code) != 8:
                raise ValueError(f"{path}: mappings[{index}] HSN code {raw!r} is not eight digits")
            codes.add(code)

    if not codes:
        raise ValueError(f"no HSN codes found in {mappings_dir}/*.yaml")
    return tuple(sorted(codes))


@dataclass(frozen=True, slots=True)
class FetchConfig:
    """Operator-tunable fetch behaviour. Defaults are the production values."""

    polite_delay_seconds: float = 4.0
    jitter_seconds: float = 1.0
    max_retries: int = 2
    user_agent: str = DEFAULT_USER_AGENT
    flows: tuple[FlowDirection, ...] = (FlowDirection.EXPORT, FlowDirection.IMPORT)
    reports: tuple[ReportKind, ...] = (
        ReportKind.VALUE_USD_MN,
        ReportKind.VALUE_INR_CR,
        ReportKind.QUANTITY,
    )
    include_world_pages: bool = True
    partner_hsn_codes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _FetchTask:
    endpoint: str
    payload: tuple[tuple[str, str], ...]
    flow_direction: FlowDirection
    period_month: date
    report: ReportKind
    page_kind: str
    hsn_code: str | None = None

    @property
    def key(self) -> str:
        parts = [
            self.flow_direction.value,
            self.period_month.isoformat(),
            self.report.value,
            self.page_kind,
        ]
        if self.hsn_code is not None:
            parts.append(self.hsn_code)
        return ":".join(parts)

    @property
    def filename(self) -> str:
        stem = "_".join(
            (
                "meidb",
                self.flow_direction.value,
                self.period_month.isoformat(),
                self.report.value,
                self.page_kind,
            )
        )
        if self.hsn_code is not None:
            stem = f"{stem}_{self.hsn_code}"
        return f"{stem}.html"


def _month_sequence(start: date, end: date) -> tuple[date, ...]:
    if end < start:
        raise ValueError("fetch period end must be on or after start")
    first = date(start.year, start.month, 1)
    last = date(end.year, end.month, 1)
    months: list[date] = []
    cursor = first
    while cursor <= last:
        months.append(cursor)
        if cursor.month == 12:
            cursor = date(cursor.year + 1, 1, 1)
        else:
            cursor = date(cursor.year, cursor.month + 1, 1)
    return tuple(months)


def _world_payload(
    flow: FlowDirection, month: date, report: ReportKind
) -> tuple[tuple[str, str], ...]:
    month_field, year_field, level_field, report_field, report_year_field = _WORLD_REPORT_FIELDS[
        flow
    ]
    return (
        (month_field, str(month.month)),
        (year_field, str(month.year)),
        (level_field, "8"),
        (report_field, _REPORT_FORM_VALUES[report]),
        (report_year_field, "2"),
        ("comlev", "all"),
    )


def _partner_payload(
    flow: FlowDirection,
    month: date,
    report: ReportKind,
    hsn_code: str,
) -> tuple[tuple[str, str], ...]:
    hsn_field, month_field, year_field, report_field, report_year_field = _PARTNER_REPORT_FIELDS[
        flow
    ]
    return (
        (hsn_field, hsn_code),
        (month_field, str(month.month)),
        (year_field, str(month.year)),
        (report_field, _REPORT_FORM_VALUES[report]),
        (report_year_field, "2"),
    )


def _tasks_for_period(period: FetchPeriod, config: FetchConfig) -> tuple[_FetchTask, ...]:
    if period.cadence is not Cadence.MONTHLY:
        raise ValueError("tradestat_meidb only supports monthly periods")
    if not config.include_world_pages and not config.partner_hsn_codes:
        raise ValueError("nothing to fetch: enable world pages or configure partner HS codes")
    months = _month_sequence(period.start, period.end)
    tasks: list[_FetchTask] = []
    for month in months:
        for flow in config.flows:
            for report in config.reports:
                if config.include_world_pages:
                    tasks.append(
                        _FetchTask(
                            endpoint=_WORLD_ENDPOINTS[flow],
                            payload=_world_payload(flow, month, report),
                            flow_direction=flow,
                            period_month=month,
                            report=report,
                            page_kind="world",
                        )
                    )
                for hsn_code in config.partner_hsn_codes:
                    tasks.append(
                        _FetchTask(
                            endpoint=_PARTNER_ENDPOINTS[flow],
                            payload=_partner_payload(flow, month, report, hsn_code),
                            flow_direction=flow,
                            period_month=month,
                            report=report,
                            page_kind="partner",
                            hsn_code=hsn_code,
                        )
                    )
    tasks.sort(
        key=lambda task: (
            task.period_month,
            task.flow_direction.value,
            task.page_kind,
            task.report.value,
            task.hsn_code or "",
        )
    )
    return tuple(tasks)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_atomic(path: Path, data: bytes) -> None:
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_bytes(data)
    temp.replace(path)


def _write_json(path: Path, payload: MappingLike) -> bytes:
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    _write_atomic(path, encoded)
    return encoded


def _extract_csrf_token(html: str) -> str | None:
    # Report pages without a form have no token; skip the DOM parse for them.
    if "_token" not in html and "csrf-token" not in html:
        return None
    parser = LexborHTMLParser(html)
    node = parser.css_first('input[name="_token"]')
    if node is not None:
        token = node.attributes.get("value")
        if token:
            return token
    meta = parser.css_first('meta[name="csrf-token"]')
    if meta is not None:
        token = meta.attributes.get("content")
        if token:
            return token
    return None


def _stderr_progress(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


def _load_checkpoint(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("schema") != CHECKPOINT_SCHEMA:
        return {}
    tasks = data.get("tasks")
    if not isinstance(tasks, dict):
        return {}
    return {
        key: value
        for key, value in tasks.items()
        if isinstance(key, str) and isinstance(value, dict)
    }


def _checkpoint_payload(tasks: dict[str, dict[str, Any]]) -> MappingLike:
    return {"schema": CHECKPOINT_SCHEMA, "tasks": tasks}


class TradeStatMeidbAdapter(AdapterProtocol):
    """Adapter for monthly 8-digit ITC-HS exports and imports from MEIDB."""

    source_id: ClassVar[str] = "tradestat_meidb"
    cadence: ClassVar[Cadence] = Cadence.MONTHLY
    license_id: ClassVar[LicenseId] = LicenseId.GODL_INDIA

    def __init__(
        self,
        config: FetchConfig | None = None,
        *,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] | None = None,
        now: Callable[[], datetime] | None = None,
        progress: Callable[[str], None] | None = None,
    ) -> None:
        self.config = config or FetchConfig()
        self._client = client
        self._sleep = sleep or time.sleep
        self._now = now or (lambda: datetime.now(UTC))
        self._progress = progress or _stderr_progress
        self._csrf_token: str | None = None
        self._csrf_token_from_response = False
        self._prefer_get_token = False

    # -- AdapterProtocol -------------------------------------------------

    def fetch(self, period: FetchPeriod, out_dir: Path) -> RawArtifact:
        """Fetch a period and return its last monthly manifest."""
        artifacts = self.fetch_many(period, out_dir)
        return artifacts[-1]

    def fetch_many(self, period: FetchPeriod, out_dir: Path) -> tuple[RawArtifact, ...]:
        """Fetch every month in the range, writing one manifest per month.

        Each completed month is published as its own ``meidb_<start>_<end>.json``
        before the next month starts. The shared checkpoint is written after every
        page, so a mid-run 5xx or CSRF expiry resumes from the first missing page
        and never re-downloads completed work.
        """
        tasks = _tasks_for_period(period, self.config)
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        checkpoint_path = out_dir / "fetch_checkpoint.json"
        checkpoint = _load_checkpoint(checkpoint_path)
        self._csrf_token = None
        self._csrf_token_from_response = False
        self._prefer_get_token = False
        client = self._client or httpx.Client(
            timeout=FETCH_TIMEOUT,
            follow_redirects=True,
            headers={"User-Agent": self.config.user_agent, "Accept": "text/html"},
        )
        owns_client = self._client is None
        retrieved_at = self._now().astimezone(UTC)
        artifacts: list[RawArtifact] = []
        task_index = 0
        try:
            for month in sorted({task.period_month for task in tasks}):
                files: list[MappingLike] = []
                for task in (item for item in tasks if item.period_month == month):
                    task_index += 1
                    started = time.monotonic()
                    try:
                        cached = self._cached_page(task, out_dir, checkpoint)
                        if cached is None:
                            html = self._download_task(client, task)
                            stamp = parse_portal_stamp(html)
                            self._check_availability(task, stamp)
                            page_path = out_dir / task.filename
                            data = html.encode("utf-8")
                            _write_atomic(page_path, data)
                            cached = {
                                "path": page_path.name,
                                "sha256": _sha256(data),
                                "size_bytes": len(data),
                                "source_url": task.endpoint,
                                "last_updated": (
                                    stamp.last_updated.isoformat()
                                    if stamp.last_updated is not None
                                    else None
                                ),
                            }
                            checkpoint[task.key] = cached
                            _write_json(checkpoint_path, _checkpoint_payload(checkpoint))
                            status = "ok"
                        else:
                            status = "cached"
                    except Exception as exc:
                        self._progress(
                            self._progress_line(
                                task_index,
                                len(tasks),
                                task,
                                f"failed: {type(exc).__name__}",
                                started,
                            )
                        )
                        raise
                    self._progress(
                        self._progress_line(task_index, len(tasks), task, status, started)
                    )
                    files.append(
                        {
                            "path": cached["path"],
                            "sha256": cached["sha256"],
                            "size_bytes": cached["size_bytes"],
                            "source_url": cached["source_url"],
                            "period_month": task.period_month.isoformat(),
                            "flow_direction": task.flow_direction.value,
                            "report": task.report.value,
                            "page_kind": task.page_kind,
                            "hsn_code": task.hsn_code,
                            "last_updated": cached.get("last_updated"),
                        }
                    )

                files.sort(
                    key=lambda item: (
                        item["period_month"],
                        item["flow_direction"],
                        item["page_kind"],
                        item["report"],
                        item["hsn_code"] or "",
                    )
                )
                upstream_dates = [
                    item["last_updated"]
                    for item in files
                    if isinstance(item.get("last_updated"), str)
                ]
                upstream_updated = max(upstream_dates) if upstream_dates else None
                manifest: MappingLike = {
                    "schema": MANIFEST_SCHEMA,
                    "source_id": self.source_id,
                    "portal": MEIDB_ROOT,
                    "license_spdx_or_id": self.license_id.value,
                    "retrieved_at_utc": retrieved_at.isoformat(),
                    "upstream_updated_date": upstream_updated,
                    "files": files,
                }
                month_end = date(
                    month.year, month.month, calendar.monthrange(month.year, month.month)[1]
                )
                manifest_path = out_dir / f"meidb_{month.isoformat()}_{month_end.isoformat()}.json"
                encoded = _write_json(manifest_path, manifest)
                artifacts.append(
                    RawArtifact(
                        path=manifest_path,
                        sha256=_sha256(encoded),
                        source_url=MEIDB_ROOT,
                        retrieved_at_utc=retrieved_at,
                        content_type="application/json",
                        size_bytes=len(encoded),
                        upstream_updated_date=(
                            date.fromisoformat(upstream_updated)
                            if upstream_updated is not None
                            else None
                        ),
                    )
                )
        finally:
            if owns_client:
                client.close()
        return tuple(artifacts)

    def parse(self, raw_path: Path, provenance_id: str) -> ParseResult:
        return parse_artifact(raw_path, provenance_id)

    # -- HTTP ------------------------------------------------------------

    def _polite_wait(self) -> None:
        if self.config.polite_delay_seconds <= 0 and self.config.jitter_seconds <= 0:
            return
        jitter = 0.0
        if self.config.jitter_seconds > 0:
            jitter = secrets.randbelow(int(self.config.jitter_seconds * 1000) + 1) / 1000.0
        self._sleep(self.config.polite_delay_seconds + jitter)

    @staticmethod
    def _progress_line(
        index: int,
        total: int,
        task: _FetchTask,
        status: str,
        started: float,
    ) -> str:
        elapsed = time.monotonic() - started
        return (
            f"[{index}/{total}] {task.flow_direction.value} {task.page_kind} "
            f"{task.hsn_code or 'all'} {task.report.value} -> {status} ({elapsed:.1f}s)"
        )

    @staticmethod
    def _has_csrf_marker(text: str) -> bool:
        # Token-error pages are tiny; bound the scan so a successful report
        # page never pays for casefolding the whole table.
        lowered = text[:4096].casefold()
        return any(marker in lowered for marker in _CSRF_MARKERS)

    @staticmethod
    def _is_geo_blocked(text: str) -> bool:
        lowered = text[:8192].casefold()
        return any(marker in lowered for marker in _GEO_MARKERS)

    @staticmethod
    def _is_geo_block_page(text: str) -> bool:
        """A 200 response that is really an access-block page, not data."""
        head = text[:8192].casefold()
        if "data available" in head:
            return False
        return any(marker in head for marker in _GEO_MARKERS)

    def _request(
        self,
        client: httpx.Client,
        method: str,
        url: str,
        *,
        data: Sequence[tuple[str, str]] | None = None,
        headers: dict[str, str] | None = None,
        allow_csrf_expiry: bool = False,
    ) -> httpx.Response:
        last_error: Exception | None = None
        attempts = self.config.max_retries + 1
        for attempt in range(attempts):
            self._polite_wait()
            try:
                response = client.request(method, url, data=dict(data or ()), headers=headers)
            except httpx.TransportError as exc:
                last_error = exc
                if attempt + 1 < attempts:
                    self._sleep(self.config.polite_delay_seconds * (attempt + 1))
                    continue
                raise TradeStatFetchError(f"transport failure for {url}: {exc}") from exc
            if response.status_code in GEO_BLOCK_STATUSES:
                if allow_csrf_expiry and response.status_code == 403:
                    return response
                raise PortalAccessBlockedError(
                    f"portal returned {response.status_code} for {url}; suspected geo/access block"
                )
            if response.status_code in TRANSIENT_STATUSES:
                last_error = PortalEndpointError(
                    f"portal returned {response.status_code} for {url}"
                )
                if attempt + 1 < attempts:
                    retry_after = response.headers.get("retry-after", "")
                    delay = self.config.polite_delay_seconds * (attempt + 1)
                    if retry_after.isdigit():
                        delay = max(delay, float(retry_after))
                    self._sleep(delay)
                    continue
                raise last_error
            if response.status_code == 419 and allow_csrf_expiry:
                return response
            if response.status_code >= 500:
                last_error = PortalEndpointError(
                    f"portal returned {response.status_code} for {url}"
                )
                if attempt + 1 < attempts:
                    self._sleep(self.config.polite_delay_seconds * (attempt + 1))
                    continue
                raise last_error
            if response.status_code >= 400:
                raise PortalEndpointError(f"portal returned {response.status_code} for {url}")
            return response
        raise TradeStatFetchError(f"request failed for {url}: {last_error}")

    def _fetch_csrf_token(self, client: httpx.Client, task: _FetchTask) -> str:
        form = self._request(client, "GET", task.endpoint)
        token = _extract_csrf_token(form.text)
        if token is None:
            raise TradeStatFetchError(f"no CSRF token in {task.endpoint}")
        return token

    def _remember_csrf_token(self, html: str) -> None:
        """Adopt the token the portal embedded in its latest response.

        MEIDB regenerates the Laravel session after every ``POST``, so the token
        that opened the previous page is stale for the next one. Reusing it
        costs a rejected ``POST``, the retry backoff, and a fresh token ``GET``
        before every page after the first. A response without a token clears the
        cache so the next page starts with a ``GET`` instead of replaying a
        token the portal has already rotated.
        """
        token = _extract_csrf_token(html)
        self._csrf_token = token
        self._csrf_token_from_response = token is not None

    def _download_task(self, client: httpx.Client, task: _FetchTask) -> str:
        attempts = self.config.max_retries + 1
        last_status: int | None = None
        for attempt in range(attempts):
            token = self._csrf_token
            if token is None or self._prefer_get_token:
                token = self._fetch_csrf_token(client, task)
                self._csrf_token = token
                self._csrf_token_from_response = False
            payload = (("_token", token), *task.payload)
            response = self._request(
                client,
                "POST",
                task.endpoint,
                data=payload,
                headers={
                    "Referer": task.endpoint,
                    "Origin": PORTAL_BASE.rstrip("/"),
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                allow_csrf_expiry=True,
            )
            last_status = response.status_code
            text = response.text
            if response.status_code == 403:
                # A 403 is only a CSRF failure when the portal says so; an
                # unmarked 403 is a WAF/geo block and must not burn retries.
                if self._is_geo_blocked(text) or not self._has_csrf_marker(text):
                    self._csrf_token = None
                    raise PortalAccessBlockedError(
                        f"portal returned 403 for {task.endpoint}; suspected geo/access block"
                    )
            elif response.status_code != 419 and not (
                response.status_code == 200 and self._has_csrf_marker(text)
            ):
                if "text/html" not in response.headers.get("content-type", ""):
                    raise TradeStatFetchError(
                        f"unexpected content type from {task.endpoint}: "
                        f"{response.headers.get('content-type')!r}"
                    )
                if self._is_geo_block_page(text):
                    raise PortalAccessBlockedError(
                        f"portal returned a 200 geo-block page for {task.endpoint}"
                    )
                self._remember_csrf_token(text)
                return text
            if self._csrf_token_from_response:
                # The rendered token was already stale. Mint with a GET before
                # every remaining POST instead of burning one rejection per page.
                self._prefer_get_token = True
            self._csrf_token = None
            self._csrf_token_from_response = False
            if attempt + 1 < attempts:
                self._sleep(self.config.polite_delay_seconds * (attempt + 1))
                continue
        if last_status == 403:
            raise PortalAccessBlockedError(
                f"portal returned 403 for {task.endpoint} after CSRF retries; "
                "suspected geo/access block"
            )
        if last_status == 419:
            raise TradeStatFetchError(f"CSRF token expired repeatedly for {task.endpoint}")
        raise TradeStatFetchError(f"CSRF token rejected repeatedly for {task.endpoint}")

    def _cached_page(
        self,
        task: _FetchTask,
        out_dir: Path,
        checkpoint: dict[str, dict[str, Any]],
    ) -> dict[str, Any] | None:
        entry = checkpoint.get(task.key)
        if not isinstance(entry, dict):
            return None
        raw_path = entry.get("path")
        expected_sha = entry.get("sha256")
        if not isinstance(raw_path, str) or not isinstance(expected_sha, str):
            return None
        page_path = out_dir / raw_path
        if not page_path.exists():
            return None
        if _sha256(page_path.read_bytes()) != expected_sha:
            return None
        return entry

    @staticmethod
    def _check_availability(task: _FetchTask, stamp: PortalStamp) -> None:
        if stamp.available_from is not None and task.period_month < stamp.available_from:
            raise TradeStatFetchError(
                f"portal does not publish {task.period_month.isoformat()} "
                f"before {stamp.available_from.isoformat()}"
            )
        if stamp.available_to is not None and task.period_month > stamp.available_to:
            raise TradeStatFetchError(
                f"portal only publishes through {stamp.available_to.isoformat()}; "
                f"requested {task.period_month.isoformat()}"
            )


# ---------------------------------------------------------------------------
# Probe and CLI
# ---------------------------------------------------------------------------


def probe(
    client: httpx.Client | None = None,
    *,
    timeout_seconds: float = 30.0,
) -> dict[str, object]:
    """Make one polite request and report portal reachability metadata."""

    owns_client = client is None
    if client is None:
        client = httpx.Client(
            timeout=timeout_seconds,
            follow_redirects=True,
            headers={"User-Agent": DEFAULT_USER_AGENT, "Accept": "text/html"},
        )
    try:
        response = client.get(EXPORT_ENDPOINT)
    except httpx.HTTPError:
        return {
            "reachable": False,
            "status_code": None,
            "last_updated": None,
            "geo_blocked_suspected": False,
        }
    finally:
        if owns_client:
            client.close()

    text = response.text
    lowered = text.casefold()
    stamp: PortalStamp = parse_portal_stamp(text)
    geo_blocked = response.status_code in GEO_BLOCK_STATUSES or any(
        marker in lowered for marker in _GEO_MARKERS
    )
    return {
        "reachable": True,
        "status_code": response.status_code,
        "last_updated": stamp.last_updated.isoformat() if stamp.last_updated is not None else None,
        "geo_blocked_suspected": geo_blocked,
    }


def _parse_flow(value: str) -> tuple[FlowDirection, ...]:
    if value == "all":
        return (FlowDirection.EXPORT, FlowDirection.IMPORT)
    return (FlowDirection(value),)


def latest_published_month(
    client: httpx.Client | None = None,
    *,
    timeout_seconds: float = 60.0,
) -> date:
    """Read the portal's own published range and return its latest month."""
    owns_client = client is None
    if client is None:
        client = httpx.Client(
            timeout=timeout_seconds,
            follow_redirects=True,
            headers={"User-Agent": DEFAULT_USER_AGENT, "Accept": "text/html"},
        )
    try:
        response = client.get(EXPORT_ENDPOINT)
    except httpx.HTTPError as exc:
        raise TradeStatFetchError(f"could not read TradeStat publication range: {exc}") from exc
    finally:
        if owns_client:
            client.close()
    if response.status_code in GEO_BLOCK_STATUSES:
        raise PortalAccessBlockedError(
            f"TradeStat blocked the publication-range request with HTTP {response.status_code}"
        )
    if response.status_code >= 400:
        raise PortalEndpointError(
            f"TradeStat returned HTTP {response.status_code} for the publication range"
        )
    stamp = parse_portal_stamp(response.text)
    if stamp.available_to is None:
        raise TradeStatFetchError("TradeStat publication range did not expose an end month")
    return date(stamp.available_to.year, stamp.available_to.month, 1)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", action="store_true", help="single-request portal health check")
    parser.add_argument("--latest", action="store_true", help="fetch the portal's latest month")
    parser.add_argument("--start", help="first period month, YYYY-MM-DD")
    parser.add_argument(
        "--end",
        help="last period month, YYYY-MM-DD (a multi-month range is split into monthly manifests)",
    )
    parser.add_argument("--out-dir", default="raw_cache/tradestat_meidb")
    parser.add_argument("--flow", choices=("export", "import", "all"), default="all")
    parser.add_argument(
        "--registry-dir",
        default="registry",
        metavar="DIR",
        help=(
            "registry root holding hsn_to_entity/*.yaml; mapped codes are "
            "fetched for partner splits by default (default: %(default)s)"
        ),
    )
    parser.add_argument(
        "--hsn",
        action="append",
        default=None,
        metavar="HSN_CODE",
        help=("partner-breakdown HS code; repeat to add more and override the registry default"),
    )
    parser.add_argument(
        "--no-world",
        action="store_true",
        help="skip all-commodity pages (world pages are fetched by default)",
    )
    parser.add_argument("--delay", type=float, default=4.0)
    parser.add_argument("--jitter", type=float, default=1.0)
    args = parser.parse_args(argv)

    if args.probe:
        result = probe()
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result["reachable"] else 1

    if args.latest:
        if args.start or args.end:
            parser.error("--latest cannot be combined with --start or --end")
        latest = latest_published_month()
        start = latest
        end = latest
    elif args.start and args.end:
        start = date.fromisoformat(args.start)
        end = date.fromisoformat(args.end)
    else:
        parser.error("--start and --end are required unless --probe or --latest is used")
    partner_hsn_codes = (
        tuple(args.hsn) if args.hsn else load_registry_hsn_codes(Path(args.registry_dir))
    )
    config = FetchConfig(
        polite_delay_seconds=args.delay,
        jitter_seconds=args.jitter,
        flows=_parse_flow(args.flow),
        include_world_pages=not args.no_world,
        partner_hsn_codes=partner_hsn_codes,
    )
    adapter = TradeStatMeidbAdapter(config)
    try:
        artifacts = adapter.fetch_many(
            FetchPeriod(
                start=start,
                end=end,
                cadence=Cadence.MONTHLY,
            ),
            Path(args.out_dir),
        )
    except TradeStatFetchError as exc:
        print(json.dumps({"error": str(exc), "ok": False}, sort_keys=True))
        return 1
    last = artifacts[-1]
    print(
        json.dumps(
            {
                "artifacts": [
                    {
                        "path": str(artifact.path),
                        "sha256": artifact.sha256,
                        "size_bytes": artifact.size_bytes,
                        "upstream_updated_date": (
                            artifact.upstream_updated_date.isoformat()
                            if artifact.upstream_updated_date is not None
                            else None
                        ),
                    }
                    for artifact in artifacts
                ],
                "count": len(artifacts),
                "path": str(last.path),
                "sha256": last.sha256,
                "size_bytes": last.size_bytes,
                "upstream_updated_date": (
                    last.upstream_updated_date.isoformat()
                    if last.upstream_updated_date is not None
                    else None
                ),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "DEFAULT_REGISTRY_DIR",
    "DEFAULT_USER_AGENT",
    "EXPORT_ENDPOINT",
    "FETCH_TIMEOUT",
    "IMPORT_ENDPOINT",
    "MEIDB_ROOT",
    "PARTNER_EXPORT_ENDPOINT",
    "PARTNER_IMPORT_ENDPOINT",
    "PORTAL_BASE",
    "FetchConfig",
    "PortalAccessBlockedError",
    "PortalEndpointError",
    "TradeStatFetchError",
    "TradeStatMeidbAdapter",
    "latest_published_month",
    "load_registry_hsn_codes",
    "main",
    "probe",
]
