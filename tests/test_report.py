from __future__ import annotations

from datetime import UTC, datetime

from restore_verify.models import CheckResult, Outcome, RestoreResult
from restore_verify.report import console_summary, history_markdown, to_markdown


def _result() -> RestoreResult:
    now = datetime.now(UTC)
    return RestoreResult(
        target="site-a",
        outcome=Outcome.PASS,
        started_at=now,
        finished_at=now,
        rto_s=95.0,
        rpo_s=7200.0,
        backup_created_at=now,
        checks=[CheckResult("http", Outcome.PASS, "HTTP 200 in 12ms")],
    )


def test_markdown_includes_rto_and_checks():
    md = to_markdown(_result())
    assert "RTO" in md
    assert "1m 35s" in md  # 95s should keep the seconds
    assert "http" in md


def test_console_summary_lists_failed_checks():
    result = _result()
    result.outcome = Outcome.FAIL
    result.checks = [CheckResult("sql-count", Outcome.FAIL, "3 rows, expected at least 500")]

    summary = console_summary(result)

    assert "FAIL" in summary
    assert "sql-count" in summary


def test_history_markdown_handles_empty():
    assert "no drills recorded yet" in history_markdown([])
