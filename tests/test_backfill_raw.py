"""Offline tests for the polite historical backfill CLI."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from adapters.nsdl_fpi.fetch import ReportLink
from scripts import backfill_raw as backfill


def test_window_last_14_months_ends_at_last_complete_month() -> None:
    window = backfill.compute_window(14, today=date(2026, 12, 8))

    assert window.start_month == date(2025, 10, 1)
    assert window.end_month == date(2026, 11, 1)
    assert window.monthly_end == date(2026, 11, 30)
    assert window.nsdl_end == date(2026, 12, 8)
    assert len(window.months) == 14
    assert window.months[0] == date(2025, 10, 1)
    assert window.months[-1] == date(2026, 11, 1)


def test_window_rolls_over_year_boundaries() -> None:
    window = backfill.compute_window(3, today=date(2027, 2, 1))

    assert window.start_month == date(2026, 11, 1)
    assert window.end_month == date(2027, 1, 1)
    assert window.monthly_end == date(2027, 1, 31)


@pytest.mark.parametrize("months", [0, -1])
def test_window_rejects_non_positive_months(months: int) -> None:
    with pytest.raises(ValueError, match="at least 1"):
        backfill.compute_window(months, today=date(2026, 12, 8))


def test_plan_counts_per_source() -> None:
    window = backfill.compute_window(14, today=date(2026, 12, 8))

    counts = backfill.plan_counts(window, backfill.SOURCE_NAMES)

    assert counts == {
        "nsdl_fpi": 30,
        "amfi_monthly": 14,
        "tradestat_meidb": 14,
    }


def test_parse_months_list_normalizes_order_whitespace_and_duplicates() -> None:
    parsed = backfill.parse_months_list(" 2026-03, 2025-09,2026-04,2025-09 ,")

    assert parsed == (date(2025, 9, 1), date(2026, 3, 1), date(2026, 4, 1))


@pytest.mark.parametrize("value", ["", "   ", ",", " , "])
def test_parse_months_list_rejects_empty_values(value: str) -> None:
    with pytest.raises(ValueError, match="months-list must not be empty"):
        backfill.parse_months_list(value)


@pytest.mark.parametrize("value", ["2026-13", "2026-00", "2026-1", "September"])
def test_parse_months_list_rejects_malformed_values(value: str) -> None:
    with pytest.raises(ValueError, match="expected YYYY-MM") as excinfo:
        backfill.parse_months_list(value)

    assert value in str(excinfo.value)


def test_compute_months_window_for_explicit_months() -> None:
    window = backfill.compute_months_window(
        backfill.parse_months_list("2025-09,2026-03,2026-04"),
        today=date(2026, 12, 8),
    )

    assert window.months == (date(2025, 9, 1), date(2026, 3, 1), date(2026, 4, 1))
    assert window.selected_months == window.months
    assert window.start_month == date(2025, 9, 1)
    assert window.end_month == date(2026, 4, 1)
    assert window.monthly_end == date(2026, 4, 30)
    assert window.nsdl_end == date(2026, 4, 30)
    assert backfill.plan_counts(window, backfill.SOURCE_NAMES) == {
        "nsdl_fpi": 6,
        "amfi_monthly": 3,
        "tradestat_meidb": 3,
    }


def test_compute_months_window_rejects_empty_months() -> None:
    with pytest.raises(ValueError, match="must not be empty"):
        backfill.compute_months_window([], today=date(2026, 12, 8))


def test_parse_sources_accepts_subsets_and_all() -> None:
    assert backfill.parse_sources("amfi_monthly,nsdl_fpi") == ("nsdl_fpi", "amfi_monthly")
    assert backfill.parse_sources("all") == backfill.SOURCE_NAMES
    with pytest.raises(ValueError, match="unknown source"):
        backfill.parse_sources("nse_prices")
    with pytest.raises(ValueError, match="cannot be combined"):
        backfill.parse_sources("all,nsdl_fpi")


class FakeNsdlAdapter:
    def __init__(self, links: list[ReportLink]) -> None:
        self.links = links
        self.downloaded: list[ReportLink] = []

    def discover(self) -> dict[date, ReportLink]:
        return {link.period_end: link for link in self.links}

    def download(self, link: ReportLink, out_dir: Path) -> Any:
        self.downloaded.append(link)
        out_dir.mkdir(parents=True, exist_ok=True)
        backfill.nsdl_raw_path(link, out_dir).write_text("report", encoding="utf-8")
        return None

    def close(self) -> None:
        pass


def test_nsdl_backfill_skips_files_already_present(tmp_path: Path) -> None:
    first = ReportLink(
        period_end=date(2026, 9, 15),
        url="https://www.fpi.nsdl.co.in/reports/FIIInvestSector_Sep152026.html",
        label="Sep 15, 2026",
    )
    second = ReportLink(
        period_end=date(2026, 9, 30),
        url="https://www.fpi.nsdl.co.in/reports/FIIInvestSector_Sep302026.html",
        label="Sep 30, 2026",
    )
    backfill.nsdl_raw_path(first, tmp_path).parent.mkdir(parents=True, exist_ok=True)
    backfill.nsdl_raw_path(first, tmp_path).write_text("cached", encoding="utf-8")
    adapter = FakeNsdlAdapter([first, second])
    window = backfill.compute_window(2, today=date(2026, 10, 1))

    downloaded = backfill.backfill_nsdl(window, tmp_path, adapter=adapter)

    assert downloaded == 1
    assert adapter.downloaded == [second]


def test_nsdl_backfill_selects_only_links_in_explicit_months(tmp_path: Path) -> None:
    links = [
        ReportLink(
            period_end=date(2025, 9, 15),
            url="https://www.fpi.nsdl.co.in/reports/FIIInvestSector_Sep152025.html",
            label="Sep 15, 2025",
        ),
        ReportLink(
            period_end=date(2025, 9, 30),
            url="https://www.fpi.nsdl.co.in/reports/FIIInvestSector_Sep302025.html",
            label="Sep 30, 2025",
        ),
        ReportLink(
            period_end=date(2025, 10, 15),
            url="https://www.fpi.nsdl.co.in/reports/FIIInvestSector_Oct152025.html",
            label="Oct 15, 2025",
        ),
        ReportLink(
            period_end=date(2026, 3, 31),
            url="https://www.fpi.nsdl.co.in/reports/FIIInvestSector_Mar312026.html",
            label="Mar 31, 2026",
        ),
        ReportLink(
            period_end=date(2026, 4, 30),
            url="https://www.fpi.nsdl.co.in/reports/FIIInvestSector_Apr302026.html",
            label="Apr 30, 2026",
        ),
    ]
    adapter = FakeNsdlAdapter(links)
    window = backfill.compute_months_window(
        backfill.parse_months_list("2025-09,2026-03,2026-04"),
        today=date(2026, 12, 8),
    )

    downloaded = backfill.backfill_nsdl(window, tmp_path, adapter=adapter)

    assert downloaded == 4
    assert adapter.downloaded == [links[0], links[1], links[3], links[4]]


def test_amfi_backfill_downloads_once_per_selected_month(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_client = object()
    fake_links = (object(),)
    ranges: list[tuple[date, date]] = []
    synced: list[int] = []

    def fake_index(*, client: Any) -> Any:
        assert client is fake_client
        return SimpleNamespace(text="<html></html>")

    def fake_discover(html: str) -> tuple[Any, ...]:
        assert html == "<html></html>"
        return fake_links

    def fake_download(
        links: Any, start: date, end: date, out_dir: Path, *, client: Any
    ) -> tuple[Any, ...]:
        assert links == fake_links
        assert client is fake_client
        ranges.append((start, end))
        return (object(),)

    monkeypatch.setattr(backfill, "fetch_index_response", fake_index)
    monkeypatch.setattr(backfill, "discover_workbooks", fake_discover)
    monkeypatch.setattr(backfill, "download_month_range", fake_download)
    window = backfill.compute_months_window(
        backfill.parse_months_list("2025-09,2026-03,2026-04"),
        today=date(2026, 12, 8),
    )

    count = backfill.backfill_amfi(
        window,
        tmp_path,
        client=fake_client,
        on_month_complete=lambda: synced.append(len(ranges)),
    )

    assert count == 3
    assert ranges == [
        (date(2025, 9, 1), date(2025, 9, 30)),
        (date(2026, 3, 1), date(2026, 3, 31)),
        (date(2026, 4, 1), date(2026, 4, 30)),
    ]
    assert synced == [1, 2, 3]


class FakeTradeStatAdapter:
    def __init__(self) -> None:
        self.calls: list[tuple[date, date]] = []

    def fetch_many(self, period: Any, out_dir: Path) -> tuple[Any, ...]:
        self.calls.append((period.start, period.end))
        out_dir.mkdir(parents=True, exist_ok=True)
        return (object(),)


class FailingTradeStatAdapter:
    def __init__(self, fail_on_call: int) -> None:
        self.fail_on_call = fail_on_call
        self.calls = 0

    def fetch_many(self, period: Any, out_dir: Path) -> tuple[Any, ...]:
        self.calls += 1
        if self.calls == self.fail_on_call:
            raise RuntimeError("portal exploded")
        out_dir.mkdir(parents=True, exist_ok=True)
        return (object(),)


def test_tradestat_backfill_prints_month_progress(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    adapter = FakeTradeStatAdapter()
    window = backfill.compute_window(2, today=date(2026, 12, 8))

    completed = backfill.backfill_tradestat(
        window,
        tmp_path,
        hsn_codes=(),
        adapter=adapter,
    )

    assert completed == 2
    assert adapter.calls == [
        (date(2026, 10, 1), date(2026, 10, 31)),
        (date(2026, 11, 1), date(2026, 11, 30)),
    ]
    stderr = capsys.readouterr().err
    assert "[month 1/2] 2026-10" in stderr
    assert "[month 2/2] 2026-11" in stderr


def test_tradestat_backfill_iterates_only_explicit_months(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    adapter = FakeTradeStatAdapter()
    window = backfill.compute_months_window(
        backfill.parse_months_list("2025-09,2026-03,2026-04"),
        today=date(2026, 12, 8),
    )

    completed = backfill.backfill_tradestat(
        window,
        tmp_path,
        hsn_codes=(),
        adapter=adapter,
    )

    assert completed == 3
    assert adapter.calls == [
        (date(2025, 9, 1), date(2025, 9, 30)),
        (date(2026, 3, 1), date(2026, 3, 31)),
        (date(2026, 4, 1), date(2026, 4, 30)),
    ]
    stderr = capsys.readouterr().err
    assert "[month 1/3] 2025-09" in stderr
    assert "[month 2/3] 2026-03" in stderr
    assert "[month 3/3] 2026-04" in stderr


def test_tradestat_backfill_runs_month_hook_after_each_completed_month(tmp_path: Path) -> None:
    adapter = FakeTradeStatAdapter()
    window = backfill.compute_window(2, today=date(2026, 12, 8))
    synced: list[int] = []

    completed = backfill.backfill_tradestat(
        window,
        tmp_path,
        hsn_codes=(),
        adapter=adapter,
        on_month_complete=lambda: synced.append(len(adapter.calls)),
    )

    assert completed == 2
    assert synced == [1, 2]


def test_tradestat_backfill_hook_runs_before_a_later_month_fails(tmp_path: Path) -> None:
    adapter = FailingTradeStatAdapter(fail_on_call=2)
    window = backfill.compute_window(2, today=date(2026, 12, 8))
    synced: list[int] = []

    with pytest.raises(RuntimeError, match="portal exploded"):
        backfill.backfill_tradestat(
            window,
            tmp_path,
            hsn_codes=(),
            adapter=adapter,
            on_month_complete=lambda: synced.append(adapter.calls),
        )

    assert synced == [1]


def test_run_backfill_syncs_r2_after_each_tradestat_month(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fetched: list[date] = []

    class FakeAdapter:
        def __init__(self, config: Any) -> None:
            self.config = config

        def fetch_many(self, period: Any, out_dir: Path) -> tuple[Any, ...]:
            fetched.append(period.start)
            out_dir.mkdir(parents=True, exist_ok=True)
            name = f"meidb_{period.start.isoformat()}_{period.end.isoformat()}.json"
            (out_dir / name).write_text("{}", encoding="utf-8")
            return (object(),)

    syncs: list[set[str]] = []

    def fake_sync(sources: Any, raw_dir: Path, **kwargs: Any) -> tuple[tuple[str, ...], ...]:
        assert tuple(sources) == ("tradestat_meidb",)
        source_dir = Path(raw_dir) / "tradestat_meidb"
        syncs.append({path.name for path in source_dir.glob("meidb_*.json")})
        return ()

    monkeypatch.setattr(backfill, "TradeStatMeidbAdapter", FakeAdapter)
    monkeypatch.setattr(backfill, "latest_published_month", lambda: date(2026, 11, 1))
    monkeypatch.setattr(backfill, "load_registry_hsn_codes", lambda *args, **kwargs: ())
    monkeypatch.setattr(backfill, "sync_raw_to_r2", fake_sync)

    window = backfill.compute_window(2, today=date(2026, 12, 8))
    results = backfill.run_backfill(
        window,
        ("tradestat_meidb",),
        raw_dir=tmp_path / "raw_cache",
        sync_r2=True,
    )

    assert results == {"tradestat_meidb": 2}
    assert fetched == [date(2026, 10, 1), date(2026, 11, 1)]
    assert syncs[0] == {"meidb_2026-10-01_2026-10-31.json"}
    assert syncs[1] == {
        "meidb_2026-10-01_2026-10-31.json",
        "meidb_2026-11-01_2026-11-30.json",
    }


def test_run_backfill_syncs_completed_source_before_a_later_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    syncs: list[tuple[str, ...]] = []

    def fake_sync(sources: Any, raw_dir: Path, **kwargs: Any) -> tuple[tuple[str, ...], ...]:
        syncs.append(tuple(sources))
        return ()

    def fake_amfi(*args: Any, **kwargs: Any) -> int:
        return 2

    def failing_tradestat(*args: Any, **kwargs: Any) -> int:
        raise RuntimeError("portal exploded")

    monkeypatch.setattr(backfill, "backfill_amfi", fake_amfi)
    monkeypatch.setattr(backfill, "backfill_tradestat", failing_tradestat)
    monkeypatch.setattr(backfill, "sync_raw_to_r2", fake_sync)
    window = backfill.compute_months_window(
        backfill.parse_months_list("2025-09,2026-03,2026-04"),
        today=date(2026, 12, 8),
    )

    with pytest.raises(RuntimeError, match="portal exploded"):
        backfill.run_backfill(
            window,
            ("amfi_monthly", "tradestat_meidb"),
            raw_dir=tmp_path / "raw_cache",
            sync_r2=True,
        )

    assert ("amfi_monthly",) in syncs


def test_run_backfill_syncs_nsdl_before_the_final_sweep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    syncs: list[tuple[str, ...]] = []

    def fake_sync(sources: Any, raw_dir: Path, **kwargs: Any) -> tuple[tuple[str, ...], ...]:
        syncs.append(tuple(sources))
        return ()

    monkeypatch.setattr(backfill, "backfill_nsdl", lambda *args, **kwargs: 2)
    monkeypatch.setattr(backfill, "sync_raw_to_r2", fake_sync)
    window = backfill.compute_months_window(
        backfill.parse_months_list("2025-09,2026-03,2026-04"),
        today=date(2026, 12, 8),
    )

    results = backfill.run_backfill(
        window,
        ("nsdl_fpi",),
        raw_dir=tmp_path / "raw_cache",
        sync_r2=True,
    )

    assert results == {"nsdl_fpi": 2}
    assert syncs == [("nsdl_fpi",), ("nsdl_fpi",)]


def test_dry_run_writes_nothing_and_reports_plan(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_backfill(*args: Any, **kwargs: Any) -> int:
        raise AssertionError("dry-run must not fetch")

    monkeypatch.setattr(backfill, "backfill_nsdl", fail_backfill)
    monkeypatch.setattr(backfill, "backfill_amfi", fail_backfill)
    monkeypatch.setattr(backfill, "backfill_tradestat", fail_backfill)
    raw_dir = tmp_path / "raw_cache"

    exit_code = backfill.main(
        [
            "--dry-run",
            "--months",
            "3",
            "--sources",
            "amfi_monthly,tradestat_meidb",
            "--raw-dir",
            str(raw_dir),
        ]
    )

    assert exit_code == 0
    assert not raw_dir.exists()
    output = capsys.readouterr().out
    assert "amfi_monthly: 3 period(s)" in output
    assert "tradestat_meidb: 3 period(s)" in output
    assert '"periods": {"amfi_monthly": 3, "tradestat_meidb": 3}' in output


def test_main_dry_run_with_months_list_reports_selected_months(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_backfill(*args: Any, **kwargs: Any) -> int:
        raise AssertionError("dry-run must not fetch")

    monkeypatch.setattr(backfill, "backfill_nsdl", fail_backfill)
    monkeypatch.setattr(backfill, "backfill_amfi", fail_backfill)
    monkeypatch.setattr(backfill, "backfill_tradestat", fail_backfill)
    monkeypatch.setattr(
        backfill,
        "datetime",
        SimpleNamespace(now=lambda tz=None: datetime(2026, 12, 8, tzinfo=UTC)),
    )
    raw_dir = tmp_path / "raw_cache"

    exit_code = backfill.main(
        [
            "--dry-run",
            "--months-list",
            "2025-09,2026-03,2026-04",
            "--raw-dir",
            str(raw_dir),
        ]
    )

    assert exit_code == 0
    assert not raw_dir.exists()
    output = capsys.readouterr().out
    assert (
        "Backfill months: 2025-09, 2026-03, 2026-04 (3 selected month(s)); NSDL through 2026-04-30"
    ) in output
    assert "nsdl_fpi: 6 period(s)" in output
    assert "amfi_monthly: 3 period(s)" in output
    assert "tradestat_meidb: 3 period(s)" in output
    assert ('"periods": {"amfi_monthly": 3, "nsdl_fpi": 6, "tradestat_meidb": 3}') in output


def test_main_rejects_invalid_months_list(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = backfill.main(["--dry-run", "--months-list", "2026-13"])

    assert exit_code == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert "expected YYYY-MM" in payload["error"]


def test_main_months_list_takes_precedence_over_months(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        backfill,
        "datetime",
        SimpleNamespace(now=lambda tz=None: datetime(2026, 12, 8, tzinfo=UTC)),
    )
    raw_dir = tmp_path / "raw_cache"

    exit_code = backfill.main(
        [
            "--dry-run",
            "--months",
            "3",
            "--months-list",
            "2025-09,2026-03,2026-04",
            "--raw-dir",
            str(raw_dir),
        ]
    )

    assert exit_code == 0
    output = capsys.readouterr().out
    assert "Backfill months: 2025-09, 2026-03, 2026-04 (3 selected month(s))" in output
    assert "Backfill window:" not in output
    assert '"periods": {"amfi_monthly": 3, "nsdl_fpi": 6, "tradestat_meidb": 3}' in output


def test_sync_r2_sets_checksum_env_and_never_deletes(tmp_path: Path) -> None:
    source_dir = tmp_path / "raw_cache" / "nsdl_fpi"
    source_dir.mkdir(parents=True)
    (source_dir / "report.html").write_text("x", encoding="utf-8")
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def runner(command: list[str], **kwargs: Any) -> None:
        calls.append((command, kwargs))

    commands = backfill.sync_raw_to_r2(
        ("nsdl_fpi",),
        tmp_path / "raw_cache",
        env={
            "R2_BUCKET_NAME": "arthagraph-test",
            "CLOUDFLARE_ACCOUNT_ID": "account123",
        },
        runner=runner,
    )

    assert len(commands) == 1
    command = commands[0]
    assert "--delete" not in command
    assert command[3] == str(source_dir)
    assert command[4] == "s3://arthagraph-test/raw/nsdl_fpi"
    assert "https://account123.r2.cloudflarestorage.com" in command
    env = calls[0][1]["env"]
    assert env["AWS_REQUEST_CHECKSUM_CALCULATION"] == "when_required"
    assert env["AWS_RESPONSE_CHECKSUM_VALIDATION"] == "when_required"
