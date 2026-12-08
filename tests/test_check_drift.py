"""Offline tests for the upstream-drift publication gate.

The gate must block only on structural failures or ``severity: "fail"`` gate
issues. Non-blocking ``NSDL_TOTAL_ROUNDING`` warnings may be numerous, but they
must stay visible without halting publication.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_module() -> Any:
    spec = importlib.util.spec_from_file_location(
        "arthagraph_check_drift", ROOT / ".github" / "scripts" / "check_drift.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


check_drift = _load_module()
MARKER = check_drift.MARKER


@pytest.fixture(autouse=True)
def _isolate_ci_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests from appending to the real Actions step summary."""
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)


def _pass_checks() -> dict[str, Any]:
    return {
        "amfi_buckets": {"allowed": ["sec:amfi-equity"], "status": "pass", "unknown": []},
        "nsdl_sector_labels": {"status": "pass", "unmapped": []},
        "tradestat_unit_transitions": {"observed": [], "status": "pass"},
    }


def _warning(index: int) -> dict[str, Any]:
    return {
        "gate": "reconciliation_sum",
        "code": "NSDL_TOTAL_ROUNDING",
        "severity": "warn",
        "message": (
            f"import:fpi_equity_net_flow_2025_10_{index:02d}:value_inr_cr "
            "is within the NSDL integer-rounding envelope"
        ),
        "context": {"abs_delta": 1.0, "row_count": 20},
    }


def _failure() -> dict[str, Any]:
    return {
        "gate": "reconciliation_sum",
        "code": "NSDL_TOTAL_MISMATCH",
        "severity": "fail",
        "message": "import:fpi_equity_net_flow_2025_10_15:value_inr_cr differs",
        "context": {"published": 100.0, "computed": 200.0},
    }


def _report(
    *,
    checks: dict[str, Any] | None = None,
    gates: dict[str, Any] | None = None,
    issues: list[dict[str, Any]] | None = None,
    status: str = "pass",
) -> dict[str, Any]:
    return {
        "checks": _pass_checks() if checks is None else checks,
        "gates": gates or {},
        "status": status,
        "issues": issues or [],
    }


class FakeGh:
    def __init__(self, open_issues: tuple[int, ...] = ()) -> None:
        self.open_issues = open_issues
        self.calls: list[list[str]] = []
        self.bodies: list[str] = []

    def __call__(self, args: list[str], *, check: bool = True) -> Any:
        self.calls.append(list(args))
        if args[:2] == ["issue", "list"]:
            payload = [
                {"number": number, "body": f"{MARKER}\nprevious drift"}
                for number in self.open_issues
            ]
            return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
        if args[:2] == ["label", "create"]:
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if "--body-file" in args:
            self.bodies.append(
                Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8")
            )
        return SimpleNamespace(
            returncode=0,
            stdout="https://github.com/owner/repo/issues/1",
            stderr="",
        )


def _run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    report: dict[str, Any],
    *,
    open_issues: tuple[int, ...] = (),
) -> tuple[int, list[list[str]], str]:
    report_path = tmp_path / "drift_report.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    summary_path = tmp_path / "step_summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_path))
    monkeypatch.setenv("ARTHAGRAPH_SNAPSHOT", "2026-12-08")
    fake = FakeGh(open_issues)
    monkeypatch.setattr(check_drift, "_gh", fake)

    code = check_drift.main(["--report", str(report_path), "--repo", "owner/repo"])
    summary = summary_path.read_text(encoding="utf-8") if summary_path.exists() else ""
    return code, fake.calls, summary


