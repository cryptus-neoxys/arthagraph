"""Fetch, checkpoint, and probe tests using an in-memory portal."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest
import yaml
from arthagraph_contracts.models import Cadence, FetchPeriod, FlowDirection, RawArtifact

import adapters.tradestat_meidb.fetch as fetch_module
from adapters.tradestat_meidb.fetch import (
    DEFAULT_REGISTRY_DIR,
    EXPORT_ENDPOINT,
    FetchConfig,
    PortalAccessBlockedError,
    ReportKind,
    TradeStatFetchError,
    TradeStatMeidbAdapter,
    load_registry_hsn_codes,
    probe,
)
from adapters.tradestat_meidb.parse import parse_artifact

from .conftest import FakePortal, form_page, make_client, page_with_token, read_fixture

MARCH = FetchPeriod(start=date(2026, 3, 1), end=date(2026, 3, 31), cadence=Cadence.MONTHLY)
FIXED_NOW = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)


def ignore_progress(line: str) -> None:
    """Keep fetch progress out of pytest's captured stderr."""

    del line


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


def write_registry(root: Path, files: dict[str, list[dict[str, str]]]) -> Path:
    mappings_dir = root / "hsn_to_entity"
    mappings_dir.mkdir(parents=True, exist_ok=True)
    for name, mappings in files.items():
        (mappings_dir / name).write_text(
            yaml.safe_dump({"mappings": mappings}, sort_keys=False),
            encoding="utf-8",
        )
    return root


def capture_fetch(monkeypatch: pytest.MonkeyPatch, captured: dict[str, FetchConfig]) -> None:
    def fake_fetch_many(
        self: TradeStatMeidbAdapter, period: FetchPeriod, out_dir: Path
    ) -> tuple[RawArtifact, ...]:
        captured["config"] = self.config
        path = Path(out_dir) / "manifest.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}\n", encoding="utf-8")
        return (
            RawArtifact(
                path=path,
                sha256="0" * 64,
                source_url="https://tradestat.commerce.gov.in/meidb/",
                retrieved_at_utc=FIXED_NOW,
                content_type="application/json",
                size_bytes=3,
            ),
        )

    monkeypatch.setattr(TradeStatMeidbAdapter, "fetch_many", fake_fetch_many)


# ---------------------------------------------------------------------------
# Registry HSN codes
# ---------------------------------------------------------------------------


def test_registry_hsn_codes_are_normalised_deduped_and_sorted(tmp_path: Path) -> None:
    registry = write_registry(
        tmp_path / "registry",
        {
            "chemicals.yaml": [
                {"hsn_code": "30049099"},
                {"hsn_code": "5411"},
                {"hsn_code": "30049099"},
                {"hsn_code": "29024300"},
            ],
            "pharma.yaml": [{"hsn_code": "00005411"}],
        },
    )
    drafts = registry / "hsn_to_entity" / "drafts"
    drafts.mkdir()
    (drafts / "candidate.yaml").write_text(
        yaml.safe_dump({"mappings": [{"hsn_code": "39046100"}]}),
        encoding="utf-8",
    )

    assert load_registry_hsn_codes(registry) == ("00005411", "29024300", "30049099")


@pytest.mark.parametrize("bad_code", ["123456789", "12AB5678", ""])
def test_registry_rejects_invalid_hsn_codes(tmp_path: Path, bad_code: str) -> None:
    registry = write_registry(
        tmp_path / "registry",
        {"broken.yaml": [{"hsn_code": bad_code}]},
    )

    with pytest.raises(ValueError) as excinfo:
        load_registry_hsn_codes(registry)
    message = str(excinfo.value)
    assert "broken.yaml" in message
    assert repr(bad_code) in message


def test_registry_loader_rejects_missing_directory(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="not found"):
        load_registry_hsn_codes(tmp_path / "missing")


def test_registry_loader_defaults_to_repository_registry() -> None:
    assert Path(__file__).resolve().parents[3] / "registry" == DEFAULT_REGISTRY_DIR
    codes = load_registry_hsn_codes()
    assert len(codes) == 20
    assert len(set(codes)) == 20
    assert codes == tuple(sorted(codes))
    assert all(len(code) == 8 and code.isdigit() for code in codes)
    assert {"29024300", "29420090", "30049099"} <= set(codes)


