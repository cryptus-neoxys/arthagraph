"""Fetch NSDL fortnightly sector-wise FPI reports politely and deterministically.

Discovery reads the public selection page, which lists every published report
as ``FIIInvestSector_<MON><DD><YYYY>.html``. Downloads are conditional on the
previous ``.meta.json`` sidecar, rate limited to one request every three
seconds, and retried at most twice for transient failures.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import urljoin, urlparse

import httpx
from arthagraph_contracts import (
    AdapterProtocol,
    Cadence,
    FetchPeriod,
    LicenseId,
    ParseResult,
    RawArtifact,
)
from selectolax.lexbor import LexborHTMLParser

from .constants import (
    ADAPTER_VERSION,
    BACKOFF_SECONDS,
    CADENCE,
    LICENSE_ID,
    LICENSE_TAG,
    MAX_RETRIES,
    PARSER_VERSION,
    POLITE_INTERVAL_SECONDS,
    PORTAL_URL,
    REQUEST_TIMEOUT_SECONDS,
    SELECTION_URL,
    SOURCE_AUTHORITY,
    SOURCE_ID,
    STATIC_BASE_URL,
    USER_AGENT,
)
from .parse import parse_report

LOGGER = logging.getLogger(__name__)
_REPORT_FILENAME_RE = re.compile(
    r"FIIInvestSector_?(?P<month>[A-Za-z]+)(?P<day>\d{1,2})(?P<year>\d{4})\.html$",
    re.IGNORECASE,
)
_MONTHS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
_LABEL_DATE_RE = re.compile(r"(?P<month>[A-Za-z]+)\s+(?P<day>\d{1,2})\s*,?\s*(?P<year>\d{4})")
_GEO_MARKERS = (
    "not available in your country",
    "not available in your region",
    "geo-block",
    "geoblock",
    "access denied",
    "access is restricted",
    "request blocked",
)
_TRANSIENT_STATUS = frozenset({408, 425, 429})


class FetchError(RuntimeError):
    """Raised when discovery or download cannot proceed safely."""


class PeriodNotPublishedError(FetchError):
    """Raised when the requested fortnight is not in the selection page."""

    def __init__(self, period: date, available: Mapping[date, ReportLink]) -> None:
        self.period = period
        self.available = dict(available)
        before = [candidate for candidate in self.available if candidate <= period]
        nearest = max(before) if before else None
        hint = f"; nearest published period is {nearest.isoformat()}" if nearest else ""
        super().__init__(f"NSDL has no fortnightly report for {period.isoformat()}{hint}")


@dataclass(frozen=True, slots=True)
class ReportLink:
    """One published fortnightly report discovered on the selection page."""

    period_end: date
    url: str
    label: str


class PoliteRateLimiter:
    """Enforce a minimum gap between portal requests."""

    def __init__(
        self,
        interval_seconds: float = POLITE_INTERVAL_SECONDS,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if interval_seconds < 0:
            raise ValueError("interval_seconds must be non-negative")
        self._interval = interval_seconds
        self._clock = clock
        self._sleep = sleep
        self._last_request: float | None = None

    def wait(self) -> None:
        now = self._clock()
        if self._last_request is not None:
            due = self._last_request + self._interval
            if now < due:
                self._sleep(due - now)
                now = due
        self._last_request = now


class NsdlFpiAdapter(AdapterProtocol):
    """Adapter for NSDL's fortnightly sector-wise FPI investment report."""

    source_id: ClassVar[str] = SOURCE_ID
    cadence: ClassVar[Cadence] = CADENCE
    license_id: ClassVar[LicenseId] = LICENSE_ID

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        sector_registry_path: Path | str | None = None,
        rate_limit_seconds: float = POLITE_INTERVAL_SECONDS,
        max_retries: int = MAX_RETRIES,
        backoff_seconds: float = BACKOFF_SECONDS,
        timeout_seconds: float = REQUEST_TIMEOUT_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        if max_retries < 0:
            raise ValueError("max_retries must be non-negative")
        self._owns_client = client is None
        self._client = client or httpx.Client(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        )
        self._limiter = PoliteRateLimiter(rate_limit_seconds, clock=clock, sleep=sleep)
        self._max_retries = max_retries
        self._backoff = backoff_seconds
        self._sleep = sleep
        self._now = now or (lambda: datetime.now(UTC))
        self.sector_registry_path = sector_registry_path

    def __enter__(self) -> NsdlFpiAdapter:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    # -- Protocol -----------------------------------------------------------

    def fetch(self, period: FetchPeriod, out_dir: Path) -> RawArtifact:
        """Discover the requested fortnight and download its HTML report."""
        if period.cadence is not Cadence.FORTNIGHTLY:
            raise ValueError("NSDL FPI reports are fortnightly")
        links = self.discover()
        link = links.get(period.end)
        if link is None:
            raise PeriodNotPublishedError(period.end, links)
        return self.download(link, out_dir)

    def fetch_range(
        self, start: date, end: date, out_dir: Path
    ) -> tuple[tuple[ReportLink, RawArtifact], ...]:
        """Download every published report between ``start`` and ``end``.

        The adapter instance keeps one rate limiter for the whole run. Re-running
        the same range is the resume path: each completed report is revalidated
        with ``If-None-Match`` / ``If-Modified-Since`` and a 304 reuses the cached
        body, so a mid-run 5xx never forces already-downloaded reports to be
        fetched again.
        """
        if end < start:
            raise ValueError("fetch range end must be on or after start")
        links = self.discover()
        selected = [link for period, link in sorted(links.items()) if start <= period <= end]
        if not selected:
            raise FetchError(
                f"NSDL has no published reports between {start.isoformat()} and {end.isoformat()}"
            )
        return tuple((link, self.download(link, out_dir)) for link in selected)

    def parse(self, raw_path: Path, provenance_id: str) -> ParseResult:
        """Parse a downloaded report using the configured sector registry."""
        return parse_report(
            raw_path,
            provenance_id,
            sector_registry=self.sector_registry_path,
        )

    # -- Discovery and download --------------------------------------------

    def discover(self) -> dict[date, ReportLink]:
        """Return every published report keyed by its period-end date."""
        response = self._request("GET", SELECTION_URL, headers={"Referer": PORTAL_URL})
        _raise_for_status(response, "selection page")
        links = parse_selection_page(response.text)
        if not links:
            raise FetchError("NSDL selection page contains no fortnightly report links")
        return links

    def latest_period(self) -> date:
        """Return the most recent period advertised on the selection page."""
        return max(self.discover())

    def download(self, link: ReportLink, out_dir: Path) -> RawArtifact:
        """Download one report, reusing a cached body on HTTP 304."""
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        filename = Path(urlparse(link.url).path).name or (
            f"FIIInvestSector_{link.period_end:%b%d%Y}.html"
        )
        raw_path = out_dir / filename
        meta_path = _meta_path(raw_path)
        existing = _read_meta(meta_path) if raw_path.is_file() else None

        headers = {
            "Referer": SELECTION_URL,
            "Accept": "text/html,application/xhtml+xml",
        }
        if existing is not None:
            etag = existing.get("etag")
            if isinstance(etag, str) and etag:
                headers["If-None-Match"] = etag
            last_modified = existing.get("last_modified")
            if isinstance(last_modified, str) and last_modified:
                headers["If-Modified-Since"] = last_modified

        response = self._request("GET", link.url, headers=headers)
        checked_at = self._aware_now()
        if response.status_code == 304:
            if existing is None or not raw_path.is_file():
                raise FetchError(
                    f"NSDL returned 304 for {link.url} but no cached body exists at {raw_path}"
                )
            digest = _sha256_file(raw_path)
            if digest != existing.get("raw_payload_sha256"):
                raise FetchError(
                    f"cached NSDL body hash mismatch for {raw_path}; delete it and refetch"
                )
            updated = dict(existing)
            updated["last_checked_at_utc"] = checked_at.isoformat()
            _write_meta(meta_path, updated)
            return _artifact_from_meta(link, raw_path, updated)

        _raise_for_status(response, link.url)
        payload = response.content
        if not payload:
            raise FetchError(f"NSDL returned an empty report body for {link.url}")
        digest = hashlib.sha256(payload).hexdigest()
        _atomic_write_bytes(raw_path, payload)

        retrieved_at = self._aware_now()
        upstream_updated = _last_modified_date(response) or link.period_end
        meta: dict[str, Any] = {
            "adapter_version": ADAPTER_VERSION,
            "content_type": _content_type(response),
            "etag": response.headers.get("ETag"),
            "last_checked_at_utc": checked_at.isoformat(),
            "last_modified": response.headers.get("Last-Modified"),
            "license_spdx_or_id": LICENSE_TAG,
            "parser_version": PARSER_VERSION,
            "period_end": link.period_end.isoformat(),
            "raw_payload_sha256": digest,
            "raw_path": str(raw_path),
            "retrieved_at_utc": retrieved_at.isoformat(),
            "size_bytes": len(payload),
            "source_authority": SOURCE_AUTHORITY,
            "source_url": link.url,
            "status_code": response.status_code,
            "upstream_updated_date": upstream_updated.isoformat(),
        }
        _write_meta(meta_path, meta)
        return _artifact_from_meta(link, raw_path, meta)

    # -- HTTP ---------------------------------------------------------------

    def _request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        attempts = 0
        while True:
            self._limiter.wait()
            try:
                response = self._client.request(method, url, headers=dict(headers or {}))
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if attempts >= self._max_retries:
                    raise FetchError(f"NSDL request failed for {url}: {exc}") from exc
                self._sleep(self._backoff * (2**attempts))
                attempts += 1
                continue

            if (
                response.status_code >= 500 or response.status_code in _TRANSIENT_STATUS
            ) and attempts < self._max_retries:
                self._sleep(self._backoff * (2**attempts))
                attempts += 1
                continue
            return response

    def _aware_now(self) -> datetime:
        value = self._now()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("now() must return a timezone-aware datetime")
        return value.astimezone(UTC)


