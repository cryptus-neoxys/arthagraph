"""Pipeline-specific error and gate report types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal


class PipelineError(RuntimeError):
    """Base error for a deterministic build failure."""


class InputError(PipelineError):
    """Raised when staged Bronze inputs are missing or malformed."""


class SliceBudgetError(PipelineError):
    """Raised when a compiled JSON slice exceeds its gzip budget."""


@dataclass(frozen=True, slots=True)
class GateIssue:
    """One machine-readable gate finding."""

    gate: str
    code: str
    message: str
    severity: Literal["fail", "warn"] = "fail"
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "gate": self.gate,
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "details": self.details,
        }


class GateFailure(PipelineError):
    """Raised when one or more loud-fail gates reject the staged inputs."""

    def __init__(self, gate: str, issues: tuple[Any, ...]) -> None:
        self.gate = gate
        self.issues = issues
        failures = [issue for issue in issues if issue.severity == "fail"]
        summary = "; ".join(f"{issue.code}: {issue.message}" for issue in failures[:6])
        if len(failures) > 6:
            summary += f"; and {len(failures) - 6} more"
        super().__init__(f"{gate} gate failed: {summary}")

    def as_dict(self) -> dict[str, Any]:
        return {
            "error": "gate_failure",
            "gate": self.gate,
            "issues": [issue.as_dict() for issue in self.issues],
        }


@dataclass(frozen=True, slots=True)
class ReconciliationCheck:
    """Published-versus-computed reconciliation outcome for one dataset."""

    dataset: str
    published_total: float
    computed_total: float
    delta_pct: float
    status: Literal["pass", "warn", "fail"]
    period: str | None = None
    derived: bool = False
    note: str | None = None

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "dataset": self.dataset,
            "published_total_usd_mn": self.published_total,
            "computed_total_usd_mn": self.computed_total,
            "delta_pct": self.delta_pct,
            "status": self.status,
        }
        if self.period is not None:
            payload["period"] = self.period
        if self.derived:
            payload["derived"] = True
        if self.note is not None:
            payload["note"] = self.note
        return payload


@dataclass(frozen=True, slots=True)
class GateReport:
    """Aggregate result of the four gates."""

    issues: tuple[GateIssue, ...]
    reconciliation: tuple[ReconciliationCheck, ...]
    drift_report_path: str

    @property
    def failures(self) -> tuple[GateIssue, ...]:
        return tuple(issue for issue in self.issues if issue.severity == "fail")

    @property
    def ok(self) -> bool:
        return not self.failures


__all__ = [
    "GateFailure",
    "GateIssue",
    "GateReport",
    "InputError",
    "PipelineError",
    "ReconciliationCheck",
    "SliceBudgetError",
]
