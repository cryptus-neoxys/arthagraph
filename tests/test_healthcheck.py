"""Offline tests for the zero-cost production healthcheck and incident bot."""

from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def _load_module() -> Any:
    spec = importlib.util.spec_from_file_location(
        "arthagraph_healthcheck", ROOT / ".github" / "scripts" / "healthcheck.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


healthcheck = _load_module()

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
TODAY = NOW.date()
SITE = "https://example.test"
R2 = "https://r2.example.test"
PARQUET = "v1/fact_trade_hsn/year=2026/data.parquet"


def _manifest(snapshot: str = "2026-11-30") -> dict[str, Any]:
    return {
        "release_id": "rel-2026-11-30-deadbeef",
        "snapshot_date": snapshot,
        "files": [
            {"path": "sectors/chemicals.json"},
            {"path": PARQUET},
        ],
    }


def _result(
    status: int = 200,
    body: bytes = b"",
    headers: Mapping[str, Any] | None = None,
) -> Any:
    normalized: dict[str, list[str]] = {}
    for name, value in (headers or {}).items():
        normalized[name.lower()] = [value] if isinstance(value, str) else list(value)
    return healthcheck.HttpResult(status=status, headers=normalized, body=body)


class FakeFetch:
    def __init__(self, routes: dict[str, Any]) -> None:
        self.routes = routes
        self.calls: list[tuple[str, Mapping[str, str], str]] = []

    def __call__(
        self,
        url: str,
        headers: Mapping[str, str] | None = None,
        method: str = "GET",
    ) -> Any:
        self.calls.append((url, headers or {}, method))
        route = self.routes.get(url)
        if route is None:
            raise healthcheck.HealthcheckError(f"no route for {url}")
        return route(headers or {}, method) if callable(route) else route


class _FakeResponse:
    def __init__(self, result: Any) -> None:
        self.status = result.status
        # Real response headers expose one scalar value per item, not the
        # normalized list-of-values shape HttpResult stores.
        self.headers = {name: values[0] for name, values in result.headers.items()}
        self._body = result.body

    def read(self, _size: int = -1) -> bytes:
        return self._body

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_exc: object) -> bool:
        return False


class FakeUrlopen:
    """Capture the real ``urllib.request.Request`` objects ``http_request`` builds."""

    def __init__(self, routes: dict[str, Any]) -> None:
        self.routes = routes
        self.requests: list[Any] = []

    def __call__(self, request: Any, timeout: float) -> Any:
        self.requests.append(request)
        return _FakeResponse(self.routes[request.full_url])


def default_routes(snapshot: str = "2026-11-30") -> dict[str, Any]:
    manifest = _manifest(snapshot)
    return {
        f"{SITE}/": _result(200, b"<html></html>", {"content-type": "text/html"}),
        f"{SITE}/explore/": _result(
            200,
            b"<html></html>",
            {"content-security-policy": "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'"},
        ),
        f"{R2}/api/v1/releases/latest.json": _result(
            200, json.dumps(manifest).encode(), {"content-type": "application/json"}
        ),
        f"{R2}/v1/releases/manifest.json": _result(
            200, json.dumps(manifest).encode(), {"content-type": "application/json"}
        ),
        f"{R2}/wasm/duckdb-mvp.wasm": _result(
            200,
            b"",
            {
                "content-type": "application/wasm",
                "accept-ranges": "bytes",
                "cache-control": "public, max-age=31536000, immutable",
            },
        ),
        f"{R2}/{PARQUET}": _result(206, b"PAR1", {"content-range": "bytes 0-3/1234"}),
        f"{SITE}/og/default.png": _result(200, b"\x89PNG", {"content-type": "image/png"}),
    }


def run(fetch: FakeFetch, *, size: int = 1024) -> list[Any]:
    return healthcheck.run_checks(
        fetch=fetch,
        site=SITE,
        r2=R2,
        today=TODAY,
        size_bytes=lambda: size,
    )


def test_all_six_invariants_pass() -> None:
    checks = run(FakeFetch(default_routes()))
    assert len(checks) == 6
    assert all(check.ok for check in checks), [check.detail for check in checks]
    names = {check.name for check in checks}
    assert "site pages and explore CSP" in names
    assert "parquet range read" in names
    assert "R2 free-tier headroom" in names


