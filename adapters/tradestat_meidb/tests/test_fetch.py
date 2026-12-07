"""Fetch, checkpoint, and probe tests using an in-memory portal."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest
from arthagraph_contracts.models import Cadence, FetchPeriod, FlowDirection

from adapters.tradestat_meidb.fetch import (
    EXPORT_ENDPOINT,
    FetchConfig,
    PortalAccessBlockedError,
    ReportKind,
    TradeStatFetchError,
    TradeStatMeidbAdapter,
    probe,
)
from adapters.tradestat_meidb.parse import parse_artifact

from .conftest import FakePortal, form_page, make_client, read_fixture

MARCH = FetchPeriod(start=date(2026, 3, 1), end=date(2026, 3, 31), cadence=Cadence.MONTHLY)
FIXED_NOW = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)


def fetch_config(**overrides: object) -> FetchConfig:
    values: dict[str, object] = {
        "flows": (FlowDirection.EXPORT,),
        "reports": (
            ReportKind.VALUE_USD_MN,
            ReportKind.VALUE_INR_CR,
            ReportKind.QUANTITY,
        ),
        "include_world_pages": True,
        "partner_hsn_codes": (),
        "polite_delay_seconds": 4.0,
        "jitter_seconds": 0.0,
    }
    values.update(overrides)
    return FetchConfig(**values)  # type: ignore[arg-type]


def test_fetch_writes_manifest_and_parse_roundtrip(
    tmp_path: Path, fake_portal: FakePortal, recording_sleep
) -> None:
    adapter = TradeStatMeidbAdapter(
        fetch_config(),
        client=make_client(fake_portal),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
    )
    artifact = adapter.fetch(MARCH, tmp_path)

    assert artifact.path.exists()
    assert len(artifact.sha256) == 64
    assert artifact.source_url.startswith("https://")
    assert artifact.upstream_updated_date == date(2026, 11, 18)
    manifest = json.loads(artifact.path.read_text(encoding="utf-8"))
    assert manifest["schema"] == "arthagraph.tradestat_meidb.manifest.v1"
    assert manifest["license_spdx_or_id"] == "GODL-India"
    assert len(manifest["files"]) == 3
    assert all(len(entry["sha256"]) == 64 for entry in manifest["files"])

    result = adapter.parse(artifact.path, "prov:tradestat-2026-03")
    assert {row.hsn_code for row in result.rows} == {"29339990", "29420090", "84713010"}
    assert result.published_grand_totals["export:all:value_usd_mn"] == 200.0


def test_fresh_csrf_token_for_every_post(
    tmp_path: Path, fake_portal: FakePortal, recording_sleep
) -> None:
    adapter = TradeStatMeidbAdapter(
        fetch_config(),
        client=make_client(fake_portal),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
    )
    adapter.fetch(MARCH, tmp_path)

    assert len(fake_portal.get_tokens) == 3
    assert len(fake_portal.post_tokens) == 3
    assert len(set(fake_portal.post_tokens)) == 3
    assert fake_portal.post_tokens == fake_portal.get_tokens


def test_polite_delay_and_jitter_are_enforced(
    tmp_path: Path, fake_portal: FakePortal, recording_sleep
) -> None:
    adapter = TradeStatMeidbAdapter(
        fetch_config(),
        client=make_client(fake_portal),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
    )
    adapter.fetch(MARCH, tmp_path)

    assert len(recording_sleep.calls) == 6  # three GETs and three POSTs
    assert all(delay >= 4.0 for delay in recording_sleep.calls)


def test_checkpoint_resume_makes_no_further_requests(
    tmp_path: Path, fake_portal: FakePortal, recording_sleep
) -> None:
    first = TradeStatMeidbAdapter(
        fetch_config(),
        client=make_client(fake_portal),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
    )
    first.fetch(MARCH, tmp_path)
    calls_before = len(fake_portal.calls)

    def fail(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"unexpected request during resume: {request.method} {request.url}")

    second = TradeStatMeidbAdapter(
        fetch_config(),
        client=make_client(fail),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
    )
    artifact = second.fetch(MARCH, tmp_path)

    assert len(fake_portal.calls) == calls_before
    assert artifact.path.exists()
    result = parse_artifact(artifact.path, "prov:tradestat-2026-03")
    assert len(result.rows) == 3


def test_resume_rejects_corrupted_cached_page(
    tmp_path: Path, fake_portal: FakePortal, recording_sleep
) -> None:
    first = TradeStatMeidbAdapter(
        fetch_config(),
        client=make_client(fake_portal),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
    )
    artifact = first.fetch(MARCH, tmp_path)
    manifest = json.loads(artifact.path.read_text(encoding="utf-8"))
    cached = tmp_path / manifest["files"][0]["path"]
    cached.write_text("corrupted", encoding="utf-8")
    calls_before = len(fake_portal.calls)

    second = TradeStatMeidbAdapter(
        fetch_config(),
        client=make_client(fake_portal),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
    )
    second.fetch(MARCH, tmp_path)

    assert len(fake_portal.calls) > calls_before


def test_fetch_rejects_multi_month_period() -> None:
    adapter = TradeStatMeidbAdapter(fetch_config())
    period = FetchPeriod(
        start=date(2026, 3, 1),
        end=date(2026, 4, 30),
        cadence=Cadence.MONTHLY,
    )
    with pytest.raises(ValueError, match="one calendar month"):
        adapter.fetch(period, Path("unused"))


def test_fetch_raises_on_access_block(tmp_path: Path, recording_sleep) -> None:
    def blocked(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="Access denied")

    adapter = TradeStatMeidbAdapter(
        fetch_config(polite_delay_seconds=0.0),
        client=make_client(blocked),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
    )
    with pytest.raises(PortalAccessBlockedError):
        adapter.fetch(MARCH, tmp_path)


def test_fetch_requires_a_configured_stream() -> None:
    adapter = TradeStatMeidbAdapter(fetch_config(include_world_pages=False))
    with pytest.raises(ValueError, match="nothing to fetch"):
        adapter.fetch(MARCH, Path("unused"))


def test_fetch_rejects_period_outside_portal_availability(tmp_path: Path, recording_sleep) -> None:
    stale_stamp = (
        "<p>Data available:Jan 2018 to Mar 2026 "
        "((R) Revised Final upto Mar 2026, (F) Final upto Mar 2026)</p>"
    )

    def stale(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(
                200,
                text=form_page("token"),
                headers={"content-type": "text/html; charset=utf-8"},
            )
        return httpx.Response(
            200,
            text=stale_stamp,
            headers={"content-type": "text/html; charset=utf-8"},
        )

    adapter = TradeStatMeidbAdapter(
        fetch_config(
            polite_delay_seconds=0.0,
            reports=(ReportKind.VALUE_USD_MN,),
        ),
        client=make_client(stale),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
    )
    april = FetchPeriod(
        start=date(2026, 4, 1),
        end=date(2026, 4, 30),
        cadence=Cadence.MONTHLY,
    )
    with pytest.raises(TradeStatFetchError, match="only publishes through"):
        adapter.fetch(april, tmp_path)


# ---------------------------------------------------------------------------
# Probe
# ---------------------------------------------------------------------------


def test_probe_reports_reachable_portal() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == EXPORT_ENDPOINT
        return httpx.Response(
            200,
            text=read_fixture("meidb_export_2026-03-01_value_usd_mn_world.html"),
            headers={"content-type": "text/html; charset=utf-8"},
        )

    result = probe(make_client(handler))
    assert result == {
        "reachable": True,
        "status_code": 200,
        "last_updated": "2026-11-18",
        "geo_blocked_suspected": False,
    }


def test_probe_flags_geo_block() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="Access denied outside India")

    result = probe(make_client(handler))
    assert result["reachable"] is True
    assert result["status_code"] == 403
    assert result["geo_blocked_suspected"] is True
    assert result["last_updated"] is None


def test_probe_flags_body_level_geo_message() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>Access denied outside India</html>")

    result = probe(make_client(handler))
    assert result["geo_blocked_suspected"] is True


def test_probe_handles_transport_failure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("portal down", request=request)

    result = probe(make_client(handler))
    assert result == {
        "reachable": False,
        "status_code": None,
        "last_updated": None,
        "geo_blocked_suspected": False,
    }
