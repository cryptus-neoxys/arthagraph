"""Replay the mistakes the invariant linter is meant to make impossible."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import check_invariants

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "regressions" / "invariants"


def _scan(tmp_path: Path, fixture: str, destination: str) -> list[check_invariants.Violation]:
    target = tmp_path / destination
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes((FIXTURES / fixture).read_bytes())
    return check_invariants.scan(tmp_path)


@pytest.mark.parametrize(
    ("fixture", "destination", "rule", "fix"),
    [
        (
            "just-probe.yml",
            ".github/workflows/just-probe.yml",
            "WORKFLOW_JUST",
            "does not install just",
        ),
        (
            "tee-no-parent.yml",
            ".github/workflows/tee-no-parent.yml",
            "WORKFLOW_TEE_PARENT",
            "mkdir -p dist-data",
        ),
        (
            "artifact-dotfiles.yml",
            ".github/workflows/artifact-dotfiles.yml",
            "WORKFLOW_ARTIFACT_DOTFILES",
            "include-hidden-files: true",
        ),
        (
            "default-ua.py.txt",
            "scripts/default_ua.py",
            "HTTP_USER_AGENT",
            "User-Agent",
        ),
        (
            "guardrail-literal.py.txt",
            "pipeline/src/guardrail_literal.py",
            "GUARDRAIL_LITERAL",
            "config/platform.json",
        ),
    ],
)
def test_past_mistake_is_rejected(
    tmp_path: Path, fixture: str, destination: str, rule: str, fix: str
) -> None:
    violations = _scan(tmp_path, fixture, destination)
    matching = [violation for violation in violations if violation.rule == rule]
    assert matching, [violation.render() for violation in violations]
    assert fix in matching[0].fix


def test_tee_with_a_created_parent_is_allowed(tmp_path: Path) -> None:
    workflow = tmp_path / ".github" / "workflows" / "ok.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "jobs:\n"
        "  build:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        "      - run: |\n"
        "          set -euo pipefail\n"
        "          mkdir -p dist-data\n"
        "          uv run arthagraph build --json | tee dist-data/build_summary.json\n",
        encoding="utf-8",
    )
    assert not [
        violation
        for violation in check_invariants.scan(tmp_path)
        if violation.rule == "WORKFLOW_TEE_PARENT"
    ]


def test_current_repository_is_clean() -> None:
    violations = check_invariants.scan(ROOT)
    assert not violations, "\n".join(violation.render() for violation in violations)
