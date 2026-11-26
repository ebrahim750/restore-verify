"""Rendering drill results."""

from __future__ import annotations

from .history import RunRow
from .models import RestoreResult

_STATUS = {"pass": "PASS", "fail": "FAIL", "error": "ERROR", "skipped": "SKIP"}


def _human(seconds: float | None) -> str:
    """Render a duration without rounding away the part that matters."""
    if seconds is None:
        return "—"
    if seconds < 90:
        return f"{seconds:.0f}s"
    if seconds < 3600:
        minutes, remainder = divmod(int(seconds), 60)
        return f"{minutes}m {remainder:02d}s"
    hours, remainder = divmod(int(seconds), 3600)
    return f"{hours}h {remainder // 60:02d}m"


def to_markdown(result: RestoreResult) -> str:
    backup_stamp = result.backup_created_at.isoformat() if result.backup_created_at else "—"
    lines = [
        f"## {result.target} — {_STATUS.get(result.outcome.value, result.outcome.value)}",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| RTO (time to restored + verified) | {_human(result.rto_s)} |",
        f"| RPO (age of the backup used) | {_human(result.rpo_s)} |",
        f"| Backup timestamp | {backup_stamp} |",
        f"| Started | {result.started_at.isoformat()} |",
    ]
    if result.error:
        lines.append(f"| Error | {result.error} |")

    if result.checks:
        lines += ["", "| Check | Result | Detail |", "|---|---|---|"]
        for check in result.checks:
            lines.append(
                f"| {check.name} | {_STATUS.get(check.outcome.value, check.outcome.value)} "
                f"| {check.detail} |"
            )
    return "\n".join(lines)


def history_markdown(rows: list[RunRow], target: str | None = None) -> str:
    heading = f"## Drill history — {target}" if target else "## Drill history"
    lines = [
        heading,
        "",
        "| Started | Target | Result | RTO | RPO | Note |",
        "|---|---|---|---|---|---|",
    ]
    for row in rows:
        note = row.error[:60] if row.error else ""
        lines.append(
            f"| {row.started_at[:19].replace('T', ' ')} | {row.target} "
            f"| {_STATUS.get(row.outcome, row.outcome)} | {_human(row.rto_s)} "
            f"| {_human(row.rpo_s)} | {note} |"
        )
    if len(rows) == 0:
        lines.append("| — | — | — | — | — | no drills recorded yet |")
    return "\n".join(lines)


def console_summary(result: RestoreResult) -> str:
    """One-line status plus a line per failed check."""
    lines = [result.summary()]
    for check in result.failed_checks:
        lines.append(f"    ✗ {check.name}: {check.detail}")
    return "\n".join(lines)
