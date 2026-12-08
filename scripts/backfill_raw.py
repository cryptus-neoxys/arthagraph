#!/usr/bin/env python3
"""Polite, resumable historical backfill for the raw adapter cache.

The scheduled ingest only fetches the newest period. This operator-facing CLI
walks a calendar window and downloads every missing artifact into
``raw_cache/<source>/``. It is deliberately serial, reuses each adapter's own
politeness controls, and never deletes or rewrites completed downloads.

Examples::

    uv run python scripts/backfill_raw.py --dry-run --months 14
    uv run python scripts/backfill_raw.py --sources nsdl_fpi,amfi_monthly --months 6
    uv run python scripts/backfill_raw.py --months 14 --sync-r2
    uv run python scripts/backfill_raw.py --months-list 2025-09,2026-03,2026-04 --sync-r2
"""

from __future__ import annotations

import argparse
import calendar
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from arthagraph_contracts import Cadence, FetchPeriod

from adapters.amfi_monthly.fetch import (
    AmfiFetchError,
    discover_workbooks,
    download_month_range,
    fetch_index_response,
    new_http_client,
)
from adapters.nsdl_fpi.fetch import FetchError, NsdlFpiAdapter, ReportLink
from adapters.tradestat_meidb.fetch import (
    FetchConfig,
    TradeStatFetchError,
    TradeStatMeidbAdapter,
    latest_published_month,
    load_registry_hsn_codes,
)

SOURCE_NAMES = ("nsdl_fpi", "amfi_monthly", "tradestat_meidb")
DEFAULT_MONTHS = 14
DEFAULT_RAW_DIR = Path("raw_cache")
DEFAULT_REGISTRY_DIR = Path("registry")
R2_ENDPOINT_TEMPLATE = "https://{account_id}.r2.cloudflarestorage.com"
CHECKSUM_ENV = {
    "AWS_REQUEST_CHECKSUM_CALCULATION": "when_required",
    "AWS_RESPONSE_CHECKSUM_VALIDATION": "when_required",
}
_MONTH_TOKEN_RE = re.compile(r"([0-9]{4})-([0-9]{2})")


class BackfillError(RuntimeError):
    """Raised when a backfill plan cannot be executed safely."""


@dataclass(frozen=True, slots=True)
class BackfillWindow:
    """Inclusive calendar window for a historical backfill."""

    start_month: date
    end_month: date
    today: date
    selected_months: tuple[date, ...] | None = None

    @property
    def months(self) -> tuple[date, ...]:
        if self.selected_months is not None:
            return self.selected_months
        return _month_sequence(self.start_month, self.end_month)

    @property
    def monthly_end(self) -> date:
        return _last_day(self.end_month)

    @property
    def nsdl_end(self) -> date:
        if self.selected_months is not None:
            return min(self.today, _last_day(self.end_month))
        return self.today


def compute_window(months: int, *, today: date | None = None) -> BackfillWindow:
    """Return the last ``months`` complete calendar months plus today for NSDL.

    Monthly portals publish one workbook per completed month. NSDL publishes
    fortnightly reports through the current month, so its window ends today.
    """
    if months < 1:
        raise ValueError("months must be at least 1")
    current = today or datetime.now(UTC).date()
    current_index = current.year * 12 + (current.month - 1)
    end_index = current_index - 1
    start_index = end_index - (months - 1)
    return BackfillWindow(
        start_month=_month_from_index(start_index),
        end_month=_month_from_index(end_index),
        today=current,
    )


def compute_months_window(months: Sequence[date], *, today: date | None = None) -> BackfillWindow:
    """Return a window over an explicit, possibly non-contiguous month list."""
    selected = tuple(sorted({date(month.year, month.month, 1) for month in months}))
    if not selected:
        raise ValueError("months must not be empty")
    current = today or datetime.now(UTC).date()
    return BackfillWindow(
        start_month=selected[0],
        end_month=selected[-1],
        today=current,
        selected_months=selected,
    )


def parse_months_list(value: str) -> tuple[date, ...]:
    """Parse ``--months-list`` into sorted, de-duplicated first-of-month dates."""
    tokens = [part.strip() for part in value.split(",") if part.strip()]
    if not tokens:
        raise ValueError("months-list must not be empty")
    months: set[date] = set()
    for token in tokens:
        match = _MONTH_TOKEN_RE.fullmatch(token)
        if match is None:
            raise ValueError(f"invalid month {token!r}; expected YYYY-MM")
        year, month = int(match.group(1)), int(match.group(2))
        if year < 1 or not 1 <= month <= 12:
            raise ValueError(f"invalid month {token!r}; expected YYYY-MM")
        months.add(date(year, month, 1))
    return tuple(sorted(months))


