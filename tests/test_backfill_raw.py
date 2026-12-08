"""Offline tests for the polite historical backfill CLI."""

from __future__ import annotations

from datetime import date
from pathlib import Path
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
