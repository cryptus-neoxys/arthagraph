"""Fetch, discovery, probe, and CLI tests for the NSDL adapter."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from arthagraph_contracts import AdapterProtocol, Cadence, FetchPeriod

from adapters.nsdl_fpi import fetch as fetch_module
from adapters.nsdl_fpi.fetch import (
    FetchError,
    NsdlFpiAdapter,
    PoliteRateLimiter,
    ReportLink,
    parse_selection_page,
    probe,
)

from .conftest import STANDARD_FIXTURE, TEST_REGISTRY

PERIOD_END = date(2026, 11, 30)
PROVENANCE_ID = "prov:nsdl_fpi_sectoral:2026-11-30"
REPORT_BYTES = b"<html><body>representative report</body></html>"
_SELECTION_OPTIONS = (
    ("Nov302026", "NOV 30, 2026"),
    ("Nov152026", "NOV 15, 2026"),
    ("July312025", "JULY 31, 2025"),
)
SELECTION_HTML = (
    '<html><body><form><select name="ddlfortnighly" id="ddlfortnighly">'
    + "".join(
        '<option value="~/StaticReports/Fortnightly_Sector_wise_FII_Investment_Data/'
        f'FIIInvestSector_{filename}.html">{label}</option>'
        for filename, label in _SELECTION_OPTIONS
    )
    + '<option value="~/StaticReports/Fortnightly_Sector_wise_FII_Investment_Data/'
    'FIIInvestSectorMay152020.html">May 15, 2020</option>'
    "</select></form></body></html>"
)


def _client(handler: httpx.MockTransport) -> httpx.Client:
    return httpx.Client(transport=handler, follow_redirects=True)


def _adapter(
    client: httpx.Client,
    *,
    now: list[datetime] | None = None,
    sleeps: list[float] | None = None,
    max_retries: int = 2,
) -> NsdlFpiAdapter:
    clock = [100.0]

    def sleeper(seconds: float) -> None:
        if sleeps is not None:
            sleeps.append(seconds)
        clock[0] += seconds

    return NsdlFpiAdapter(
        client=client,
        sector_registry_path=TEST_REGISTRY,
        rate_limit_seconds=0.0,
        max_retries=max_retries,
        backoff_seconds=1.0,
        clock=lambda: clock[0],
        sleep=sleeper,
        now=(lambda: now[0]) if now is not None else None,
    )


def test_selection_page_discovery_parses_irregular_filenames() -> None:
    links = parse_selection_page(SELECTION_HTML)

    assert sorted(links) == [
        date(2020, 5, 15),
        date(2025, 7, 31),
        date(2026, 11, 15),
        date(2026, 11, 30),
    ]
    latest = links[PERIOD_END]
    assert latest.url == (
        "https://www.fpi.nsdl.co.in/web/StaticReports/"
        "Fortnightly_Sector_wise_FII_Investment_Data/FIIInvestSector_Nov302026.html"
    )
    assert links[date(2020, 5, 15)].url.endswith("FIIInvestSectorMay152020.html")


def test_fetch_writes_raw_bytes_sha256_and_meta_sidecar(tmp_path: Path) -> None:
    now = [datetime(2026, 12, 1, 4, 15, tzinfo=UTC)]

    def handler(request: httpx.Request) -> httpx.Response:
        if "FPI_Fortnightly_Selection" in str(request.url):
            return httpx.Response(200, text=SELECTION_HTML)
        return httpx.Response(
            200,
            content=REPORT_BYTES,
            headers={
                "Content-Type": "text/html; charset=utf-8",
                "ETag": '"abc123"',
                "Last-Modified": "Mon, 30 Nov 2026 12:00:00 GMT",
            },
        )

    adapter = _adapter(_client(httpx.MockTransport(handler)), now=now)
    artifact = adapter.fetch(
        FetchPeriod(start=PERIOD_END, end=PERIOD_END, cadence=Cadence.FORTNIGHTLY),
        tmp_path,
    )

    assert artifact.path.name == "FIIInvestSector_Nov302026.html"
    assert artifact.path.read_bytes() == REPORT_BYTES
    assert artifact.sha256 == hashlib.sha256(REPORT_BYTES).hexdigest()
    assert artifact.source_url.endswith("FIIInvestSector_Nov302026.html")
    assert artifact.upstream_updated_date == date(2026, 11, 30)
    assert artifact.retrieved_at_utc == now[0]

    meta_path = artifact.path.with_name(artifact.path.name + ".meta.json")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["raw_payload_sha256"] == artifact.sha256
    assert meta["etag"] == '"abc123"'
    assert meta["license_spdx_or_id"] == "Upstream-Attributed-NonCommercial-Research"
    assert meta["period_end"] == PERIOD_END.isoformat()
    assert meta["parser_version"] == "0.1.0"
    assert meta["size_bytes"] == len(REPORT_BYTES)
    assert meta["source_url"] == artifact.source_url


def test_conditional_fetch_reuses_body_on_304(tmp_path: Path) -> None:
    now = [datetime(2026, 12, 1, 4, 15, tzinfo=UTC)]
    report_headers: list[httpx.Headers] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "FPI_Fortnightly_Selection" in str(request.url):
            return httpx.Response(200, text=SELECTION_HTML)
        report_headers.append(request.headers)
        if request.headers.get("If-None-Match") == '"abc123"':
            return httpx.Response(304)
        return httpx.Response(
            200,
            content=REPORT_BYTES,
            headers={
                "ETag": '"abc123"',
                "Content-Type": "text/html",
                "Last-Modified": "Mon, 30 Nov 2026 12:00:00 GMT",
            },
        )

    adapter = _adapter(_client(httpx.MockTransport(handler)), now=now)
    period = FetchPeriod(start=PERIOD_END, end=PERIOD_END, cadence=Cadence.FORTNIGHTLY)
    first = adapter.fetch(period, tmp_path)

    now[0] = now[0] + timedelta(hours=1)
    second = adapter.fetch(period, tmp_path)

    assert second.sha256 == first.sha256
    assert second.path.read_bytes() == REPORT_BYTES
    assert second.retrieved_at_utc == first.retrieved_at_utc
    assert report_headers[1]["If-None-Match"] == '"abc123"'
    assert report_headers[1]["If-Modified-Since"] == "Mon, 30 Nov 2026 12:00:00 GMT"
    meta = json.loads(
        second.path.with_name(second.path.name + ".meta.json").read_text(encoding="utf-8")
    )
    assert meta["last_checked_at_utc"] == now[0].isoformat()


def test_transient_failures_retry_at_most_twice(tmp_path: Path) -> None:
    attempts = [0]
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "FPI_Fortnightly_Selection" in str(request.url):
            return httpx.Response(200, text=SELECTION_HTML)
        attempts[0] += 1
        if attempts[0] < 3:
            return httpx.Response(503)
        return httpx.Response(200, content=REPORT_BYTES)

    adapter = _adapter(_client(httpx.MockTransport(handler)), sleeps=sleeps, max_retries=2)
    artifact = adapter.fetch(
        FetchPeriod(start=PERIOD_END, end=PERIOD_END, cadence=Cadence.FORTNIGHTLY),
        tmp_path,
    )

    assert artifact.path.read_bytes() == REPORT_BYTES
    assert attempts[0] == 3
    assert sleeps == [1.0, 2.0]


def test_client_errors_are_not_retried(tmp_path: Path) -> None:
    attempts = [0]
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "FPI_Fortnightly_Selection" in str(request.url):
            return httpx.Response(200, text=SELECTION_HTML)
        attempts[0] += 1
        return httpx.Response(404)

    adapter = _adapter(_client(httpx.MockTransport(handler)), sleeps=sleeps)
    with pytest.raises(FetchError, match="HTTP 404"):
        adapter.fetch(
            FetchPeriod(start=PERIOD_END, end=PERIOD_END, cadence=Cadence.FORTNIGHTLY),
            tmp_path,
        )
    assert attempts[0] == 1
    assert sleeps == []


def test_rate_limiter_enforces_three_second_gap() -> None:
    clock = [0.0]
    sleeps: list[float] = []

    def sleeper(seconds: float) -> None:
        sleeps.append(seconds)
        clock[0] += seconds

    limiter = PoliteRateLimiter(3.0, clock=lambda: clock[0], sleep=sleeper)
    limiter.wait()
    clock[0] += 1.0
    limiter.wait()
    clock[0] += 3.0
    limiter.wait()

    assert sleeps == [2.0]
    assert limiter._interval == 3.0


def test_probe_reports_reachable_portal() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=SELECTION_HTML)

    result = probe(client=_client(httpx.MockTransport(handler)))

    assert result == {
        "reachable": True,
        "status_code": 200,
        "latest_period": "2026-11-30",
        "geo_blocked_suspected": False,
    }


def test_probe_flags_geo_block() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="Access denied in your region")

    result = probe(client=_client(httpx.MockTransport(handler)))

    assert result == {
        "reachable": False,
        "status_code": 403,
        "latest_period": None,
        "geo_blocked_suspected": True,
    }


def test_probe_flags_soft_geo_block() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>Not available in your country</html>")

    result = probe(client=_client(httpx.MockTransport(handler)))

    assert result["reachable"] is True
    assert result["status_code"] == 200
    assert result["latest_period"] is None
    assert result["geo_blocked_suspected"] is True


def test_probe_handles_transport_failure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    result = probe(client=_client(httpx.MockTransport(handler)))

    assert result == {
        "reachable": False,
        "status_code": None,
        "latest_period": None,
        "geo_blocked_suspected": False,
    }


def test_cli_probe_prints_json(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = {
        "reachable": True,
        "status_code": 200,
        "latest_period": "2026-11-30",
        "geo_blocked_suspected": False,
    }
    monkeypatch.setattr(fetch_module, "probe", lambda **_: payload)

    exit_code = fetch_module.main(["--probe"])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert json.loads(captured.out) == payload


def test_adapter_implements_protocol_and_parses_fixture() -> None:
    client = _client(httpx.MockTransport(lambda request: httpx.Response(200, text="ok")))
    adapter = _adapter(client)
    try:
        assert isinstance(adapter, AdapterProtocol)
        assert adapter.source_id == "nsdl_fpi_sectoral"
        assert adapter.cadence is Cadence.FORTNIGHTLY
        result = adapter.parse(STANDARD_FIXTURE, PROVENANCE_ID)
        assert len(result.rows) == 72
    finally:
        adapter.close()


def test_fetch_rejects_non_fortnightly_period() -> None:
    client = _client(httpx.MockTransport(lambda request: httpx.Response(200, text="ok")))
    adapter = _adapter(client)
    try:
        with pytest.raises(ValueError, match="fortnightly"):
            adapter.fetch(
                FetchPeriod(start=PERIOD_END, end=PERIOD_END, cadence=Cadence.MONTHLY),
                Path("unused"),
            )
    finally:
        adapter.close()


def test_output_is_not_written_outside_requested_directory(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "FPI_Fortnightly_Selection" in str(request.url):
            return httpx.Response(200, text=SELECTION_HTML)
        return httpx.Response(200, content=REPORT_BYTES)

    out_dir = tmp_path / "raw"
    adapter = _adapter(_client(httpx.MockTransport(handler)))
    artifact = adapter.fetch(
        FetchPeriod(start=PERIOD_END, end=PERIOD_END, cadence=Cadence.FORTNIGHTLY),
        out_dir,
    )

    assert artifact.path.parent == out_dir
    assert set(os.listdir(out_dir)) == {
        artifact.path.name,
        artifact.path.name + ".meta.json",
    }


def test_fetch_range_downloads_every_report_in_the_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(httpx.MockTransport(lambda request: httpx.Response(200, text="ok")))
    adapter = _adapter(client)
    links = parse_selection_page(SELECTION_HTML)
    monkeypatch.setattr(adapter, "discover", lambda: links)
    downloaded: list[date] = []

    def fake_download(link: ReportLink, out_dir: Path) -> SimpleNamespace:
        downloaded.append(link.period_end)
        return SimpleNamespace(path=Path(out_dir) / f"{link.period_end}.html", sha256="0" * 64)

    monkeypatch.setattr(adapter, "download", fake_download)
    try:
        results = adapter.fetch_range(date(2025, 1, 1), date(2026, 12, 31), tmp_path)
    finally:
        adapter.close()

    assert downloaded == [date(2025, 7, 31), date(2026, 11, 15), date(2026, 11, 30)]
    assert [link.period_end for link, _ in results] == downloaded


def test_cli_range_prints_every_artifact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    links = parse_selection_page(SELECTION_HTML)

    class FakeAdapter:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def __enter__(self) -> FakeAdapter:
            return self

        def __exit__(self, *_exc: object) -> bool:
            return False

        def fetch_range(
            self, start: date, end: date, out_dir: Path
        ) -> tuple[tuple[ReportLink, SimpleNamespace], ...]:
            assert (start, end) == (date(2025, 1, 1), date(2026, 12, 31))
            link = links[date(2026, 11, 30)]
            return (
                (
                    link,
                    SimpleNamespace(
                        path=Path(out_dir) / "report.html",
                        sha256="a" * 64,
                        size_bytes=1,
                    ),
                ),
            )

    monkeypatch.setattr(fetch_module, "NsdlFpiAdapter", FakeAdapter)
    exit_code = fetch_module.main(
        [
            "--start",
            "2025-01-01",
            "--end",
            "2026-12-31",
            "--out-dir",
            str(tmp_path),
        ]
    )

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["count"] == 1
    assert payload["artifacts"][0]["period_end"] == "2026-11-30"


def test_cli_range_requires_both_bounds() -> None:
    with pytest.raises(SystemExit) as excinfo:
        fetch_module.main(["--start", "2025-01-01"])
    assert excinfo.value.code == 2