def parse_sources(value: str) -> tuple[str, ...]:
    """Parse ``--sources`` and return a stable, de-duplicated source tuple."""
    requested = [part.strip() for part in value.split(",") if part.strip()]
    if not requested:
        raise ValueError("sources must not be empty")
    if "all" in requested:
        if len(requested) != 1:
            raise ValueError("'all' cannot be combined with other sources")
        return SOURCE_NAMES
    unknown = sorted(set(requested) - set(SOURCE_NAMES))
    if unknown:
        raise ValueError(f"unknown source(s): {', '.join(unknown)}")
    return tuple(source for source in SOURCE_NAMES if source in requested)


def plan_counts(window: BackfillWindow, sources: Sequence[str]) -> dict[str, int]:
    """Return the planned period count per source without any network access."""
    counts: dict[str, int] = {}
    if "nsdl_fpi" in sources:
        current_month = date(window.today.year, window.today.month, 1)
        if window.selected_months is not None:
            published = sum(1 for month in window.months if month <= current_month)
            counts["nsdl_fpi"] = published * 2
        else:
            counts["nsdl_fpi"] = len(_month_sequence(window.start_month, current_month)) * 2
    if "amfi_monthly" in sources:
        counts["amfi_monthly"] = len(window.months)
    if "tradestat_meidb" in sources:
        counts["tradestat_meidb"] = len(window.months)
    return counts


def print_plan(
    window: BackfillWindow,
    sources: Sequence[str],
    *,
    registry_dir: Path = DEFAULT_REGISTRY_DIR,
) -> None:
    """Print the human-readable dry-run plan."""
    counts = plan_counts(window, sources)
    if window.selected_months is not None:
        selected = ", ".join(month.strftime("%Y-%m") for month in window.months)
        print(
            f"Backfill months: {selected} ({len(window.months)} selected month(s)); "
            f"NSDL through {window.nsdl_end.isoformat()}"
        )
    else:
        print(
            "Backfill window: "
            f"{window.start_month.isoformat()} .. {window.monthly_end.isoformat()} "
            f"({len(window.months)} complete month(s)); "
            f"NSDL through {window.nsdl_end.isoformat()}"
        )
    for source in SOURCE_NAMES:
        if source not in counts:
            continue
        detail = ""
        if source == "nsdl_fpi":
            detail = " (2 per month estimate; discovery skips unpublished fortnights)"
        elif source == "tradestat_meidb":
            try:
                partner_codes = load_registry_hsn_codes(registry_dir)
            except (OSError, ValueError):
                partner_codes = ()
            tasks_per_month = 2 * 3 * (1 + len(partner_codes))
            detail = (
                f" (2 flows x 3 reports x 1 world + {len(partner_codes)} partner splits "
                f"= {tasks_per_month} pages/month)"
            )
        print(f"  {source}: {counts[source]} period(s){detail}")


def backfill_nsdl(
    window: BackfillWindow,
    out_dir: Path,
    *,
    adapter: NsdlFpiAdapter | Any | None = None,
) -> int:
    """Download every missing fortnightly NSDL report in the window."""
    owns_adapter = adapter is None
    active = adapter or NsdlFpiAdapter()
    try:
        links = active.discover()
        if window.selected_months is not None:
            wanted = set(window.months)
            candidates = (
                link
                for link in links.values()
                if date(link.period_end.year, link.period_end.month, 1) in wanted
            )
        else:
            candidates = (
                link
                for link in links.values()
                if window.start_month <= link.period_end <= window.nsdl_end
            )
        selected = sorted(candidates, key=lambda link: link.period_end)
        downloaded = 0
        for link in selected:
            if nsdl_raw_path(link, out_dir).is_file():
                continue
            active.download(link, out_dir)
            downloaded += 1
        return downloaded
    finally:
        if owns_adapter:
            active.close()


