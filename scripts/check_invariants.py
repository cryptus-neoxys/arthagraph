#!/usr/bin/env python3
"""Named-fix checks for mistakes this repository has already shipped.

Each rule prints the remedy, not only the symptom. The replay tests in
``tests/test_repo_invariants.py`` feed the pre-fix snippets to these rules.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOTS = (
    Path("scripts"),
    Path(".github/scripts"),
    Path("adapters"),
    Path("pipeline/src"),
)
SKIP_FILES = {Path("scripts/check_invariants.py")}
GUARDRAIL_LITERALS = {
    "25 * 1024": "GUARDRAILS.max_slice_gzip_bytes",
    "150 * 1024": "GUARDRAILS.max_search_index_gzip_bytes",
    "0.0005": "GUARDRAILS.reconciliation_tolerance",
}


@dataclass(frozen=True, slots=True)
class Violation:
    path: str
    rule: str
    message: str
    fix: str

    def render(self) -> str:
        return f"{self.path}: {self.rule}: {self.message}\n    fix: {self.fix}"


def _steps(document: object) -> list[dict[str, object]]:
    if not isinstance(document, dict):
        return []
    jobs = document.get("jobs")
    if not isinstance(jobs, dict):
        return []
    result: list[dict[str, object]] = []
    for job in jobs.values():
        if not isinstance(job, dict):
            continue
        steps = job.get("steps")
        if isinstance(steps, list):
            result.extend(step for step in steps if isinstance(step, dict))
    return result


def _commands(run: str) -> list[str]:
    commands: list[str] = []
    current: list[str] = []
    for line in run.splitlines():
        current.append(line)
        if not line.rstrip().endswith("\\"):
            commands.append(" ".join(current).strip())
            current = []
    if current:
        commands.append(" ".join(current).strip())
    return commands


def _created_directories(run: str) -> list[str]:
    return [
        match.group(1).strip("'\"")
        for line in run.splitlines()
        for match in [re.search(r"mkdir\s+-p\s+([^\s;&|]+)", line)]
        if match is not None
    ]


def _tee_targets(run: str) -> list[str]:
    targets: list[str] = []
    for line in run.splitlines():
        for match in re.finditer(r"\btee(?:\s+-[a-zA-Z]+)*\s+([^\s|;&]+)", line):
            targets.append(match.group(1).strip("'\""))
    return targets


def check_workflow(path: str, text: str) -> list[Violation]:
    try:
        document = yaml.safe_load(text)
    except yaml.YAMLError:
        return []
    violations: list[Violation] = []
    steps = _steps(document)

    for step in steps:
        run = step.get("run")
        if not isinstance(run, str):
            continue
        for command in _commands(run):
            if command.lstrip().startswith("#"):
                continue
            if re.search(r"(^|[\s;&|])just\s+\S", command):
                violations.append(
                    Violation(
                        path,
                        "WORKFLOW_JUST",
                        "workflow calls just",
                        "Run the underlying `uv run …` or `pnpm …` command; "
                        "CI does not install just.",
                    )
                )

        created = _created_directories(run)
        for target in _tee_targets(run):
            if "$" in target:
                continue
            parent = str(Path(target).parent)
            if parent in {".", ""} or "$" in parent:
                continue
            if parent not in created:
                violations.append(
                    Violation(
                        path,
                        "WORKFLOW_TEE_PARENT",
                        f"tee target {target} has no preceding mkdir",
                        f"Add `mkdir -p {parent}` before the pipeline; under `set -e` the step "
                        "fails when the target directory is missing.",
                    )
                )

    for step in steps:
        uses = str(step.get("uses") or "")
        if not uses.startswith("actions/upload-artifact"):
            continue
        inputs = step.get("with")
        if not isinstance(inputs, dict):
            continue
        upload_path = inputs.get("path")
        rendered = (
            "\n".join(upload_path) if isinstance(upload_path, list) else str(upload_path or "")
        )
        if "web/dist" not in rendered:
            continue
        if str(inputs.get("include-hidden-files")).lower() not in {"true", "yes"}:
            violations.append(
                Violation(
                    path,
                    "WORKFLOW_ARTIFACT_DOTFILES",
                    "web/dist artifact omits hidden files",
                    "Set `include-hidden-files: true`; upload-artifact drops `_headers` and "
                    "`.assetsignore` by default.",
                )
            )
    return violations


def check_python(path: str, text: str) -> list[Violation]:
    violations: list[Violation] = []
    if "urlopen(" in text and "user-agent" not in text.lower():
        violations.append(
            Violation(
                path,
                "HTTP_USER_AGENT",
                "urlopen has no explicit User-Agent",
                "Send an explicit User-Agent; Cloudflare rejects Python-urllib's default with "
                "HTTP 403 (Error 1010).",
            )
        )
    for literal, replacement in GUARDRAIL_LITERALS.items():
        if literal in text:
            violations.append(
                Violation(
                    path,
                    "GUARDRAIL_LITERAL",
                    f"guardrail literal {literal!r} is copied outside config",
                    f"Read `{replacement}` from `config/platform.json`; do not repeat the value.",
                )
            )
    return violations


def scan(root: Path = ROOT) -> list[Violation]:
    violations: list[Violation] = []
    workflow_dir = root / ".github" / "workflows"
    if workflow_dir.is_dir():
        for path in sorted((*workflow_dir.glob("*.yml"), *workflow_dir.glob("*.yaml"))):
            violations.extend(
                check_workflow(str(path.relative_to(root)), path.read_text(encoding="utf-8"))
            )
    for base in SOURCE_ROOTS:
        directory = root / base
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*.py")):
            relative = path.relative_to(root)
            if "tests" in relative.parts or relative in SKIP_FILES:
                continue
            violations.extend(check_python(str(relative), path.read_text(encoding="utf-8")))
    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    violations = scan(args.root)
    for violation in violations:
        print(violation.render(), file=sys.stderr)
    return 1 if violations else 0


if __name__ == "__main__":
    raise SystemExit(main())