def test_every_outbound_request_uses_the_healthcheck_user_agent(monkeypatch: Any) -> None:
    fake = FakeUrlopen(default_routes())
    monkeypatch.setattr(healthcheck.urllib.request, "urlopen", fake)

    checks = healthcheck.run_checks(
        fetch=healthcheck.http_request,
        site=SITE,
        r2=R2,
        today=TODAY,
        size_bytes=lambda: 1024,
    )

    assert all(check.ok for check in checks), [check.detail for check in checks]
    urls = [request.full_url for request in fake.requests]
    assert f"{R2}/api/v1/releases/latest.json" in urls
    assert f"{R2}/v1/releases/manifest.json" in urls
    assert f"{SITE}/api/v1/releases/latest.json" not in urls
    accepts = {request.full_url: request.get_header("Accept") for request in fake.requests}
    assert accepts[f"{R2}/api/v1/releases/latest.json"] == "application/json"
    assert accepts[f"{R2}/v1/releases/manifest.json"] == "application/json"
    for request in fake.requests:
        assert request.get_header("User-agent") == healthcheck.USER_AGENT
        assert request.get_header("Accept") in {"*/*", "application/json"}


def test_explore_must_emit_exactly_one_wasm_csp() -> None:
    routes = default_routes()
    routes[f"{SITE}/explore/"] = _result(
        200,
        b"",
        {
            "content-security-policy": [
                "default-src 'self'",
                "script-src 'self' 'wasm-unsafe-eval'",
            ]
        },
    )
    check = healthcheck.check_pages(FakeFetch(routes), SITE)
    assert not check.ok
    assert "2 CSP headers" in check.detail

    routes[f"{SITE}/explore/"] = _result(
        200, b"", {"content-security-policy": "default-src 'self'"}
    )
    check = healthcheck.check_pages(FakeFetch(routes), SITE)
    assert not check.ok
    assert "wasm-unsafe-eval" in check.detail


def test_manifest_freshness_boundary_is_the_platform_sla() -> None:
    fresh = (TODAY - timedelta(days=21)).isoformat()
    stale = (TODAY - timedelta(days=22)).isoformat()
    assert healthcheck.check_manifests(FakeFetch(default_routes(fresh)), R2, TODAY)[0].ok
    check, _ = healthcheck.check_manifests(FakeFetch(default_routes(stale)), R2, TODAY)
    assert not check.ok
    assert "22 days old" in check.detail


def test_manifest_must_be_valid_json_object() -> None:
    routes = default_routes()
    routes[f"{R2}/v1/releases/manifest.json"] = _result(200, b"not-json")
    check, _ = healthcheck.check_manifests(FakeFetch(routes), R2, TODAY)
    assert not check.ok
    assert "not valid JSON" in check.detail

    routes[f"{R2}/api/v1/releases/latest.json"] = _result(404, b"{}")
    check, _ = healthcheck.check_manifests(FakeFetch(routes), R2, TODAY)
    assert not check.ok
    assert "HTTP 404" in check.detail


def test_a_large_but_valid_manifest_is_accepted() -> None:
    manifest = _manifest()
    manifest["files"].extend(
        {"path": f"entities/INE{i:09d}.json", "schema_name": "EntitySlice"} for i in range(2000)
    )
    assert len(json.dumps(manifest).encode()) > 64 * 1024
    routes = default_routes()
    routes[f"{R2}/v1/releases/manifest.json"] = _result(
        200, json.dumps(manifest).encode(), {"content-type": "application/json"}
    )
    routes[f"{R2}/api/v1/releases/latest.json"] = _result(
        200, json.dumps(manifest).encode(), {"content-type": "application/json"}
    )
    check, parsed = healthcheck.check_manifests(FakeFetch(routes), R2, TODAY)
    assert check.ok
    assert parsed is not None and len(parsed["files"]) > 600


def test_wasm_headers_require_type_ranges_and_immutable_cache() -> None:
    routes = default_routes()
    routes[f"{R2}/wasm/duckdb-mvp.wasm"] = _result(
        200,
        b"",
        {"content-type": "application/octet-stream", "accept-ranges": "bytes"},
    )
    check = healthcheck.check_wasm(FakeFetch(routes), R2)
    assert not check.ok
    assert "content-type" in check.detail
    assert "immutable" in check.detail


