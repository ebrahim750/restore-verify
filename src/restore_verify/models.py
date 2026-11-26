"""Result types shared across the pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


class Outcome(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    ERROR = "error"
    SKIPPED = "skipped"


@dataclass
class CheckResult:
    name: str
    outcome: Outcome
    detail: str = ""
    duration_s: float = 0.0

    @property
    def ok(self) -> bool:
        return self.outcome is Outcome.PASS


@dataclass
class RestoreResult:
    """Outcome of one restore drill for one target."""

    target: str
    outcome: Outcome
    started_at: datetime
    finished_at: datetime | None = None
    rto_s: float | None = None
    rpo_s: float | None = None
    backup_created_at: datetime | None = None
    checks: list[CheckResult] = field(default_factory=list)
    error: str = ""
    container_id: str = ""

    @property
    def failed_checks(self) -> list[CheckResult]:
        return [c for c in self.checks if not c.ok]

    def summary(self) -> str:
        if self.outcome is Outcome.PASS:
            rto = f"{self.rto_s:.1f}s" if self.rto_s is not None else "?"
            rpo = f"{self.rpo_s / 3600:.1f}h" if self.rpo_s is not None else "?"
            return f"{self.target}: PASS (RTO {rto}, RPO {rpo})"
        if self.outcome is Outcome.ERROR:
            return f"{self.target}: ERROR — {self.error}"
        failed = ", ".join(c.name for c in self.failed_checks) or "unknown"
        return f"{self.target}: {self.outcome.value.upper()} — failed: {failed}"
