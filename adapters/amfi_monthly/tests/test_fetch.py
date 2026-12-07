"""Discovery, polite-download, probe, and CLI tests for the AMFI monthly adapter."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from arthagraph_contracts import Cadence, FetchPeriod

from adapters.amfi_monthly import fetch
from adapters.amfi_monthly.adapter import AmfiMonthlyAdapter
from adapters.amfi_monthly.fetch import (
    AMFI_INDEX_URL,
    AmfiFetchError,
    WorkbookLink,
    discover_workbooks,
    download_month_range,
    download_workbook,
    main,
    select_workbook,
)
from adapters.amfi_monthly.tests.conftest import SAMPLE_INDEX_HTML, STANDARD_FIXTURE


def _client(handler: httpx.MockTransport) -> httpx.Client:
    return httpx.Client(transport=handler, follow_redirects=True)


def test_discover_workbooks_sorts_deduplicates_and_resolves_relative() -> None:
    links = discover_workbooks(SAMPLE_INDEX_HTML)
    assert [link.month.isoformat() for link in links] == [
        "2021-12-01",
        "2025-04-01",
        "2025-07-01",
        "2025-09-01",
    ]
    assert links[0].is_revised is True
    assert links[2].url == "https://portal.amfiindia.com/spages/amjul2025repo.xlsx"
    assert len({link.url for link in links}) == len(links)


def test_discover_workbooks_rejects_page_without_links() -> None:
    with pytest.raises(AmfiFetchError):
        discover_workbooks("<html><body>No files here</body></html>")


def test_select_workbook_prefers_latest_month_and_revision() -> None:
    original = WorkbookLink(
        month=date(2025, 4, 1), url="https://portal.amfiindia.com/spages/amapr2025repo.xls"
    )
    revised = WorkbookLink(
        month=date(2025, 4, 1),
        url="https://portal.amfiindia.com/spages/amapr2025reporevised.xls",
    )
    later = WorkbookLink(
        month=date(2025, 6, 1), url="https://portal.amfiindia.com/spages/amjun2025repo.xls"
    )
    period = FetchPeriod(start=date(2025, 1, 1), end=date(2025, 12, 31), cadence=Cadence.MONTHLY)
    assert select_workbook([original, revised, later], period) is later

    april_period = FetchPeriod(
        start=date(2025, 4, 1),
        end=date(2025, 4, 30),
        cadence=Cadence.MONTHLY,
    )
    assert select_workbook([original, revised], april_period) is revised

    mid_month_period = FetchPeriod(
        start=date(2025, 4, 15),
        end=date(2025, 4, 20),
        cadence=Cadence.MONTHLY,
    )
    assert select_workbook([original, revised], mid_month_period) is revised


def test_select_workbook_rejects_non_monthly_cadence() -> None:
    period = FetchPeriod(start=date(2025, 1, 1), end=date(2025, 12, 31), cadence=Cadence.DAILY)
    with pytest.raises(AmfiFetchError):
        select_workbook([], period)


def test_download_workbook_writes_bytes_and_metadata(tmp_path: Path) -> None:
    payload = b"synthetic workbook bytes"
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            content=payload,
            headers={
                "content-type": "application/vnd.ms-excel",
                "last-modified": "Wed, 01 May 2025 10:00:00 GMT",
            },
        )

    link = WorkbookLink(
        month=date(2025, 4, 1),
        url="https://portal.amfiindia.com/spages/amapr2025repo.xls",
    )
    with _client(httpx.MockTransport(handler)) as client:
        artifact = download_workbook(link, tmp_path, client=client)

    assert artifact.path == tmp_path / "amfi_monthly_2025-04.xls"
    assert artifact.path.read_bytes() == payload
    assert artifact.sha256 == hashlib.sha256(payload).hexdigest()
    assert artifact.size_bytes == len(payload)
    assert artifact.content_type == "application/vnd.ms-excel"
    assert artifact.upstream_updated_date == date(2025, 5, 1)
    assert artifact.source_url == link.url
    assert requests[0].headers["user-agent"].startswith("ArthaGraphResearch/")

    sidecar = json.loads(Path(f"{artifact.path}.meta.json").read_text(encoding="utf-8"))
    assert sidecar["sha256"] == artifact.sha256
    assert sidecar["period_month"] == "2025-04-01"
    assert sidecar["is_revised"] is False
    assert sidecar["license_spdx_or_id"] == "Upstream-Attributed-NonCommercial-Research"
    assert sidecar["source_url"] == link.url


def test_download_revised_workbook_keeps_revision_in_filename(tmp_path: Path) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"revised workbook")

    link = WorkbookLink(
        month=date(2025, 4, 1),
        url="https://portal.amfiindia.com/spages/amapr2025reporevised.xls",
    )
    with _client(httpx.MockTransport(handler)) as client:
        artifact = download_workbook(link, tmp_path, client=client)

    assert artifact.path.name == "amfi_monthly_2025-04-revised.xls"


def test_probe_returns_reachability_metadata() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=SAMPLE_INDEX_HTML, headers={"content-type": "text/html"})

    with _client(httpx.MockTransport(handler)) as client:
        metadata = fetch.probe(client=client)

    assert metadata["reachable"] is True
    assert metadata["status_code"] == 200
    assert metadata["workbook_link_count"] == 4
    assert metadata["latest_month"] == "2025-09-01"
    assert metadata["source_id"] == "amfi_monthly"
    assert metadata["license_spdx_or_id"] == "Upstream-Attributed-NonCommercial-Research"


def test_probe_returns_json_on_failure() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("simulated outage")

    with _client(httpx.MockTransport(handler)) as client:
        metadata = fetch.probe(client=client)

    assert metadata["reachable"] is False
    assert metadata["status_code"] is None
    assert metadata["workbook_link_count"] == 0
    assert "simulated outage" in metadata["error"]


def test_probe_reports_discovery_error_on_page_without_links() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html><body>No workbooks</body></html>")

    with _client(httpx.MockTransport(handler)) as client:
        metadata = fetch.probe(client=client)

    assert metadata["reachable"] is True
    assert metadata["workbook_link_count"] == 0
    assert metadata["latest_month"] is None
    assert "no monthly workbook links" in metadata["discovery_error"]


def test_probe_makes_a_single_request() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(503, text="temporarily unavailable")

    with _client(httpx.MockTransport(handler)) as client:
        metadata = fetch.probe(client=client)

    assert metadata["reachable"] is False
    assert calls == [AMFI_INDEX_URL]


def test_probe_cli_prints_json(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        fetch,
        "probe",
        lambda **_kwargs: {"reachable": True, "source_id": "amfi_monthly"},
    )
    exit_code = main(["--probe"])
    captured = capsys.readouterr().out
    assert exit_code == 0
    assert json.loads(captured)["reachable"] is True


def test_probe_cli_returns_non_zero_when_unreachable(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        fetch,
        "probe",
        lambda **_kwargs: {"reachable": False, "source_id": "amfi_monthly"},
    )
    exit_code = main(["--probe"])
    assert exit_code == 1
    assert json.loads(capsys.readouterr().out)["reachable"] is False


def test_polite_delay_waits_three_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = iter([100.0, 100.0, 100.0, 103.0])
    sleeps: list[float] = []
    monkeypatch.setattr(fetch, "_last_request_monotonic", None)
    monkeypatch.setattr(fetch.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(fetch.time, "sleep", lambda seconds: sleeps.append(seconds))

    fetch._polite_delay()
    fetch._polite_delay()

    assert sleeps == [3.0]


def test_adapter_fetch_then_parse_round_trip(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    payload = STANDARD_FIXTURE.read_bytes()

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == AMFI_INDEX_URL:
            return httpx.Response(200, text=SAMPLE_INDEX_HTML)
        if str(request.url).endswith("amapr2025repo.xls"):
            return httpx.Response(200, content=payload)
        return httpx.Response(404)

    client = _client(httpx.MockTransport(handler))
    monkeypatch.setattr("adapters.amfi_monthly.adapter.new_http_client", lambda: client)
    adapter = AmfiMonthlyAdapter()
    period = FetchPeriod(start=date(2025, 4, 1), end=date(2025, 4, 30), cadence=Cadence.MONTHLY)

    artifact = adapter.fetch(period, tmp_path)
    result = adapter.parse(artifact.path, "prov:amfi_monthly:2025-04-30")

    assert artifact.path.name == "amfi_monthly_2025-04.xls"
    assert result.rows
    assert (
        result.published_grand_totals["export:amfi_grand_total_net_inflow:value_inr_cr"] == 2165.0
    )


def test_adapter_fetch_selects_latest_workbook(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    requested_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_urls.append(str(request.url))
        if str(request.url) == AMFI_INDEX_URL:
            return httpx.Response(200, text=SAMPLE_INDEX_HTML)
        if str(request.url).endswith("amsep2025repo.xls"):
            return httpx.Response(200, content=b"september workbook")
        return httpx.Response(404)

    client = _client(httpx.MockTransport(handler))
    monkeypatch.setattr("adapters.amfi_monthly.adapter.new_http_client", lambda: client)
    adapter = AmfiMonthlyAdapter()
    period = FetchPeriod(start=date(2025, 1, 1), end=date(2025, 12, 31), cadence=Cadence.MONTHLY)

    artifact = adapter.fetch(period, tmp_path)

    assert artifact.source_url.endswith("amsep2025repo.xls")
    assert artifact.path.read_bytes() == b"september workbook"
    assert requested_urls[0] == AMFI_INDEX_URL
    assert requested_urls[-1].endswith("amsep2025repo.xls")


def test_download_month_range_prefers_revised_and_resumes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    links = [
        WorkbookLink(
            month=date(2026, 8, 1),
            url="https://portal.amfiindia.com/spages/amaug2026repo.xls",
        ),
        WorkbookLink(
            month=date(2026, 8, 1),
            url="https://portal.amfiindia.com/spages/amaug2026reporevised.xls",
        ),
        WorkbookLink(
            month=date(2026, 9, 1),
            url="https://portal.amfiindia.com/spages/amsep2026repo.xls",
        ),
    ]
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(
            200,
            content=b"workbook",
            headers={"content-type": "application/vnd.ms-excel"},
        )

    monkeypatch.setattr(fetch, "_polite_delay", lambda: None)
    client = _client(httpx.MockTransport(handler))
    try:
        results = download_month_range(
            links, date(2026, 8, 1), date(2026, 9, 30), tmp_path, client=client
        )
        assert [link.month.isoformat() for link, _ in results] == [
            "2026-08-01",
            "2026-09-01",
        ]
        assert results[0][0].is_revised is True
        assert results[0][1].path.name == "amfi_monthly_2026-08-revised.xls"
        assert len(requested) == 2

        requested.clear()
        again = download_month_range(
            links, date(2026, 8, 1), date(2026, 9, 30), tmp_path, client=client
        )
        assert requested == []
        assert [artifact.sha256 for _, artifact in again] == [
            artifact.sha256 for _, artifact in results
        ]
    finally:
        client.close()


def test_cli_downloads_a_month_range(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == AMFI_INDEX_URL:
            return httpx.Response(200, text=SAMPLE_INDEX_HTML)
        return httpx.Response(200, content=b"workbook")

    client = _client(httpx.MockTransport(handler))
    monkeypatch.setattr(fetch, "new_http_client", lambda: client)
    monkeypatch.setattr(fetch, "_polite_delay", lambda: None)

    exit_code = main(
        [
            "--start",
            "2025-04-01",
            "--end",
            "2025-07-31",
            "--out-dir",
            str(tmp_path),
        ]
    )

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 2
    assert {artifact["period_month"] for artifact in payload["artifacts"]} == {
        "2025-04-01",
        "2025-07-01",
    }