def test_fetch_writes_manifest_and_parse_roundtrip(
    tmp_path: Path, fake_portal: FakePortal, recording_sleep
) -> None:
    adapter = TradeStatMeidbAdapter(
        fetch_config(),
        client=make_client(fake_portal),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
        progress=ignore_progress,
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


def test_csrf_token_is_adopted_from_each_post_response(
    tmp_path: Path, fake_portal: FakePortal, recording_sleep
) -> None:
    adapter = TradeStatMeidbAdapter(
        fetch_config(),
        client=make_client(fake_portal),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
        progress=ignore_progress,
    )
    adapter.fetch(MARCH, tmp_path)

    assert len(fake_portal.get_tokens) == 1
    assert fake_portal.post_tokens == fake_portal.issued_tokens[:3]
    assert len(fake_portal.post_tokens) == 3
    assert len(recording_sleep.calls) == 4  # one token GET and three first-try POSTs


def test_next_post_uses_the_fresh_token_from_the_previous_response(
    tmp_path: Path, fake_portal: FakePortal, recording_sleep
) -> None:
    expected: dict[str, str | None] = {"token": None}
    rejected: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            response = fake_portal(request)
            expected["token"] = fake_portal.get_tokens[-1]
            return response
        form = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        if form["_token"] != expected["token"]:
            rejected.append(form["_token"])
            return httpx.Response(
                419,
                text="CSRF token mismatch",
                headers={"content-type": "text/html; charset=utf-8"},
            )
        response = fake_portal(request)
        expected["token"] = fake_portal.issued_tokens[-1]
        return response

    adapter = TradeStatMeidbAdapter(
        fetch_config(),
        client=make_client(handler),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
        progress=ignore_progress,
    )

    artifact = adapter.fetch(MARCH, tmp_path)

    assert rejected == []
    assert len(fake_portal.get_tokens) == 1
    assert len(fake_portal.post_tokens) == 3
    assert len(recording_sleep.calls) == 4  # no rejected-POST backoff sleeps
    assert parse_artifact(artifact.path, "prov:tradestat_live:2026-03").rows


def test_post_response_without_token_refreshes_before_the_next_post(
    tmp_path: Path, recording_sleep
) -> None:
    get_tokens: list[str] = []
    rejected: list[str] = []
    requests: list[tuple[str, str | None]] = []
    active: dict[str, str | None] = {"token": None}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            token = f"csrf-token-{len(get_tokens) + 1}"
            get_tokens.append(token)
            active["token"] = token
            requests.append(("GET", token))
            return httpx.Response(
                200,
                text=form_page(token),
                headers={"content-type": "text/html; charset=utf-8"},
            )
        form = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        requests.append(("POST", form["_token"]))
        if form["_token"] != active["token"]:
            rejected.append(form["_token"])
            return httpx.Response(
                419,
                text="CSRF token mismatch",
                headers={"content-type": "text/html; charset=utf-8"},
            )
        # The token is single-use and the report page carries no replacement.
        active["token"] = None
        return httpx.Response(
            200,
            text=read_fixture("meidb_export_2026-03-01_value_usd_mn_world.html"),
            headers={"content-type": "text/html; charset=utf-8"},
        )

    adapter = TradeStatMeidbAdapter(
        fetch_config(polite_delay_seconds=0.0),
        client=make_client(handler),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
        progress=ignore_progress,
    )

    adapter.fetch(MARCH, tmp_path)

    assert rejected == []
    assert requests == [
        ("GET", get_tokens[0]),
        ("POST", get_tokens[0]),
        ("GET", get_tokens[1]),
        ("POST", get_tokens[1]),
        ("GET", get_tokens[2]),
        ("POST", get_tokens[2]),
    ]


def test_stale_response_token_falls_back_to_get_before_following_posts(
    tmp_path: Path, recording_sleep
) -> None:
    get_tokens: list[str] = []
    rejected: list[str] = []
    requests: list[str] = []
    active: dict[str, str | None] = {"token": None}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            token = f"csrf-token-{len(get_tokens) + 1}"
            get_tokens.append(token)
            active["token"] = token
            requests.append("GET")
            return httpx.Response(
                200,
                text=form_page(token),
                headers={"content-type": "text/html; charset=utf-8"},
            )
        form = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        requests.append("POST")
        if form["_token"] != active["token"]:
            rejected.append(form["_token"])
            return httpx.Response(
                419,
                text="CSRF token mismatch",
                headers={"content-type": "text/html; charset=utf-8"},
            )
        # The rendered response token was minted before the session rotated, so
        # only a fresh GET token will work for the next POST.
        active["token"] = None
        return httpx.Response(
            200,
            text=page_with_token(
                read_fixture("meidb_export_2026-03-01_value_usd_mn_world.html"),
                f"stale-token-{len(rejected) + 1}",
            ),
            headers={"content-type": "text/html; charset=utf-8"},
        )

    adapter = TradeStatMeidbAdapter(
        fetch_config(),
        client=make_client(handler),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
        progress=ignore_progress,
    )

    adapter.fetch(MARCH, tmp_path)

    # One rejected POST teaches the adapter; the remaining pages GET first.
    assert requests == ["GET", "POST", "POST", "GET", "POST", "GET", "POST"]
    assert rejected == ["stale-token-1"]
    assert len(recording_sleep.calls) == 8


def test_polite_delay_and_jitter_are_enforced(
    tmp_path: Path, fake_portal: FakePortal, recording_sleep
) -> None:
    adapter = TradeStatMeidbAdapter(
        fetch_config(),
        client=make_client(fake_portal),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
        progress=ignore_progress,
    )
    adapter.fetch(MARCH, tmp_path)

    assert len(recording_sleep.calls) == 4  # one token GET and three POSTs
    assert all(delay >= 4.0 for delay in recording_sleep.calls)


def test_checkpoint_resume_makes_no_further_requests(
    tmp_path: Path, fake_portal: FakePortal, recording_sleep
) -> None:
    first = TradeStatMeidbAdapter(
        fetch_config(),
        client=make_client(fake_portal),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
        progress=ignore_progress,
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
        progress=ignore_progress,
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
        progress=ignore_progress,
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
        progress=ignore_progress,
    )
    second.fetch(MARCH, tmp_path)

    assert len(fake_portal.calls) > calls_before


def test_fetch_multi_month_writes_one_manifest_per_month(
    tmp_path: Path, fake_portal: FakePortal, recording_sleep
) -> None:
    adapter = TradeStatMeidbAdapter(
        fetch_config(polite_delay_seconds=0.0),
        client=make_client(fake_portal),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
        progress=ignore_progress,
    )
    period = FetchPeriod(
        start=date(2026, 3, 1),
        end=date(2026, 4, 30),
        cadence=Cadence.MONTHLY,
    )

    artifacts = adapter.fetch_many(period, tmp_path)

    assert [artifact.path.name for artifact in artifacts] == [
        "meidb_2026-03-01_2026-03-31.json",
        "meidb_2026-04-01_2026-04-30.json",
    ]
    for artifact, month in zip(artifacts, ("2026-03-01", "2026-04-01"), strict=True):
        manifest = json.loads(artifact.path.read_text(encoding="utf-8"))
        assert manifest["files"]
        assert {entry["period_month"] for entry in manifest["files"]} == {month}
        parse_artifact(artifact.path, f"prov:tradestat_live:{month[:7]}")
    assert adapter.fetch(period, tmp_path).path == artifacts[-1].path


def test_csrf_expiry_refetches_the_token_and_resumes(
    tmp_path: Path, fake_portal: FakePortal, recording_sleep
) -> None:
    posts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            posts["count"] += 1
            if posts["count"] == 1:
                return httpx.Response(
                    419,
                    text="CSRF token mismatch",
                    headers={"content-type": "text/html; charset=utf-8"},
                )
        return fake_portal(request)

    adapter = TradeStatMeidbAdapter(
        fetch_config(polite_delay_seconds=0.0),
        client=make_client(handler),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
        progress=ignore_progress,
    )

    artifact = adapter.fetch(MARCH, tmp_path)

    assert posts["count"] == 4  # one expired POST plus the three report pages
    assert len(fake_portal.get_tokens) == 2  # the retry mints a fresh token
    result = parse_artifact(artifact.path, "prov:tradestat_live:2026-03")
    assert len(result.rows) == 3


def test_post_403_csrf_rejection_refreshes_token_and_resumes(
    tmp_path: Path, fake_portal: FakePortal, recording_sleep
) -> None:
    posts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            posts["count"] += 1
            if posts["count"] == 1:
                return httpx.Response(
                    403,
                    text="CSRF token mismatch",
                    headers={"content-type": "text/html; charset=utf-8"},
                )
        return fake_portal(request)

    adapter = TradeStatMeidbAdapter(
        fetch_config(polite_delay_seconds=0.0),
        client=make_client(handler),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
        progress=ignore_progress,
    )

    artifact = adapter.fetch(MARCH, tmp_path)

    assert posts["count"] == 4
    assert len(fake_portal.get_tokens) == 2
    result = parse_artifact(artifact.path, "prov:tradestat_live:2026-03")
    assert len(result.rows) == 3


def test_post_403_geo_block_raises_without_retrying(tmp_path: Path, recording_sleep) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        if request.method == "GET":
            return httpx.Response(
                200,
                text=form_page("csrf-token"),
                headers={"content-type": "text/html; charset=utf-8"},
            )
        return httpx.Response(
            403,
            text="Access denied outside India",
            headers={"content-type": "text/html; charset=utf-8"},
        )

    adapter = TradeStatMeidbAdapter(
        fetch_config(polite_delay_seconds=0.0),
        client=make_client(handler),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
        progress=ignore_progress,
    )

    with pytest.raises(PortalAccessBlockedError):
        adapter.fetch(MARCH, tmp_path)

    assert calls == ["GET", "POST"]


def test_200_csrf_marker_refreshes_token_and_resumes(
    tmp_path: Path, fake_portal: FakePortal, recording_sleep
) -> None:
    posts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            posts["count"] += 1
            if posts["count"] == 1:
                return httpx.Response(
                    200,
                    text="<html><body>CSRF token mismatch</body></html>",
                    headers={"content-type": "text/html; charset=utf-8"},
                )
        return fake_portal(request)

    adapter = TradeStatMeidbAdapter(
        fetch_config(polite_delay_seconds=0.0),
        client=make_client(handler),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
        progress=ignore_progress,
    )

    artifact = adapter.fetch(MARCH, tmp_path)

    assert posts["count"] == 4
    assert len(fake_portal.get_tokens) == 2
    assert parse_artifact(artifact.path, "prov:tradestat_live:2026-03").rows


def test_body_level_geo_block_is_not_cached(tmp_path: Path, recording_sleep) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(
                200,
                text=form_page("csrf-token"),
                headers={"content-type": "text/html; charset=utf-8"},
            )
        return httpx.Response(
            200,
            text="<html><body>Access denied outside India</body></html>",
            headers={"content-type": "text/html; charset=utf-8"},
        )

    adapter = TradeStatMeidbAdapter(
        fetch_config(polite_delay_seconds=0.0),
        client=make_client(handler),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
        progress=ignore_progress,
    )

    with pytest.raises(PortalAccessBlockedError):
        adapter.fetch(MARCH, tmp_path)

    assert not list(tmp_path.glob("meidb_*.html"))
    assert not (tmp_path / "fetch_checkpoint.json").exists()


def test_session_cookie_is_sent_on_post(
    tmp_path: Path, fake_portal: FakePortal, recording_sleep
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(
                200,
                text=form_page("csrf-token"),
                headers={
                    "content-type": "text/html; charset=utf-8",
                    "set-cookie": "session=abc; Path=/",
                },
            )
        assert "session=abc" in request.headers.get("cookie", "")
        return fake_portal(request)

    adapter = TradeStatMeidbAdapter(
        fetch_config(polite_delay_seconds=0.0),
        client=make_client(handler),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
        progress=ignore_progress,
    )

    artifact = adapter.fetch(MARCH, tmp_path)

    assert artifact.path.exists()


def test_progress_reports_each_task_and_cached_resume(
    tmp_path: Path, fake_portal: FakePortal, recording_sleep
) -> None:
    lines: list[str] = []
    adapter = TradeStatMeidbAdapter(
        fetch_config(),
        client=make_client(fake_portal),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
        progress=lines.append,
    )
    adapter.fetch(MARCH, tmp_path)

    assert len(lines) == 3
    assert lines[0].startswith("[1/3] export world all quantity -> ok (")
    assert lines[0].endswith("s)")
    assert [line.split()[4] for line in lines] == [
        "quantity",
        "value_inr_cr",
        "value_usd_mn",
    ]
    assert all(line.split()[3] == "all" for line in lines)

    cached_lines: list[str] = []
    second = TradeStatMeidbAdapter(
        fetch_config(),
        client=make_client(fake_portal),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
        progress=cached_lines.append,
    )
    second.fetch(MARCH, tmp_path)

    assert len(cached_lines) == 3
    assert [line.split()[0] for line in cached_lines] == ["[1/3]", "[2/3]", "[3/3]"]
    assert all(" -> cached (" in line for line in cached_lines)


def test_progress_reports_failed_task_before_raising(tmp_path: Path, recording_sleep) -> None:
    def failing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="unavailable")

    lines: list[str] = []
    adapter = TradeStatMeidbAdapter(
        fetch_config(polite_delay_seconds=0.0, max_retries=0),
        client=make_client(failing),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
        progress=lines.append,
    )

    with pytest.raises(TradeStatFetchError):
        adapter.fetch(MARCH, tmp_path)

    assert len(lines) == 1
    assert lines[0].startswith("[1/3] export world all quantity -> failed: PortalEndpointError (")


def test_default_client_uses_fetch_timeout(
    tmp_path: Path,
    fake_portal: FakePortal,
    recording_sleep,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}
    real_client = httpx.Client

    def factory(**kwargs: object) -> httpx.Client:
        captured.update(kwargs)
        return real_client(transport=httpx.MockTransport(fake_portal), follow_redirects=True)

    monkeypatch.setattr(fetch_module.httpx, "Client", factory)
    adapter = TradeStatMeidbAdapter(
        fetch_config(polite_delay_seconds=0.0),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
        progress=ignore_progress,
    )
    adapter.fetch(MARCH, tmp_path)

    timeout = captured["timeout"]
    assert isinstance(timeout, httpx.Timeout)
    assert timeout.connect == 15.0
    assert timeout.read == 45.0
    assert timeout.write == 15.0
    assert timeout.pool == 15.0


def test_mid_run_5xx_resumes_without_refetching_completed_pages(
    tmp_path: Path, fake_portal: FakePortal, recording_sleep
) -> None:
    posts = {"count": 0}

    def failing(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            posts["count"] += 1
            if posts["count"] > 4:
                return httpx.Response(503, text="unavailable")
        return fake_portal(request)

    period = FetchPeriod(
        start=date(2026, 3, 1),
        end=date(2026, 4, 30),
        cadence=Cadence.MONTHLY,
    )
    first = TradeStatMeidbAdapter(
        fetch_config(polite_delay_seconds=0.0, max_retries=0),
        client=make_client(failing),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
        progress=ignore_progress,
    )
    with pytest.raises(TradeStatFetchError):
        first.fetch_many(period, tmp_path)

    checkpoint = json.loads((tmp_path / "fetch_checkpoint.json").read_text(encoding="utf-8"))
    completed = {key for key, entry in checkpoint["tasks"].items() if entry.get("sha256")}
    assert completed
    assert (tmp_path / "meidb_2026-03-01_2026-03-31.json").is_file()
    assert not (tmp_path / "meidb_2026-04-01_2026-04-30.json").exists()

    calls_before = len(fake_portal.calls)
    second = TradeStatMeidbAdapter(
        fetch_config(polite_delay_seconds=0.0),
        client=make_client(fake_portal),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
        progress=ignore_progress,
    )
    artifacts = second.fetch_many(period, tmp_path)

    assert len(artifacts) == 2
    # Only the two missing April pages are re-fetched (one token GET and two POSTs).
    assert len(fake_portal.calls) - calls_before == 3
    march_keys = {key for key in checkpoint["tasks"] if ":2026-03-01:" in key}
    assert march_keys <= completed


def test_fetch_raises_on_access_block(tmp_path: Path, recording_sleep) -> None:
    def blocked(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="Access denied")

    adapter = TradeStatMeidbAdapter(
        fetch_config(polite_delay_seconds=0.0),
        client=make_client(blocked),
        sleep=recording_sleep,
        now=lambda: FIXED_NOW,
        progress=ignore_progress,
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
        progress=ignore_progress,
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


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_uses_registry_hsn_codes_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = write_registry(
        tmp_path / "registry",
        {
            "chemicals.yaml": [{"hsn_code": "29024300"}, {"hsn_code": "5411"}],
            "pharma.yaml": [{"hsn_code": "30049099"}],
        },
    )
    captured: dict[str, FetchConfig] = {}
    capture_fetch(monkeypatch, captured)

    exit_code = fetch_module.main(
        [
            "--start",
            "2026-03-01",
            "--end",
            "2026-03-31",
            "--registry-dir",
            str(registry),
            "--out-dir",
            str(tmp_path / "out"),
            "--delay",
            "0",
            "--jitter",
            "0",
        ]
    )

    assert exit_code == 0
    config = captured["config"]
    assert config.partner_hsn_codes == ("00005411", "29024300", "30049099")
    assert config.include_world_pages is True
    tasks = fetch_module._tasks_for_period(MARCH, config)
    world = [task for task in tasks if task.page_kind == "world"]
    partner = [task for task in tasks if task.page_kind == "partner"]
    assert len(world) == 6  # two flows x three reports
    assert len(partner) == 18  # three codes x two flows x three reports
    assert {task.hsn_code for task in partner} == {"00005411", "29024300", "30049099"}


def test_cli_hsn_flags_override_registry_without_reading_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, FetchConfig] = {}
    capture_fetch(monkeypatch, captured)

    exit_code = fetch_module.main(
        [
            "--start",
            "2026-03-01",
            "--end",
            "2026-03-31",
            "--registry-dir",
            str(tmp_path / "absent-registry"),
            "--hsn",
            "30049099",
            "--hsn",
            "29024300",
            "--out-dir",
            str(tmp_path / "out"),
            "--delay",
            "0",
            "--jitter",
            "0",
        ]
    )

    assert exit_code == 0
    assert captured["config"].partner_hsn_codes == ("30049099", "29024300")


def test_cli_no_world_keeps_registry_partner_splits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = write_registry(
        tmp_path / "registry",
        {"pharma.yaml": [{"hsn_code": "30049099"}]},
    )
    captured: dict[str, FetchConfig] = {}
    capture_fetch(monkeypatch, captured)

    exit_code = fetch_module.main(
        [
            "--start",
            "2026-03-01",
            "--end",
            "2026-03-31",
            "--registry-dir",
            str(registry),
            "--no-world",
            "--out-dir",
            str(tmp_path / "out"),
            "--delay",
            "0",
            "--jitter",
            "0",
        ]
    )

    assert exit_code == 0
    config = captured["config"]
    assert config.include_world_pages is False
    assert config.partner_hsn_codes == ("30049099",)
    tasks = fetch_module._tasks_for_period(MARCH, config)
    assert tasks
    assert all(task.page_kind == "partner" for task in tasks)


def test_cli_help_documents_registry_default_and_world_pages(capsys) -> None:
    with pytest.raises(SystemExit) as excinfo:
        fetch_module.main(["--help"])

    assert excinfo.value.code == 0
    help_text = " ".join(capsys.readouterr().out.split())
    assert "hsn_to_entity/*.yaml" in help_text
    assert "default: registry" in help_text
    assert "world pages are fetched by default" in help_text