def test_parquet_range_requires_206_and_par1() -> None:
    routes = default_routes()
    routes[f"{R2}/{PARQUET}"] = _result(200, b"PAR1")
    check = healthcheck.check_parquet_range(FakeFetch(routes), R2, _manifest())
    assert not check.ok
    assert "expected 206" in check.detail

    routes[f"{R2}/{PARQUET}"] = _result(206, b"NOTP")
    check = healthcheck.check_parquet_range(FakeFetch(routes), R2, _manifest())
    assert not check.ok
    assert "PAR1" in check.detail

    check = healthcheck.check_parquet_range(FakeFetch(routes), R2, {"files": []})
    assert not check.ok
    assert "no v1 Parquet" in check.detail


def test_og_card_requires_png_content_type() -> None:
    routes = default_routes()
    routes[f"{SITE}/og/default.png"] = _result(200, b"", {"content-type": "text/html"})
    check = healthcheck.check_og(FakeFetch(routes), SITE)
    assert not check.ok
    assert "text/html" in check.detail


def test_r2_size_warns_at_the_free_tier_line() -> None:
    assert healthcheck.check_r2_size(lambda: 6 * 1024**3).ok
    at_limit = healthcheck.check_r2_size(lambda: 7 * 1024**3)
    assert not at_limit.ok
    assert "7 GiB" in at_limit.detail

    def broken() -> int:
        raise ValueError("no credentials")

    check = healthcheck.check_r2_size(broken)
    assert not check.ok
    assert "no credentials" in check.detail


def test_incident_state_machine_deduplicates() -> None:
    decide = healthcheck.decide_incident_action
    assert decide(failures=True, open_issue=None) == "create"
    assert decide(failures=True, open_issue=42) == "update"
    assert decide(failures=False, open_issue=42) == "close"
    assert decide(failures=False, open_issue=None) == "noop"


def test_failure_updates_one_issue_and_closes_duplicates(monkeypatch: Any) -> None:
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(healthcheck, "find_open_incidents", lambda: [11, 12])
    monkeypatch.setattr(healthcheck, "_gh", lambda *args: calls.append(args) or "")
    checks = [healthcheck.Check(name="site pages", ok=False, detail="HTTP 503")]
    assert healthcheck.manage_incident(checks, NOW) == "update"
    assert calls[0][:3] == ("issue", "edit", "11")
    assert calls[1][:3] == ("issue", "close", "12")
    assert "Duplicate incident superseded by #11" in calls[1][4]


def test_recovery_closes_every_open_incident(monkeypatch: Any) -> None:
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(healthcheck, "find_open_incidents", lambda: [21, 22])
    monkeypatch.setattr(healthcheck, "_gh", lambda *args: calls.append(args) or "")
    checks = [healthcheck.Check(name="site pages", ok=True, detail="ok")]
    assert healthcheck.manage_incident(checks, NOW) == "close"
    assert [call[:3] for call in calls] == [
        ("issue", "close", "21"),
        ("issue", "close", "22"),
    ]


def test_issue_and_summary_include_exact_failures_and_timestamps() -> None:
    checks = run(FakeFetch(default_routes()))
    checks[1] = healthcheck.Check(name="release manifests fresh", ok=False, detail="HTTP 503")
    body = healthcheck.render_issue_body(checks, NOW)
    assert healthcheck.MARKER in body
    assert "release manifests fresh" in body
    assert "HTTP 503" in body
    assert "2026-12-08T12:00:00+00:00" in body
    assert body.count("<!-- arthagraph-prod-incident -->") == 1

    summary = healthcheck.render_summary(checks, NOW)
    assert "| Check | Result | Detail |" in summary
    assert "| release manifests fresh | FAIL | HTTP 503 |" in summary
    assert summary.count("FAIL") == 1


def test_age_helper_accepts_iso_dates_only() -> None:
    assert healthcheck._age_days("2026-12-01", date(2026, 12, 8)) == 7
    try:
        healthcheck._age_days("not-a-date", date(2026, 12, 8))
    except ValueError:
        pass
    else:  # pragma: no cover - defensive
        raise AssertionError("invalid dates must raise")