def backfill_amfi(
    window: BackfillWindow,
    out_dir: Path,
    *,
    client: Any | None = None,
    links: Sequence[Any] | None = None,
    on_month_complete: Callable[[], object] | None = None,
) -> int:
    """Download missing monthly AMFI workbooks, preferring revised copies."""
    owns_client = client is None
    active = client or new_http_client()
    try:
        if links is None:
            response = fetch_index_response(client=active)
            links = discover_workbooks(response.text)
        if window.selected_months is not None:
            selected_results: list[Any] = []
            for month in window.months:
                selected_results.extend(
                    download_month_range(
                        links,
                        month,
                        _last_day(month),
                        out_dir,
                        client=active,
                    )
                )
                if on_month_complete is not None:
                    on_month_complete()
            return len(selected_results)
        results = download_month_range(
            links,
            window.start_month,
            window.monthly_end,
            out_dir,
            client=active,
        )
        if on_month_complete is not None:
            on_month_complete()
        return len(results)
    finally:
        if owns_client:
            active.close()


def backfill_tradestat(
    window: BackfillWindow,
    out_dir: Path,
    *,
    registry_dir: Path = DEFAULT_REGISTRY_DIR,
    hsn_codes: Sequence[str] | None = None,
    adapter: TradeStatMeidbAdapter | Any | None = None,
    on_month_complete: Callable[[], object] | None = None,
) -> int:
    """Fetch world and registry-mapped partner pages one month at a time.

    ``TradeStatMeidbAdapter.fetch_many`` keeps ``fetch_checkpoint.json`` on disk,
    so a rerun skips every page whose bytes still match and resumes at the first
    missing page. Calling it per month lets this CLI print ``[month i/M]`` while
    preserving that checkpoint.

    ``on_month_complete`` runs after each monthly manifest is on disk, so
    ``--sync-r2`` can upload every completed month before the next one starts.
    A later failure therefore never strands finished months in the local cache.
    """
    codes = tuple(hsn_codes) if hsn_codes is not None else load_registry_hsn_codes(registry_dir)
    months = list(window.months)
    active = adapter
    if active is None:
        # Clamp to the portal's own published range. The monthly window can
        # include a month the portal has not released yet.
        latest = latest_published_month()
        months = [month for month in months if month <= latest]
        if not months:
            return 0
        if len(months) < len(window.months):
            print(
                f"[tradestat_meidb] portal publishes through {latest:%Y-%m}; skipping newer months",
                file=sys.stderr,
                flush=True,
            )
        active = TradeStatMeidbAdapter(FetchConfig(partner_hsn_codes=codes))
    total = len(months)
    completed = 0
    for index, month in enumerate(months, 1):
        print(f"[month {index}/{total}] {month:%Y-%m}", file=sys.stderr, flush=True)
        artifacts = active.fetch_many(
            FetchPeriod(start=month, end=_last_day(month), cadence=Cadence.MONTHLY),
            out_dir,
        )
        completed += len(artifacts)
        if on_month_complete is not None:
            on_month_complete()
    return completed


def nsdl_raw_path(link: ReportLink, out_dir: Path) -> Path:
    """Resolve the same filename the NSDL adapter writes for a report link."""
    filename = Path(urlparse(link.url).path).name or (
        f"FIIInvestSector_{link.period_end:%b%d%Y}.html"
    )
    return out_dir / filename


def sync_raw_to_r2(
    sources: Sequence[str],
    raw_dir: Path,
    *,
    env: Mapping[str, str] | None = None,
    dry_run: bool = False,
    runner: Callable[..., Any] = subprocess.run,
) -> tuple[tuple[str, ...], ...]:
    """Sync each source's raw cache to R2 ``/raw/<source>`` without deleting."""
    active_env = dict(os.environ if env is None else env)
    bucket = active_env.get("R2_BUCKET_NAME", "").strip()
    account_id = active_env.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    if not bucket:
        raise BackfillError("R2_BUCKET_NAME is required for --sync-r2")
    if not account_id:
        raise BackfillError("CLOUDFLARE_ACCOUNT_ID is required for --sync-r2")

    endpoint = R2_ENDPOINT_TEMPLATE.format(account_id=account_id)
    child_env = dict(active_env)
    child_env.update(CHECKSUM_ENV)
    commands: list[tuple[str, ...]] = []
    for source in SOURCE_NAMES:
        if source not in sources:
            continue
        source_dir = raw_dir / source
        if not source_dir.is_dir():
            continue
        command = (
            "aws",
            "s3",
            "sync",
            str(source_dir),
            f"s3://{bucket}/raw/{source}",
            "--endpoint-url",
            endpoint,
            "--only-show-errors",
        )
        commands.append(command)
        if dry_run:
            print(" ".join(command))
            continue
        runner(list(command), check=True, env=child_env)
    return tuple(commands)


