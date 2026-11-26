from __future__ import annotations

from datetime import UTC, datetime

from restore_verify.history import HistoryStore
from restore_verify.models import CheckResult, Outcome, RestoreResult


def _result(target="site-a", outcome=Outcome.PASS, rto=42.0) -> RestoreResult:
    now = datetime.now(UTC)
    return RestoreResult(
        target=target,
        outcome=outcome,
        started_at=now,
        finished_at=now,
        rto_s=rto,
        rpo_s=3600.0,
        backup_created_at=now,
        checks=[CheckResult("http", Outcome.PASS, "ok")],
    )


def test_record_and_read_back(tmp_path):
    store = HistoryStore(tmp_path / "history.db")
    store.record(_result())

    rows = store.recent("site-a")
    assert len(rows) == 1
    assert rows[0].outcome == "pass"
    assert rows[0].rto_s == 42.0


def test_success_rate_reflects_failures(tmp_path):
    store = HistoryStore(tmp_path / "history.db")
    store.record(_result(outcome=Outcome.PASS))
    store.record(_result(outcome=Outcome.FAIL))

    assert store.success_rate("site-a") == 0.5


def test_success_rate_is_none_without_runs(tmp_path):
    store = HistoryStore(tmp_path / "history.db")
    assert store.success_rate("nothing") is None


def test_recent_filters_by_target(tmp_path):
    store = HistoryStore(tmp_path / "history.db")
    store.record(_result("a"))
    store.record(_result("b"))

    assert len(store.recent("a")) == 1
    assert len(store.recent()) == 2