def test_warn_only_report_is_non_blocking_and_visible(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    warnings = [_warning(index) for index in range(100)]
    report = _report(
        gates={
            "schema_contract": {"status": "pass", "issues": []},
            "reconciliation_sum": {"status": "warn", "issues": warnings},
        },
        issues=warnings,
    )

    code, calls, summary = _run(tmp_path, monkeypatch, report)

    assert code == 0
    assert not [call for call in calls if call[:2] in (["issue", "create"], ["issue", "edit"])]
    output = capsys.readouterr().out
    assert "100 non-blocking warning(s); publication may continue" in output
    assert "NSDL_TOTAL_ROUNDING" in output
    assert "2025_10_99" in output
    assert "Non-blocking warnings (100)" in summary
    assert "2025_10_99" in summary
    assert "No blocking drift. Publication may continue." in summary


def test_warn_only_report_closes_stale_drift_issue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    warnings = [_warning(0)]
    report = _report(
        gates={"reconciliation_sum": {"status": "warn", "issues": warnings}},
        issues=warnings,
    )

    code, calls, _ = _run(tmp_path, monkeypatch, report, open_issues=(36,))

    assert code == 0
    closes = [call for call in calls if call[:2] == ["issue", "close"]]
    assert len(closes) == 1
    assert closes[0][2] == "36"
    assert "Recovered" in closes[0][-1]
    assert "no blocking drift" in closes[0][-1]


def test_gate_warnings_are_logged_without_top_level_issues(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    report = _report(
        gates={"reconciliation_sum": {"status": "warn", "issues": [_warning(0)]}},
        issues=[],
    )

    code, _, summary = _run(tmp_path, monkeypatch, report)

    assert code == 0
    output = capsys.readouterr().out
    assert "1 non-blocking warning(s)" in output
    assert "NSDL_TOTAL_ROUNDING" in output
    assert "Non-blocking warnings (1)" in summary


def test_gate_status_warn_without_issues_does_not_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report = _report(gates={"reconciliation_sum": {"status": "warn", "issues": []}})

    code, calls, _ = _run(tmp_path, monkeypatch, report)

    assert code == 0
    assert not [call for call in calls if call[:2] in (["issue", "create"], ["issue", "edit"])]


def test_structured_warn_report_ignores_legacy_failure_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    warning = _warning(0)
    report = _report(
        gates={"reconciliation_sum": {"status": "warn", "issues": [warning]}},
        issues=[warning],
    )
    report.update(
        {
            "status": "fail",
            "findings": ["stale legacy finding"],
            "requires_review": True,
        }
    )

    code, calls, _ = _run(tmp_path, monkeypatch, report)

    assert code == 0
    assert not [call for call in calls if call[:2] in (["issue", "create"], ["issue", "edit"])]


def test_gate_status_fail_with_only_warnings_does_not_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    warning = _warning(0)
    report = _report(
        gates={"reconciliation_sum": {"status": "fail", "issues": [warning]}},
        issues=[warning],
    )

    code, _, _ = _run(tmp_path, monkeypatch, report)

    assert code == 0


def test_gate_status_fail_without_issues_blocks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report = _report(gates={"reconciliation_sum": {"status": "fail", "issues": []}})

    code, _, _ = _run(tmp_path, monkeypatch, report)

    assert code == 1


def test_failed_structural_status_spelling_blocks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report = _report(checks={"amfi_buckets": {"status": "failed"}}, gates={})

    code, _, _ = _run(tmp_path, monkeypatch, report)

    assert code == 1


def test_top_level_fail_issue_blocks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    report = _report(gates={}, issues=[_failure()])

    code, _, _ = _run(tmp_path, monkeypatch, report)

    assert code == 1


def test_check_status_warn_does_not_block(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    report = _report(checks={"amfi_buckets": {"status": "warn"}}, gates={}, issues=[])

    code, _, _ = _run(tmp_path, monkeypatch, report)

    assert code == 0


def test_nested_check_failure_issue_blocks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    report = _report(
        checks={"amfi_buckets": {"status": "pass", "issues": [_failure()]}},
        gates={},
    )

    code, _, _ = _run(tmp_path, monkeypatch, report)

    assert code == 1


def test_opaque_legacy_report_still_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    code, _, _ = _run(tmp_path, monkeypatch, {"status": "fail"})

    assert code == 1


def test_explicit_no_drift_overrides_legacy_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    code, _, _ = _run(
        tmp_path,
        monkeypatch,
        {"has_drift": False, "findings": ["stale legacy finding"]},
    )

    assert code == 0


def test_failing_structural_check_blocks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    report = _report(checks={"amfi_buckets": {"status": "fail", "unknown": []}})

    code, calls, _ = _run(tmp_path, monkeypatch, report)

    assert code == 1
    assert [call for call in calls if call[:2] == ["issue", "create"]]


@pytest.mark.parametrize("gate_status", ["fail", "warn"])
def test_failing_gate_issue_blocks(
    gate_status: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    failure = _failure()
    report = _report(
        gates={"reconciliation_sum": {"status": gate_status, "issues": [failure]}},
        issues=[failure],
    )

    code, calls, _ = _run(tmp_path, monkeypatch, report)

    assert code == 1
    created = [call for call in calls if call[:2] == ["issue", "create"]]
    assert created


def test_blocking_report_creates_labeled_marker_issue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    failure = _failure()
    report = _report(
        gates={"reconciliation_sum": {"status": "fail", "issues": [failure]}},
        issues=[failure],
    )
    report_path = tmp_path / "drift_report.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    fake = FakeGh()
    monkeypatch.setattr(check_drift, "_gh", fake)

    code = check_drift.main(["--report", str(report_path), "--repo", "owner/repo"])

    assert code == 1
    create = next(call for call in fake.calls if call[:2] == ["issue", "create"])
    assert "--label" in create
    assert create[create.index("--label") + 1] == "upstream-drift"
    assert fake.bodies
    assert MARKER in fake.bodies[0]
    assert "### Blocking findings" in fake.bodies[0]


def test_blocking_report_updates_the_existing_issue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    failure = _failure()
    report = _report(
        gates={"reconciliation_sum": {"status": "fail", "issues": [failure]}},
        issues=[failure],
    )

    code, calls, _ = _run(tmp_path, monkeypatch, report, open_issues=(36,))

    assert code == 1
    edits = [call for call in calls if call[:2] == ["issue", "edit"]]
    assert len(edits) == 1
    assert edits[0][2] == "36"


def test_blocking_report_closes_duplicate_issues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    failure = _failure()
    report = _report(
        gates={"reconciliation_sum": {"status": "fail", "issues": [failure]}},
        issues=[failure],
    )

    code, calls, _ = _run(tmp_path, monkeypatch, report, open_issues=(36, 37))

    assert code == 1
    assert next(call for call in calls if call[:2] == ["issue", "edit"])[2] == "36"
    closes = [call for call in calls if call[:2] == ["issue", "close"]]
    assert len(closes) == 1
    assert closes[0][2] == "37"
    assert "Duplicate drift alert superseded by #36." in closes[0][-1]


def test_warn_and_fail_together_blocks_but_still_logs_warnings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    warning = _warning(0)
    failure = _failure()
    report = _report(
        gates={
            "reconciliation_sum": {
                "status": "fail",
                "issues": [warning, failure],
            }
        },
        issues=[warning, failure],
        status="fail",
    )

    code, _, summary = _run(tmp_path, monkeypatch, report)

    assert code == 1
    output = capsys.readouterr().out
    assert "1 non-blocking warning(s)" in output
    assert "NSDL_TOTAL_ROUNDING" in output
    assert "**BLOCKING**" in summary
    assert "Non-blocking warnings (1)" in summary


def test_legacy_issue_without_severity_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    legacy = {
        "gate": "reconciliation_sum",
        "code": "LEGACY_TOTAL_MISMATCH",
        "message": "unclassified finding",
    }
    report = _report(gates={"reconciliation_sum": {"status": "pass", "issues": [legacy]}})

    code, _, _ = _run(tmp_path, monkeypatch, report)

    assert code == 1


def test_explicit_has_drift_boolean_blocks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    report = _report()
    report["has_drift"] = True

    code, _, _ = _run(tmp_path, monkeypatch, report)

    assert code == 1


def test_close_failure_does_not_block_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report = _report(gates={"reconciliation_sum": {"status": "warn", "issues": [_warning(0)]}})
    report_path = tmp_path / "drift_report.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")

    class FailingCloseGh(FakeGh):
        def __call__(self, args: list[str], *, check: bool = True) -> Any:
            if args[:2] == ["issue", "close"]:
                self.calls.append(list(args))
                raise check_drift.subprocess.CalledProcessError(1, args)
            return super().__call__(args, check=check)

    fake = FailingCloseGh(open_issues=(36,))
    monkeypatch.setattr(check_drift, "_gh", fake)

    code = check_drift.main(["--report", str(report_path), "--repo", "owner/repo"])

    assert code == 0


def test_missing_gh_does_not_block_clean_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report = _report(gates={"reconciliation_sum": {"status": "warn", "issues": [_warning(0)]}})
    report_path = tmp_path / "drift_report.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")

    def missing_gh(args: list[str], *, check: bool = True) -> Any:
        raise FileNotFoundError("gh")

    monkeypatch.setattr(check_drift, "_gh", missing_gh)

    code = check_drift.main(["--report", str(report_path), "--repo", "owner/repo"])

    assert code == 0


def test_warning_only_report_without_repo_exits_zero(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    report = _report(gates={"reconciliation_sum": {"status": "warn", "issues": [_warning(0)]}})
    report_path = tmp_path / "drift_report.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)

    def unexpected_gh(args: list[str], *, check: bool = True) -> Any:
        raise AssertionError("clean reports without a repo must not call gh")

    monkeypatch.setattr(check_drift, "_gh", unexpected_gh)

    code = check_drift.main(["--report", str(report_path)])

    assert code == 0
    assert "skipping recovery close" in capsys.readouterr().out


class FailingListGh(FakeGh):
    def __call__(self, args: list[str], *, check: bool = True) -> Any:
        self.calls.append(list(args))
        if args[:2] == ["issue", "list"]:
            return SimpleNamespace(returncode=1, stdout="", stderr="API unavailable")
        return super().__call__(args, check=check)


def test_blocking_report_does_not_create_a_duplicate_on_list_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    failure = _failure()
    report = _report(
        gates={"reconciliation_sum": {"status": "fail", "issues": [failure]}},
        issues=[failure],
    )
    report_path = tmp_path / "drift_report.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    fake = FailingListGh()
    monkeypatch.setattr(check_drift, "_gh", fake)

    code = check_drift.main(["--report", str(report_path), "--repo", "owner/repo"])

    assert code == 1
    assert not [call for call in fake.calls if call[:2] == ["issue", "create"]]


def test_warning_report_skips_close_on_list_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    warning = _warning(0)
    report = _report(
        gates={"reconciliation_sum": {"status": "warn", "issues": [warning]}},
        issues=[warning],
    )
    report_path = tmp_path / "drift_report.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    fake = FailingListGh(open_issues=(36,))
    monkeypatch.setattr(check_drift, "_gh", fake)

    code = check_drift.main(["--report", str(report_path), "--repo", "owner/repo"])

    assert code == 0
    assert not [call for call in fake.calls if call[:2] == ["issue", "close"]]


def test_missing_report_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(check_drift, "_gh", FakeGh())

    code = check_drift.main(["--report", str(tmp_path / "absent.json"), "--repo", "owner/repo"])

    assert code == 2


def test_invalid_json_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "drift_report.json"
    path.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(check_drift, "_gh", FakeGh())

    code = check_drift.main(["--report", str(path), "--repo", "owner/repo"])

    assert code == 2


def test_non_object_report_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "drift_report.json"
    path.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(check_drift, "_gh", FakeGh())

    code = check_drift.main(["--report", str(path), "--repo", "owner/repo"])

    assert code == 2


def test_directory_report_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(check_drift, "_gh", FakeGh())

    code = check_drift.main(["--report", str(tmp_path), "--repo", "owner/repo"])

    assert code == 2