def run_backfill(
    window: BackfillWindow,
    sources: Sequence[str],
    *,
    raw_dir: Path = DEFAULT_RAW_DIR,
    registry_dir: Path = DEFAULT_REGISTRY_DIR,
    dry_run: bool = False,
    sync_r2: bool = False,
) -> dict[str, int]:
    """Execute the selected backfills and return completed period counts."""
    if dry_run:
        print_plan(window, sources, registry_dir=registry_dir)
        if sync_r2:
            sync_raw_to_r2(sources, raw_dir, dry_run=True)
        return plan_counts(window, sources)

    results: dict[str, int] = {}
    for source in sources:
        print(f"[source] {source}", file=sys.stderr, flush=True)
        out_dir = raw_dir / source
        if source == "nsdl_fpi":
            results[source] = backfill_nsdl(window, out_dir)
        elif source == "amfi_monthly":
            results[source] = backfill_amfi(
                window,
                out_dir,
                on_month_complete=(
                    partial(sync_raw_to_r2, (source,), raw_dir) if sync_r2 else None
                ),
            )
        else:
            results[source] = backfill_tradestat(
                window,
                out_dir,
                registry_dir=registry_dir,
                on_month_complete=(
                    partial(sync_raw_to_r2, (source,), raw_dir) if sync_r2 else None
                ),
            )
        if sync_r2 and source != "tradestat_meidb":
            # NSDL has no month boundary and AMFI may finish before a later
            # source fails; upload each completed source immediately.
            sync_raw_to_r2((source,), raw_dir)

    if sync_r2:
        # Idempotent final sweep for sources without a per-month boundary and
        # for any fallback files. TradeStat months were already uploaded above.
        sync_raw_to_r2(sources, raw_dir)
    return results


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sources",
        default="all",
        help="comma-separated subset of nsdl_fpi,amfi_monthly,tradestat_meidb (default: all)",
    )
    parser.add_argument(
        "--months",
        type=int,
        default=None,
        help=f"number of complete calendar months to backfill (default: {DEFAULT_MONTHS})",
    )
    parser.add_argument(
        "--months-list",
        default=None,
        help=(
            "comma-separated completed YYYY-MM months to fetch, e.g. "
            "2025-09,2026-03,2026-04 (overrides --months)"
        ),
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=DEFAULT_RAW_DIR,
        help=f"raw cache root (default: {DEFAULT_RAW_DIR})",
    )
    parser.add_argument(
        "--registry-dir",
        type=Path,
        default=DEFAULT_REGISTRY_DIR,
        help=f"registry root for TradeStat partner mappings (default: {DEFAULT_REGISTRY_DIR})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the planned periods and R2 commands without fetching",
    )
    parser.add_argument(
        "--sync-r2",
        action="store_true",
        help="upload each source cache to s3://$R2_BUCKET_NAME/raw after fetching",
    )
    args = parser.parse_args(argv)

    try:
        sources = parse_sources(args.sources)
        if args.months_list is not None:
            window = compute_months_window(parse_months_list(args.months_list))
        else:
            window = compute_window(DEFAULT_MONTHS if args.months is None else args.months)
        results = run_backfill(
            window,
            sources,
            raw_dir=args.raw_dir,
            registry_dir=args.registry_dir,
            dry_run=args.dry_run,
            sync_r2=args.sync_r2,
        )
    except (
        AmfiFetchError,
        BackfillError,
        FetchError,
        TradeStatFetchError,
        ValueError,
    ) as exc:
        print(json.dumps({"error": str(exc), "ok": False}, sort_keys=True))
        return 2

    print(json.dumps({"ok": True, "periods": results}, sort_keys=True))
    return 0


def _month_from_index(index: int) -> date:
    year, month_index = divmod(index, 12)
    return date(year, month_index + 1, 1)


def _month_sequence(start: date, end: date) -> tuple[date, ...]:
    first = date(start.year, start.month, 1)
    last = date(end.year, end.month, 1)
    if last < first:
        return ()
    months: list[date] = []
    cursor = first
    while cursor <= last:
        months.append(cursor)
        cursor = _month_from_index(cursor.year * 12 + cursor.month)
    return tuple(months)


def _last_day(month: date) -> date:
    return date(month.year, month.month, calendar.monthrange(month.year, month.month)[1])


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
