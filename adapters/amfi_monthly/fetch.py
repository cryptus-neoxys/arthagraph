"""Polite discovery and download of AMFI monthly workbooks.

The public AMFI Monthly page is a client-rendered Next.js page, but the published
Excel links are present in the server HTML. Discovery reads those links, infers the
reporting month from the canonical ``am<mon><year>repo(.revised).xls`` filename, and
downloads one workbook at a time with a three-second gap between portal requests.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from arthagraph_contracts import FetchPeriod, RawArtifact
from selectolax.lexbor import LexborHTMLParser

from .constants import (
    ADAPTER_VERSION,
    AMFI_INDEX_URL,
    AMFI_PORTAL_HOST,
    CADENCE,
    LICENSE_ID,
    MAX_RETRIES,
    POLITE_DELAY_SECONDS,
    REQUEST_TIMEOUT_SECONDS,
    SOURCE_ID,
    USER_AGENT,
)

_MONTH_NUMBERS = {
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

_WORKBOOK_FILENAME_RE = re.compile(
    r"^am(?P<month>jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)"
    r"(?P<year>(?:19|20)\d{2})repo(?P<revised>revised)?\.(?P<suffix>xls|xlsx)$",
    re.IGNORECASE,
)
_ABSOLUTE_WORKBOOK_URL_RE = re.compile(
    r"https?://portal\.amfiindia\.com/spages/[A-Za-z0-9._%+-]+\.(?:xls|xlsx)",
    re.IGNORECASE,
)
_TRANSIENT_STATUS_CODES = frozenset({408, 425, 429, 500, 502, 503, 504})

_last_request_monotonic: float | None = None


class AmfiFetchError(RuntimeError):
    """Raised when AMFI discovery or download cannot produce a usable artifact."""


@dataclass(frozen=True, slots=True)
class WorkbookLink:
    """One published monthly workbook link."""

    month: date
    url: str

    @property
    def filename(self) -> str:
        return urlsplit(self.url).path.rsplit("/", maxsplit=1)[-1]

    @property
    def is_revised(self) -> bool:
        return "revised" in self.filename.casefold()

    @property
    def suffix(self) -> str:
        return ".xlsx" if self.filename.casefold().endswith(".xlsx") else ".xls"


def reset_politeness() -> None:
    """Clear the process-local request clock (used by tests and standalone probes)."""
    global _last_request_monotonic
    _last_request_monotonic = None


def _polite_delay() -> None:
    """Wait until at least three seconds have elapsed since the previous request."""
    global _last_request_monotonic
    now = time.monotonic()
    if _last_request_monotonic is not None:
        elapsed = now - _last_request_monotonic
        if elapsed < POLITE_DELAY_SECONDS:
            time.sleep(POLITE_DELAY_SECONDS - elapsed)
    _last_request_monotonic = time.monotonic()


def new_http_client() -> httpx.Client:
    """Build the shared polite HTTP client used by the adapter and CLI."""
    return httpx.Client(
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/vnd.ms-excel,"
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,*/*;q=0.8",
        },
        follow_redirects=True,
        timeout=httpx.Timeout(REQUEST_TIMEOUT_SECONDS, connect=10.0),
    )


def _get(
    client: httpx.Client,
    url: str,
    *,
    retry: bool = True,
) -> httpx.Response:
    """GET a portal URL, retrying only transient network and 5xx failures."""
    attempt_limit = MAX_RETRIES + 1 if retry else 1
    for attempt in range(attempt_limit):
        _polite_delay()
        try:
            response = client.get(url, headers={"User-Agent": USER_AGENT})
        except httpx.TransportError as exc:
            if not retry or attempt >= MAX_RETRIES:
                raise AmfiFetchError(f"could not reach {url}: {exc}") from exc
            time.sleep(float(2**attempt))
            continue

        if retry and response.status_code in _TRANSIENT_STATUS_CODES and attempt < MAX_RETRIES:
            time.sleep(float(2**attempt))
            continue

        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise AmfiFetchError(f"{url} returned HTTP {response.status_code}") from exc
        return response

    raise AmfiFetchError(f"could not reach {url}")


def fetch_index_response(
    *,
    client: httpx.Client | None = None,
    retry: bool = True,
) -> httpx.Response:
    """Fetch the AMFI Monthly index page and return the response."""
    if client is not None:
        return _get(client, AMFI_INDEX_URL, retry=retry)
    with new_http_client() as owned_client:
        return _get(owned_client, AMFI_INDEX_URL, retry=retry)


def fetch_index_page(*, client: httpx.Client | None = None) -> str:
    """Fetch the AMFI Monthly index page as text."""
    return fetch_index_response(client=client).text


def _normalise_url(url: str) -> str:
    """Upgrade portal URLs to HTTPS and move ``/spages`` links to the portal host."""
    split = urlsplit(url)
    if split.path.startswith("/spages/") and split.hostname in {
        "amfiindia.com",
        "www.amfiindia.com",
    }:
        return urlunsplit(("https", AMFI_PORTAL_HOST, split.path, split.query, ""))
    scheme = "https" if split.hostname == AMFI_PORTAL_HOST else split.scheme
    return urlunsplit((scheme, split.netloc, split.path, split.query, ""))


def _month_from_filename(url: str) -> date | None:
    split = urlsplit(url)
    if split.hostname != AMFI_PORTAL_HOST:
        return None
    filename = split.path.rsplit("/", maxsplit=1)[-1]
    match = _WORKBOOK_FILENAME_RE.fullmatch(filename)
    if match is None:
        return None
    month = _MONTH_NUMBERS[match.group("month").casefold()]
    year = int(match.group("year"))
    return date(year, month, 1)


def _candidate_urls(html: str) -> list[str]:
    """Collect workbook URLs from anchors plus the embedded Next.js payload."""
    urls: list[str] = []
    tree = LexborHTMLParser(html)
    for anchor in tree.css("a[href]"):
        href = anchor.attributes.get("href")
        if href and href.casefold().split("?", maxsplit=1)[0].endswith((".xls", ".xlsx")):
            urls.append(urljoin(AMFI_INDEX_URL, href))

    for match in _ABSOLUTE_WORKBOOK_URL_RE.finditer(html):
        urls.append(match.group(0))
    return urls


def discover_workbooks(html: str) -> tuple[WorkbookLink, ...]:
    """Return every monthly workbook link on the AMFI Monthly page, oldest first."""
    seen: set[str] = set()
    links: list[WorkbookLink] = []
    for raw_url in _candidate_urls(html):
        url = _normalise_url(raw_url)
        if url in seen:
            continue
        month = _month_from_filename(url)
        if month is None:
            continue
        seen.add(url)
        links.append(WorkbookLink(month=month, url=url))

    if not links:
        raise AmfiFetchError("no monthly workbook links found on the AMFI Monthly page")

    return tuple(sorted(links, key=lambda link: (link.month, link.is_revised, link.url)))


def _link_priority(link: WorkbookLink) -> tuple[date, bool, str]:
    return (link.month, link.is_revised, link.url)


def select_workbook(
    links: Sequence[WorkbookLink],
    period: FetchPeriod,
) -> WorkbookLink:
    """Pick the newest published workbook whose month falls inside ``period``."""
    if period.cadence is not CADENCE:
        raise AmfiFetchError(f"unsupported cadence for AMFI monthly: {period.cadence.value}")
    start_month = date(period.start.year, period.start.month, 1)
    end_month = date(period.end.year, period.end.month, 1)
    candidates = [link for link in links if start_month <= link.month <= end_month]
    if not candidates:
        raise AmfiFetchError(
            f"no AMFI monthly workbook published between {period.start.isoformat()} "
            f"and {period.end.isoformat()}"
        )
    return max(candidates, key=_link_priority)


def _sha256_hex(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _last_modified_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).date()


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    temporary_path = path.with_name(path.name + ".part")
    temporary_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    temporary_path.replace(path)


def _workbook_path(link: WorkbookLink, out_dir: Path) -> Path:
    revision = "-revised" if link.is_revised else ""
    return out_dir / f"amfi_monthly_{link.month:%Y-%m}{revision}{link.suffix}"


def _cached_artifact(link: WorkbookLink, out_dir: Path) -> RawArtifact | None:
    """Return a verified cached workbook, or ``None`` when it must be fetched.

    A verified sidecar plus a matching SHA-256 is the resume contract: re-running
    a historical range skips completed months instead of re-downloading them.
    """
    raw_path = _workbook_path(link, out_dir)
    meta_path = raw_path.with_name(raw_path.name + ".meta.json")
    if not raw_path.is_file() or not meta_path.is_file():
        return None
    try:
        sidecar = json.loads(meta_path.read_text(encoding="utf-8"))
        digest = sidecar["sha256"]
        source_url = sidecar["source_url"]
        retrieved_at = datetime.fromisoformat(str(sidecar["retrieved_at_utc"]))
        content_type = str(sidecar.get("content_type") or "application/vnd.ms-excel")
        size_bytes = int(sidecar["size_bytes"])
        updated_raw = sidecar.get("upstream_updated_date")
        updated = date.fromisoformat(str(updated_raw)) if updated_raw else None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(digest, str) or source_url != link.url:
        return None
    payload = raw_path.read_bytes()
    if _sha256_hex(payload) != digest or len(payload) != size_bytes:
        return None
    return RawArtifact(
        path=raw_path,
        sha256=digest,
        source_url=link.url,
        retrieved_at_utc=retrieved_at,
        content_type=content_type,
        size_bytes=size_bytes,
        upstream_updated_date=updated,
    )


def download_month_range(
    links: Sequence[WorkbookLink],
    start: date,
    end: date,
    out_dir: Path,
    *,
    client: httpx.Client | None = None,
) -> tuple[tuple[WorkbookLink, RawArtifact], ...]:
    """Download the best workbook for every month in the inclusive range.

    A revised workbook wins over the original for the same month. Completed
    months are reused when their sidecar digest still matches, so a mid-run 5xx
    resumes from the next missing month.
    """
    start_month = date(start.year, start.month, 1)
    end_month = date(end.year, end.month, 1)
    if end_month < start_month:
        raise AmfiFetchError("fetch range end must be on or after start")
    selected: dict[date, WorkbookLink] = {}
    for link in links:
        if start_month <= link.month <= end_month:
            current = selected.get(link.month)
            if current is None or _link_priority(link) > _link_priority(current):
                selected[link.month] = link
    if not selected:
        raise AmfiFetchError(
            f"no AMFI monthly workbook published between {start.isoformat()} and {end.isoformat()}"
        )

    owned_client = client is None
    active = client or new_http_client()
    results: list[tuple[WorkbookLink, RawArtifact]] = []
    try:
        for month in sorted(selected):
            link = selected[month]
            cached = _cached_artifact(link, out_dir)
            if cached is not None:
                results.append((link, cached))
                continue
            results.append((link, download_workbook(link, out_dir, client=active)))
    finally:
        if owned_client:
            active.close()
    return tuple(results)


def download_workbook(
    link: WorkbookLink,
    out_dir: Path,
    *,
    client: httpx.Client | None = None,
) -> RawArtifact:
    """Download one workbook, write its bytes and a ``.meta.json`` sidecar."""
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_path = _workbook_path(link, out_dir)

    if client is not None:
        response = _get(client, link.url)
    else:
        with new_http_client() as owned_client:
            response = _get(owned_client, link.url)

    payload = response.content
    digest = _sha256_hex(payload)
    temporary_path = raw_path.with_name(raw_path.name + ".part")
    temporary_path.write_bytes(payload)
    temporary_path.replace(raw_path)

    retrieved_at = datetime.now(UTC)
    updated_date = _last_modified_date(response.headers.get("last-modified"))
    content_type = response.headers.get("content-type", "application/vnd.ms-excel")
    sidecar = {
        "adapter_version": ADAPTER_VERSION,
        "content_type": content_type,
        "index_url": AMFI_INDEX_URL,
        "is_revised": link.is_revised,
        "license_spdx_or_id": LICENSE_ID.value,
        "period_month": link.month.isoformat(),
        "retrieved_at_utc": retrieved_at.isoformat(),
        "sha256": digest,
        "size_bytes": len(payload),
        "source_id": SOURCE_ID,
        "source_url": link.url,
        "upstream_updated_date": updated_date.isoformat() if updated_date else None,
        "user_agent": USER_AGENT,
    }
    _write_json(raw_path.with_name(raw_path.name + ".meta.json"), sidecar)

    return RawArtifact(
        path=raw_path,
        sha256=digest,
        source_url=link.url,
        retrieved_at_utc=retrieved_at,
        content_type=content_type,
        size_bytes=len(payload),
        upstream_updated_date=updated_date,
    )


def probe(*, client: httpx.Client | None = None) -> dict[str, Any]:
    """Return JSON-serialisable reachability metadata without downloading a workbook."""
    started = time.monotonic()
    result: dict[str, Any] = {
        "adapter_version": ADAPTER_VERSION,
        "cadence": CADENCE.value,
        "checked_at_utc": datetime.now(UTC).isoformat(),
        "index_url": AMFI_INDEX_URL,
        "license_spdx_or_id": LICENSE_ID.value,
        "latest_month": None,
        "portal": AMFI_PORTAL_HOST,
        "reachable": False,
        "source_id": SOURCE_ID,
        "status_code": None,
        "user_agent": USER_AGENT,
        "workbook_link_count": 0,
    }

    try:
        response = fetch_index_response(client=client, retry=False)
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["elapsed_ms"] = round((time.monotonic() - started) * 1000, 3)
        return result

    result["reachable"] = True
    result["status_code"] = response.status_code
    try:
        links = discover_workbooks(response.text)
    except AmfiFetchError as exc:
        result["discovery_error"] = str(exc)
    else:
        result["workbook_link_count"] = len(links)
        result["latest_month"] = max(link.month for link in links).isoformat()
    result["elapsed_ms"] = round((time.monotonic() - started) * 1000, 3)
    return result


def _parse_month_argument(value: str) -> date:
    match = re.fullmatch(r"(?P<year>(?:19|20)\d{2})-(?P<month>0[1-9]|1[0-2])", value)
    if match is None:
        raise AmfiFetchError(f"invalid --month value {value!r}; expected YYYY-MM")
    return date(int(match.group("year")), int(match.group("month")), 1)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point used by ``just probe`` and manual fetches."""
    parser = argparse.ArgumentParser(description="Fetch AMFI monthly workbooks politely")
    parser.add_argument(
        "--probe",
        action="store_true",
        help="check page reachability and emit JSON metadata without downloading",
    )
    parser.add_argument("--month", help="download a single reporting month as YYYY-MM")
    parser.add_argument(
        "--start",
        type=date.fromisoformat,
        help="first month of an inclusive historical backfill (YYYY-MM-DD)",
    )
    parser.add_argument(
        "--end",
        type=date.fromisoformat,
        help="last month of an inclusive historical backfill (YYYY-MM-DD)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("raw_cache/amfi_monthly"),
        help="raw cache directory (default: raw_cache/amfi_monthly)",
    )
    args = parser.parse_args(argv)

    if args.probe:
        metadata = probe()
        print(json.dumps(metadata, indent=2, sort_keys=True))
        return 0 if metadata["reachable"] else 1

    if args.month is not None and (args.start is not None or args.end is not None):
        parser.error("--month cannot be combined with --start or --end")
    if (args.start is None) != (args.end is None):
        parser.error("--start and --end must be supplied together")

    try:
        with new_http_client() as client:
            index_response = fetch_index_response(client=client)
            links = discover_workbooks(index_response.text)
            if args.start is not None and args.end is not None:
                results = download_month_range(
                    links, args.start, args.end, args.out_dir, client=client
                )
                print(
                    json.dumps(
                        {
                            "artifacts": [
                                {
                                    "content_type": artifact.content_type,
                                    "path": str(artifact.path),
                                    "period_month": link.month.isoformat(),
                                    "sha256": artifact.sha256,
                                    "size_bytes": artifact.size_bytes,
                                    "source_url": artifact.source_url,
                                }
                                for link, artifact in results
                            ],
                            "count": len(results),
                            "source_id": SOURCE_ID,
                        },
                        indent=2,
                        sort_keys=True,
                    )
                )
                return 0
            if args.month:
                wanted_month = _parse_month_argument(args.month)
            else:
                wanted_month = max(links, key=_link_priority).month
            month_links = [link for link in links if link.month == wanted_month]
            if not month_links:
                raise AmfiFetchError(f"no workbook published for {wanted_month:%Y-%m}")
            artifact = download_workbook(
                max(month_links, key=_link_priority), args.out_dir, client=client
            )
    except AmfiFetchError as exc:
        print(json.dumps({"error": str(exc), "source_id": SOURCE_ID}, indent=2, sort_keys=True))
        return 1

    print(
        json.dumps(
            {
                "content_type": artifact.content_type,
                "path": str(artifact.path),
                "period_month": wanted_month.isoformat(),
                "sha256": artifact.sha256,
                "size_bytes": artifact.size_bytes,
                "source_id": SOURCE_ID,
                "source_url": artifact.source_url,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
