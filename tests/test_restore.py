"""Orchestration tests: ordering, failure handling and unconditional teardown."""

from __future__ import annotations

from restore_verify.config import CheckSpec, DatabaseSpec, FilesSpec, TargetSpec
from restore_verify.models import Outcome
from restore_verify.runtime import ExecResult
from restore_verify.storage import LocalDirectorySource

from .conftest import FakeContainer, FakeRuntime


def _spec(**overrides) -> TargetSpec:
    defaults = dict(
        name="site-a",
        db=DatabaseSpec(
            environment={"MYSQL_ROOT_PASSWORD": "secret", "MYSQL_DATABASE": "app"},
            ready_timeout_s=5,
            port=3306,
        ),
        files=FilesSpec(extract_to="/var/www/html"),
        checks=[CheckSpec(type="command", name="http-ok", params={"argv": ["true"]})],
        health_timeout_s=2,
        poll_interval_s=0.05,
    )
    defaults.update(overrides)
    return TargetSpec(**defaults)


def _handler(argv, stdin):
    if any("mysqladmin" in part for part in argv):
        return ExecResult(0, "mysqld is alive", "")
    if any("mysql -uroot" in part for part in argv):
        return ExecResult(0, "", "")
    return ExecResult(0, "", "")


def test_successful_drill_passes_and_records_rto(tmp_path, make_backup):
    make_backup()
    container = FakeContainer("site-a", _handler)
    runtime = FakeRuntime(container)
    source = LocalDirectorySource(tmp_path / "backups")

    result = __import__("restore_verify.restore", fromlist=["run_drill"]).run_drill(
        _spec(), source, runtime
    )

    assert result.outcome is Outcome.PASS
    assert result.rto_s is not None and result.rto_s >= 0
    assert result.rpo_s is not None and result.rpo_s > 0
    assert container.restore_db_called()
    assert container.files_restored()


def test_container_is_always_torn_down(tmp_path, make_backup):
    make_backup()
    container = FakeContainer("site-a", _handler)
    runtime = FakeRuntime(container)

    __import__("restore_verify.restore", fromlist=["run_drill"]).run_drill(
        _spec(), LocalDirectorySource(tmp_path / "backups"), runtime
    )

    assert container.stopped is True


def test_container_is_torn_down_even_when_a_check_fails(tmp_path, make_backup):
    make_backup()

    def failing(argv, stdin):
        if any("false" in part for part in argv):
            return ExecResult(1, "", "boom")
        return ExecResult(0, "", "")

    container = FakeContainer("site-a", failing)
    spec = _spec(checks=[CheckSpec(type="command", name="will-fail", params={"argv": ["false"]})])

    result = __import__("restore_verify.restore", fromlist=["run_drill"]).run_drill(
        spec, LocalDirectorySource(tmp_path / "backups"), FakeRuntime(container)
    )

    assert result.outcome is Outcome.FAIL
    assert [c.name for c in result.failed_checks] == ["will-fail"]
    assert container.stopped is True


def test_missing_backup_is_reported_as_error(tmp_path, make_backup):
    make_backup()
    result = __import__("restore_verify.restore", fromlist=["run_drill"]).run_drill(
        _spec(name="ghost"), LocalDirectorySource(tmp_path / "backups"), FakeRuntime()
    )

    assert result.outcome is Outcome.ERROR
    assert "no backups for target" in result.error


def test_database_restore_failure_is_an_error(tmp_path, make_backup):
    make_backup()

    def broken(argv, stdin):
        if any("mysqladmin" in part for part in argv):
            return ExecResult(0, "alive", "")
        if any("mysql -uroot" in part for part in argv):
            return ExecResult(1, "", "ERROR 1045: access denied")
        return ExecResult(0, "", "")

    container = FakeContainer("site-a", broken)
    result = __import__("restore_verify.restore", fromlist=["run_drill"]).run_drill(
        _spec(), LocalDirectorySource(tmp_path / "backups"), FakeRuntime(container)
    )

    assert result.outcome is Outcome.ERROR
    assert "database restore failed" in result.error
    assert container.stopped is True


def test_runtime_failure_is_an_error_not_a_crash(tmp_path, make_backup):
    make_backup()
    runtime = FakeRuntime()
    runtime.raise_on_start = RuntimeError("docker daemon unreachable")

    result = __import__("restore_verify.restore", fromlist=["run_drill"]).run_drill(
        _spec(), LocalDirectorySource(tmp_path / "backups"), runtime
    )

    assert result.outcome is Outcome.ERROR
    assert "docker daemon unreachable" in result.error


def test_unhealthy_target_fails_without_rto(tmp_path, make_backup):
    make_backup()
    container = FakeContainer("site-a", _handler)

    spec = _spec(
        checks=[CheckSpec(type="file", name="missing-file", params={"path": "/does/not/exist"})],
        health_timeout_s=0.2,
    )

    # Fail only the file check: the database must come up, or the drill dies
    # before verification and reports ERROR instead of FAIL.
    def handler(argv, stdin):
        if any("test -s" in part for part in argv):
            return ExecResult(1, "", "no such file")
        return _handler(argv, stdin)

    container._exec_handler = handler

    result = __import__("restore_verify.restore", fromlist=["run_drill"]).run_drill(
        spec, LocalDirectorySource(tmp_path / "backups"), FakeRuntime(container)
    )

    assert result.outcome is Outcome.FAIL
    assert result.rto_s is None
