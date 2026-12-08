#!/usr/bin/env python3
"""Zero-cost production healthcheck and deduplicated incident reporting.

Runs six live invariants against the public site and the R2 origin, writes a
Markdown table to ``$GITHUB_STEP_SUMMARY``, and keeps exactly one open GitHub
issue labeled ``prod-incident`` while anything is broken.

The module is deliberately stdlib-only and side-effect free until ``main`` runs,
so ``tests/test_healthcheck.py`` can exercise every branch offline.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.platform import GUARDRAILS, PATHS  # noqa: E402

MARKER = "<!-- arthagraph-prod-incident -->"
LABEL = "prod-incident"
TIMEOUT_SECONDS = 20
# The release manifest grows with the registry; 64 KiB truncates real releases.
MAX_BODY_BYTES = 4 * 1024 * 1024
GIB = 1024**3
# Cloudflare's edge rejects Python's default ``Python-urllib/*`` agent with
# HTTP 403 (Error 1010), so every request carries an explicit identity.
USER_AGENT = "ArthaGraph-Healthcheck/1.0 (+https://github.com/cryptus-neoxys/arthagraph)"
DEFAULT_HEADERS = {"User-Agent": USER_AGENT, "Accept": "*/*"}


class HealthcheckError(RuntimeError):
    """Raised when a request cannot be made at all."""


@dataclass(frozen=True)
class HttpResult:
    status: int
    headers: dict[str, list[str]]
    body: bytes

    def header(self, name: str) -> str | None:
        values = self.headers.get(name.lower(), [])
        return values[0] if values else None

    def header_values(self, name: str) -> list[str]:
        return self.headers.get(name.lower(), [])


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str


Fetch = Callable[..., HttpResult]
SizeProvider = Callable[[], int]


def _headers(message: Any) -> dict[str, list[str]]:
    collected: dict[str, list[str]] = {}
    for name, value in message.items():
        collected.setdefault(str(name).lower(), []).append(str(value))
    return collected


def http_request(
    url: str,
    headers: Mapping[str, str] | None = None,
    *,
    method: str = "GET",
) -> HttpResult:
    """One bounded request. HTTP errors are returned, transport errors raise."""
    request = urllib.request.Request(  # noqa: S310 - https healthcheck URLs only
        url, headers={**DEFAULT_HEADERS, **(headers or {})}, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
            body = b"" if method == "HEAD" else response.read(MAX_BODY_BYTES)
            return HttpResult(status=response.status, headers=_headers(response.headers), body=body)
    except urllib.error.HTTPError as error:
        body = b"" if method == "HEAD" else error.read(4 * 1024)
        return HttpResult(status=error.code, headers=_headers(error.headers), body=body)
    except Exception as error:
        raise HealthcheckError(f"{method} {url} failed: {error}") from error


def _json(result: HttpResult) -> Any:
    return json.loads(result.body.decode("utf-8"))


def _age_days(snapshot: str, today: date) -> int:
    parsed = date.fromisoformat(snapshot)
    return (today - parsed).days


def _fail(name: str, *reasons: str) -> Check:
    return Check(name=name, ok=False, detail="; ".join(reason for reason in reasons if reason))


def _pass(name: str, detail: str) -> Check:
    return Check(name=name, ok=True, detail=detail)


def check_pages(fetch: Fetch, site: str) -> Check:
    """Invariant 1: home and /explore/ 200; /explore/ has one wasm CSP."""
    try:
        home = fetch(f"{site}/", {})
        explore = fetch(f"{site}/explore/", {})
    except HealthcheckError as error:
        return _fail("site pages and explore CSP", str(error))

    reasons: list[str] = []
    if home.status != 200:
        reasons.append(f"/ returned HTTP {home.status}")
    if explore.status != 200:
        reasons.append(f"/explore/ returned HTTP {explore.status}")
    policies = explore.header_values("content-security-policy")
    if len(policies) != 1:
        reasons.append(f"/explore/ emitted {len(policies)} CSP headers, expected 1")
    elif "'wasm-unsafe-eval'" not in policies[0]:
        reasons.append("/explore/ CSP is missing 'wasm-unsafe-eval'")
    if reasons:
        return _fail("site pages and explore CSP", *reasons)
    return _pass("site pages and explore CSP", "both pages 200; one wasm-enabled CSP")


def _check_single_manifest(
    fetch: Fetch,
    url: str,
    label: str,
    today: date,
    sla_days: int,
) -> tuple[Check, dict[str, Any] | None]:
    try:
        result = fetch(url, {"Accept": "application/json"})
    except HealthcheckError as error:
        return _fail(label, str(error)), None
    if result.status != 200:
        return _fail(label, f"{url} returned HTTP {result.status}"), None
    try:
        payload = _json(result)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        return _fail(label, f"{url} is not valid JSON: {error}"), None
    if not isinstance(payload, dict):
        return _fail(label, f"{url} is not a JSON object"), None
    snapshot = payload.get("snapshot_date")
    if not isinstance(snapshot, str):
        return _fail(label, f"{url} has no snapshot_date"), None
    try:
        age = _age_days(snapshot, today)
    except ValueError:
        return _fail(label, f"{url} has invalid snapshot_date {snapshot!r}"), None
    if age > sla_days:
        return _fail(label, f"{url} snapshot is {age} days old (SLA {sla_days})"), None
    return _pass(label, f"snapshot {snapshot} is {age} days old"), payload


def check_manifests(
    fetch: Fetch,
    r2: str,
    today: date,
    sla_days: int = GUARDRAILS.freshness_sla_days,
) -> tuple[Check, dict[str, Any] | None]:
    """Invariant 2: both R2 manifest aliases are valid, fresh JSON.

    ``ingest-and-publish.yml`` publishes ``latest.json`` and the canonical
    manifest to R2; the site origin only gets a build-time copy, so the R2
    pointers are the source of truth.
    """
    alias_check, _ = _check_single_manifest(
        fetch,
        f"{r2}{PATHS.api}/releases/latest.json",
        "R2 release manifest alias",
        today,
        sla_days,
    )
    r2_check, manifest = _check_single_manifest(
        fetch,
        f"{r2}{PATHS.data}/releases/manifest.json",
        "R2 release manifest",
        today,
        sla_days,
    )
    if alias_check.ok and r2_check.ok:
        return (
            _pass("release manifests fresh", f"{alias_check.detail}; {r2_check.detail}"),
            manifest,
        )
    detail = "; ".join(
        f"{check.name}: {check.detail}" for check in (alias_check, r2_check) if not check.ok
    )
    return _fail("release manifests fresh", detail), manifest


def check_wasm(fetch: Fetch, r2: str) -> Check:
    """Invariant 3: pinned WASM has the static-asset headers agents rely on."""
    url = f"{r2}{PATHS.wasm}/duckdb-mvp.wasm"
    try:
        result = fetch(url, {}, method="HEAD")  # type: ignore[call-arg]
    except HealthcheckError as error:
        return _fail("duckdb wasm headers", str(error))
    reasons: list[str] = []
    if result.status != 200:
        reasons.append(f"HTTP {result.status}")
    content_type = (result.header("content-type") or "").lower()
    if not content_type.startswith("application/wasm"):
        reasons.append(f"content-type is {content_type or 'missing'}")
    if (result.header("accept-ranges") or "").lower() != "bytes":
        reasons.append("accept-ranges is not bytes")
    if "immutable" not in (result.header("cache-control") or "").lower():
        reasons.append("cache-control is not immutable")
    if reasons:
        return _fail("duckdb wasm headers", *reasons)
    return _pass("duckdb wasm headers", "application/wasm, ranges, immutable")


def _parquet_path(manifest: dict[str, Any] | None) -> str | None:
    if not manifest:
        return None
    files = manifest.get("files")
    if not isinstance(files, list):
        return None
    for record in files:
        if not isinstance(record, dict):
            continue
        path = record.get("path")
        if isinstance(path, str) and path.startswith("v1/") and path.endswith(".parquet"):
            return path
    return None


def check_parquet_range(
    fetch: Fetch,
    r2: str,
    manifest: dict[str, Any] | None,
) -> Check:
    """Invariant 4: a manifest Parquet object answers a real range request."""
    path = _parquet_path(manifest)
    if path is None:
        return _fail("parquet range read", "manifest lists no v1 Parquet object")
    url = f"{r2}/{path}"
    try:
        result = fetch(url, {"Range": "bytes=0-3"})
    except HealthcheckError as error:
        return _fail("parquet range read", str(error))
    reasons: list[str] = []
    if result.status != 206:
        reasons.append(f"HTTP {result.status}, expected 206")
    if result.body[:4] != b"PAR1":
        reasons.append(f"magic bytes are {result.body[:4]!r}, expected b'PAR1'")
    if reasons:
        return _fail("parquet range read", *reasons)
    return _pass("parquet range read", path)


def check_og(fetch: Fetch, site: str) -> Check:
    """Invariant 5: the default OG card is a real PNG."""
    url = f"{site}/og/default.png"
    try:
        result = fetch(url, {})
    except HealthcheckError as error:
        return _fail("default OG card", str(error))
    reasons: list[str] = []
    if result.status != 200:
        reasons.append(f"HTTP {result.status}")
    content_type = (result.header("content-type") or "").lower()
    if not content_type.startswith("image/png"):
        reasons.append(f"content-type is {content_type or 'missing'}")
    if reasons:
        return _fail("default OG card", *reasons)
    return _pass("default OG card", "image/png")


def check_r2_size(
    size_bytes: SizeProvider, warn_gb: int = GUARDRAILS.r2_free_tier_warn_gb
) -> Check:
    """Invariant 6: bucket total stays under the free-tier warning line."""
    limit = warn_gb * GIB
    try:
        total = size_bytes()
    except Exception as error:
        return _fail("R2 free-tier headroom", f"cannot measure bucket size: {error}")
    human = f"{total / GIB:.2f} GiB"
    if total >= limit:
        return _fail("R2 free-tier headroom", f"{human} exceeds the {warn_gb} GiB warning line")
    return _pass("R2 free-tier headroom", f"{human} of {warn_gb} GiB")


def aws_r2_size(bucket: str, account_id: str) -> int:
    """Sum every object with paginated ``aws s3api list-objects-v2`` calls."""
    endpoint = f"https://{account_id}.r2.cloudflarestorage.com"
    total = 0
    token: str | None = None
    while True:
        command = [
            "aws",
            "s3api",
            "list-objects-v2",
            "--bucket",
            bucket,
            "--endpoint-url",
            endpoint,
            "--output",
            "json",
            "--query",
            "{sizes: Contents[].Size, next: NextContinuationToken}",
        ]
        if token:
            command.extend(["--continuation-token", token])
        output = subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            timeout=120,
        ).stdout
        page = json.loads(output or "{}")
        total += sum(int(size) for size in page.get("sizes") or [])
        token = page.get("next")
        if not token:
            return total


def run_checks(
    *,
    fetch: Fetch = http_request,
    site: str,
    r2: str,
    today: date,
    size_bytes: SizeProvider,
    sla_days: int = GUARDRAILS.freshness_sla_days,
    warn_gb: int = GUARDRAILS.r2_free_tier_warn_gb,
) -> list[Check]:
    manifest_check, manifest = check_manifests(fetch, r2, today, sla_days)
    return [
        check_pages(fetch, site),
        manifest_check,
        check_wasm(fetch, r2),
        check_parquet_range(fetch, r2, manifest),
        check_og(fetch, site),
        check_r2_size(size_bytes, warn_gb),
    ]


def render_summary(checks: list[Check], now: datetime) -> str:
    rows = [
        "## ArthaGraph production healthcheck",
        "",
        f"Checked at `{now.isoformat(timespec='seconds')}`.",
        "",
        "| Check | Result | Detail |",
        "| --- | --- | --- |",
    ]
    for check in checks:
        status = "PASS" if check.ok else "FAIL"
        rows.append(f"| {check.name} | {status} | {check.detail} |")
    return "\n".join(rows) + "\n"


def render_issue_body(checks: list[Check], now: datetime) -> str:
    failing = [check for check in checks if not check.ok]
    lines = [
        MARKER,
        f"Production healthcheck failed at `{now.isoformat(timespec='seconds')}`.",
        "",
        "| Check | Detail |",
        "| --- | --- |",
    ]
    for check in failing:
        lines.append(f"| {check.name} | {check.detail} |")
    lines.extend(
        [
            "",
            "This issue is deduplicated by the `prod-incident` label and the hidden marker.",
            "It closes automatically when a later run passes every invariant.",
            "",
            "Runbook: `docs/RUNBOOK.md`.",
        ]
    )
    return "\n".join(lines) + "\n"


def decide_incident_action(*, failures: bool, open_issue: int | None) -> str:
    """Pure state machine: create, update, close, or leave alone."""
    if failures and open_issue is None:
        return "create"
    if failures:
        return "update"
    if open_issue is not None:
        return "close"
    return "noop"


def _gh(*args: str) -> str:
    output = subprocess.run(
        ["gh", *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return output.stdout


def find_open_incidents() -> list[int]:
    raw = _gh(
        "issue",
        "list",
        "--label",
        LABEL,
        "--state",
        "open",
        "--limit",
        "50",
        "--json",
        "number,body",
    )
    issues = json.loads(raw or "[]")
    marked = [int(issue["number"]) for issue in issues if MARKER in str(issue.get("body", ""))]
    unmarked = [int(issue["number"]) for issue in issues if int(issue["number"]) not in marked]
    return marked + unmarked


def _ensure_label() -> None:
    subprocess.run(
        [
            "gh",
            "label",
            "create",
            LABEL,
            "--color",
            "B60205",
            "--description",
            "Production healthcheck incident",
            "--force",
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )


def manage_incident(checks: list[Check], now: datetime) -> str:
    failing = [check for check in checks if not check.ok]
    open_issues = find_open_incidents()
    open_issue = open_issues[0] if open_issues else None
    action = decide_incident_action(failures=bool(failing), open_issue=open_issue)
    if action == "noop":
        return "noop"
    if action == "create":
        _ensure_label()
        _gh(
            "issue",
            "create",
            "--title",
            "prod-incident: production healthcheck failed",
            "--label",
            LABEL,
            "--body",
            render_issue_body(checks, now),
        )
        return "create"
    if action == "update":
        if open_issue is None:
            raise HealthcheckError("update requested without an open incident issue")
        _gh("issue", "edit", str(open_issue), "--body", render_issue_body(checks, now))
        for duplicate in open_issues[1:]:
            _gh(
                "issue",
                "close",
                str(duplicate),
                "--comment",
                f"Duplicate incident superseded by #{open_issue}.",
            )
        return "update"
    if not open_issues:
        raise HealthcheckError("close requested without an open incident issue")
    for number in open_issues:
        _gh(
            "issue",
            "close",
            str(number),
            "--comment",
            f"Recovered at `{now.isoformat(timespec='seconds')}`: all production invariants pass.",
        )
    return "close"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", default=os.environ.get("PUBLIC_SITE_URL", ""))
    parser.add_argument("--r2", default=os.environ.get("R2_PUBLIC_URL", ""))
    parser.add_argument("--now", default=None, help="ISO-8601 timestamp override for tests")
    parser.add_argument("--dry-run", action="store_true", help="Skip GitHub issue mutations")
    args = parser.parse_args(argv)

    site = args.site.rstrip("/")
    r2 = args.r2.rstrip("/")
    if not site or not r2:
        print("::error::PUBLIC_SITE_URL and R2_PUBLIC_URL must be set", file=sys.stderr)
        return 2
    now = datetime.fromisoformat(args.now) if args.now else datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    today = now.date()

    bucket = os.environ.get("R2_BUCKET_NAME", "")
    account = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")

    def size_bytes() -> int:
        if not bucket or not account:
            raise ValueError("R2_BUCKET_NAME and CLOUDFLARE_ACCOUNT_ID are required")
        return aws_r2_size(bucket, account)

    checks = run_checks(fetch=http_request, site=site, r2=r2, today=today, size_bytes=size_bytes)
    summary = render_summary(checks, now)
    print(summary)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(summary)

    failures = [check for check in checks if not check.ok]
    if not args.dry_run:
        action = manage_incident(checks, now)
        print(f"incident action: {action}", file=sys.stderr)
    if failures:
        for check in failures:
            print(f"::error::{check.name}: {check.detail}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