# ---------------------------------------------------------------------------
# Selection page parsing
# ---------------------------------------------------------------------------


def parse_selection_page(html: str) -> dict[date, ReportLink]:
    """Parse report links from the NSDL selection page, keyed by period end."""
    parser = LexborHTMLParser(html)
    options = parser.css("select#ddlfortnighly option")
    if not options:
        options = [
            option
            for option in parser.css("option")
            if "FIIInvestSector" in (option.attrs.get("value") or "")
        ]

    links: dict[date, ReportLink] = {}
    for option in options:
        value = (option.attrs.get("value") or "").strip()
        if "FIIInvestSector" not in value:
            continue
        label = " ".join(option.text(separator=" ").split())
        period_end = _period_from_filename(value) or _period_from_label(label)
        if period_end is None:
            LOGGER.warning("skipping NSDL report option with unreadable date: %r", label)
            continue
        url = _absolute_report_url(value)
        existing = links.get(period_end)
        if existing is not None and existing.url != url:
            raise FetchError(
                f"NSDL lists two different reports for {period_end.isoformat()}: "
                f"{existing.url} and {url}"
            )
        links[period_end] = ReportLink(period_end=period_end, url=url, label=label)
    return dict(sorted(links.items()))


def _period_from_filename(value: str) -> date | None:
    filename = Path(urlparse(value).path).name
    match = _REPORT_FILENAME_RE.search(filename)
    if match is None:
        return None
    month = _MONTHS.get(match.group("month").strip(".").casefold()[:3])
    if month is None:
        return None
    try:
        return date(int(match.group("year")), month, int(match.group("day")))
    except ValueError:
        return None


