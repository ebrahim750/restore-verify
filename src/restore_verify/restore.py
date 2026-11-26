"""The drill orchestrator.

Order matters: fetch and verify the backup, start a disposable target, restore
into it, then gate on health checks. Teardown is unconditional — a failed drill
must not leave a container holding the host's disk.
"""

from __future__ import annotations

import contextlib
import gzip
import time
from datetime import UTC, datetime
from pathlib import Path

from .checks import CheckContext, build_checks
from .config import TargetSpec
from .models import CheckResult, Outcome, RestoreResult
from .runtime import RestoreRuntime
from .storage import BackupArtifact, BackupError, BackupSource

_ARCHIVE_TAR_GZ = (".tar.gz", ".tgz")


def _read_dump(path: Path) -> bytes:
    raw = path.read_bytes()
    if path.suffix == ".gz":
        return gzip.decompress(raw)
    return raw


def _restore_files(container, archive: Path, extract_to: str, timeout: float = 600.0) -> None:
    data = archive.read_bytes()
    if archive.name.endswith(_ARCHIVE_TAR_GZ):
        script = f'mkdir -p "{extract_to}" && tar -xzf - -C "{extract_to}"'
    elif archive.name.endswith(".tar"):
        script = f'mkdir -p "{extract_to}" && tar -xf - -C "{extract_to}"'
    else:
        raise BackupError(f"unsupported file archive format: {archive.name}")

    result = container.exec(["sh", "-c", script], timeout=timeout, stdin=data)
    if not result.ok:
        raise BackupError(f"file restore failed: {result.stderr.strip()[:300]}")


def _wait_for_database(container, spec: TargetSpec, deadline: float) -> bool:
    """Poll until the database engine accepts connections."""
    while time.monotonic() < deadline:
        if spec.db.engine == "mysql":
            probe = container.exec(
                [
                    "sh",
                    "-c",
                    'mysqladmin ping -h 127.0.0.1 -uroot -p"$MYSQL_ROOT_PASSWORD" --silent',
                ],
                timeout=10,
            )
        else:
            probe = container.exec(["sh", "-c", "pg_isready -q"], timeout=10)
        if probe.ok:
            return True
        time.sleep(2)
    return False


def _gate_on_checks(
    checks, ctx: CheckContext, timeout_s: float, poll_s: float
) -> list[CheckResult]:
    """Run every check, retrying the failed ones until the deadline.

    Retrying as a group rather than failing on first attempt matters: a restored
    application legitimately 502s for a few seconds while its own caches warm.
    """
    deadline = time.monotonic() + timeout_s
    results: list[CheckResult] = []

    while True:
        results = [check.evaluate(ctx) for check in checks]
        if all(r.ok for r in results):
            return results
        if time.monotonic() >= deadline:
            return results
        time.sleep(poll_s)


def run_drill(
    spec: TargetSpec,
    source: BackupSource,
    runtime: RestoreRuntime,
    container_name: str | None = None,
) -> RestoreResult:
    """Restore one target into a throwaway container and verify it."""
    started_wall = datetime.now(UTC)
    started_mono = time.monotonic()
    result = RestoreResult(target=spec.name, outcome=Outcome.ERROR, started_at=started_wall)

    try:
        artifact: BackupArtifact = source.latest(spec.name)
    except BackupError as exc:
        result.error = str(exc)
        result.finished_at = datetime.now(UTC)
        return result

    result.backup_created_at = artifact.created_at
    result.rpo_s = artifact.age_seconds

    name = container_name or f"rv-{spec.name}-{int(started_wall.timestamp())}"
    container = None
    try:
        container = runtime.start(spec.db.image, name, spec.db.environment, ports={spec.db.port})
        result.container_id = container.id

        deadline = time.monotonic() + spec.db.ready_timeout_s
        if not _wait_for_database(container, spec, deadline):
            result.error = f"database did not become ready within {spec.db.ready_timeout_s:.0f}s"
            return _finish(result, started_mono)

        dump = _read_dump(artifact.db_path)
        restore = container.exec(spec.db.default_restore_argv(), timeout=900, stdin=dump)
        if not restore.ok:
            result.error = f"database restore failed: {restore.stderr.strip()[:300]}"
            return _finish(result, started_mono)

        _restore_files(container, artifact.files_path, spec.files.extract_to)

        checks = build_checks(spec.checks)
        ctx = CheckContext(container=container, db=spec.db)
        result.checks = _gate_on_checks(checks, ctx, spec.health_timeout_s, spec.poll_interval_s)

        if all(c.ok for c in result.checks):
            result.outcome = Outcome.PASS
            # RTO is measured to the moment the restored system first answered a
            # check, not to teardown.
            result.rto_s = time.monotonic() - started_mono
        else:
            result.outcome = Outcome.FAIL
        return _finish(result, started_mono)

    except Exception as exc:  # noqa: BLE001 - a drill must record any failure, not crash the run
        result.error = f"{type(exc).__name__}: {exc}"
        return _finish(result, started_mono)
    finally:
        if container is not None:
            # Teardown must never mask the drill's result.
            with contextlib.suppress(Exception):
                container.stop()


def _finish(result: RestoreResult, started_mono: float) -> RestoreResult:
    result.finished_at = datetime.now(UTC)
    if result.rto_s is None and result.outcome is Outcome.PASS:
        result.rto_s = time.monotonic() - started_mono
    return result