def _period_from_label(label: str) -> date | None:
    match = _LABEL_DATE_RE.search(label)
    if match is None:
        return None
    month = _MONTHS.get(match.group("month").strip(".").casefold()[:3])
    if month is None:
        return None
    try:
        return date(int(match.group("year")), month, int(match.group("day")))
    except ValueError:
        return None


def _absolute_report_url(value: str) -> str:
    cleaned = value.strip()
    if cleaned.startswith(("http://", "https://")):
        return cleaned
    if cleaned.startswith("~/"):
        return urljoin(STATIC_BASE_URL, cleaned[2:])
    if cleaned.startswith("/"):
        return f"{PORTAL_URL.rstrip('/')}{cleaned}"
    return urljoin(SELECTION_URL, cleaned)


# ---------------------------------------------------------------------------
# Probe and CLI
# ---------------------------------------------------------------------------


def probe(
    *,
    client: httpx.Client | None = None,
    timeout_seconds: float = REQUEST_TIMEOUT_SECONDS,
) -> dict[str, object]:
    """Make one polite request and report portal reachability as JSON-ready data."""
    owns_client = client is None
    active = client or httpx.Client(
        timeout=httpx.Timeout(timeout_seconds),
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT},
    )
    try:
        try:
            response = active.get(SELECTION_URL, headers={"Referer": PORTAL_URL})
        except httpx.HTTPError:
            return {
                "reachable": False,
                "status_code": None,
                "latest_period": None,
                "geo_blocked_suspected": False,
            }

        links: dict[date, ReportLink] = {}
        if response.status_code == 200:
            try:
                links = parse_selection_page(response.text)
            except FetchError:
                links = {}
        latest = max(links) if links else None
        body = response.text.casefold()
        geo_markers = any(marker in body for marker in _GEO_MARKERS)
        empty_success = (
            response.status_code == 200
            and latest is None
            and "ddlfortnighly" not in body
            and "fpi_fortnightly_selection" not in body
        )
        return {
            "reachable": 200 <= response.status_code < 400,
            "status_code": response.status_code,
            "latest_period": latest.isoformat() if latest is not None else None,
            "geo_blocked_suspected": (
                response.status_code in {403, 451} or geo_markers or empty_success
            ),
        }
    finally:
        if owns_client:
            active.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m adapters.nsdl_fpi.fetch",
        description="Fetch NSDL fortnightly sector-wise FPI reports.",
    )
    parser.add_argument(
        "--period",
        type=date.fromisoformat,
        help="Report period end as YYYY-MM-DD (defaults to the latest report).",
    )
    parser.add_argument(
        "--start",
        type=date.fromisoformat,
        help="First report period end for a historical backfill (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--end",
        type=date.fromisoformat,
        help="Last report period end for a historical backfill (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("raw_cache") / "nsdl_fpi",
        help="Directory for raw HTML and .meta.json sidecars.",
    )
    parser.add_argument(
        "--probe",
        action="store_true",
        help="Make one request and print reachability JSON.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=REQUEST_TIMEOUT_SECONDS,
        help="HTTP timeout in seconds.",
    )
    args = parser.parse_args(argv)

    if args.probe:
        print(json.dumps(probe(timeout_seconds=args.timeout), sort_keys=True))
        return 0

    if args.period is not None and (args.start is not None or args.end is not None):
        parser.error("--period cannot be combined with --start or --end")
    if (args.start is None) != (args.end is None):
        parser.error("--start and --end must be supplied together")

    try:
        with NsdlFpiAdapter(timeout_seconds=args.timeout) as adapter:
            if args.start is not None and args.end is not None:
                results = adapter.fetch_range(args.start, args.end, args.out_dir)
                print(
                    json.dumps(
                        {
                            "artifacts": [
                                {
                                    "period_end": link.period_end.isoformat(),
                                    "raw_path": str(item.path),
                                    "raw_payload_sha256": item.sha256,
                                    "size_bytes": item.size_bytes,
                                }
                                for link, item in results
                            ],
                            "count": len(results),
                            "ok": True,
                        },
                        indent=2,
                        sort_keys=True,
                    )
                )
                return 0
            if args.period is None:
                links = adapter.discover()
                target = max(links)
                link = links[target]
            else:
                links = adapter.discover()
                link = links.get(args.period)
                if link is None:
                    raise PeriodNotPublishedError(args.period, links)
            artifact = adapter.download(link, args.out_dir)
    except (FetchError, ValueError) as exc:
        print(json.dumps({"error": str(exc), "ok": False}, sort_keys=True))
        return 2

    meta_path = _meta_path(artifact.path)
    print(
        json.dumps(
            {
                "content_type": artifact.content_type,
                "meta_path": str(meta_path),
                "ok": True,
                "period_end": link.period_end.isoformat(),
                "raw_path": str(artifact.path),
                "raw_payload_sha256": artifact.sha256,
                "retrieved_at_utc": artifact.retrieved_at_utc.isoformat(),
                "size_bytes": artifact.size_bytes,
                "source_url": artifact.source_url,
                "upstream_updated_date": artifact.upstream_updated_date.isoformat()
                if artifact.upstream_updated_date
                else None,
            },
            sort_keys=True,
        )
    )
    return 0


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _meta_path(raw_path: Path) -> Path:
    return raw_path.with_name(raw_path.name + ".meta.json")


def _read_meta(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        LOGGER.warning("ignoring unreadable metadata sidecar %s", path)
        return None
    return value if isinstance(value, dict) else None


def _write_meta(path: Path, payload: Mapping[str, Any]) -> None:
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    _atomic_write_bytes(path, text.encode("utf-8"))


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    temp = path.with_name(path.name + ".tmp")
    temp.write_bytes(payload)
    os.replace(temp, path)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _artifact_from_meta(link: ReportLink, raw_path: Path, meta: Mapping[str, Any]) -> RawArtifact:
    try:
        retrieved_at = datetime.fromisoformat(str(meta["retrieved_at_utc"]))
        digest = str(meta["raw_payload_sha256"])
        size = int(meta["size_bytes"])
        upstream_raw = meta.get("upstream_updated_date")
        upstream = date.fromisoformat(str(upstream_raw)) if upstream_raw else link.period_end
        content_type = str(meta.get("content_type") or "text/html")
    except (KeyError, TypeError, ValueError) as exc:
        raise FetchError(f"invalid metadata sidecar for {raw_path}: {exc}") from exc
    return RawArtifact(
        path=raw_path,
        sha256=digest,
        source_url=link.url,
        retrieved_at_utc=retrieved_at,
        content_type=content_type,
        size_bytes=size,
        upstream_updated_date=upstream,
    )


def _raise_for_status(response: httpx.Response, subject: str) -> None:
    if response.status_code >= 400:
        raise FetchError(f"NSDL request for {subject} returned HTTP {response.status_code}")


def _content_type(response: httpx.Response) -> str:
    return response.headers.get("Content-Type", "text/html").split(";")[0].strip()


def _last_modified_date(response: httpx.Response) -> date | None:
    raw = response.headers.get("Last-Modified")
    if not raw:
        return None
    try:
        return parsedate_to_datetime(raw).date()
    except (TypeError, ValueError):
        return None


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
