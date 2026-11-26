"""Fixtures: backup sets on disk and an in-memory restore runtime.

The runtime is faked rather than mocked-per-call so the orchestrator is
exercised end to end: start, restore, verify, teardown, in the real order.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import tarfile
from pathlib import Path

import pytest

from restore_verify.runtime import ExecResult


@pytest.fixture
def make_backup(tmp_path: Path):
    """Build a backup set that matches the layout LocalDirectorySource expects."""

    def _make(
        target: str = "site-a",
        stamp: str = "20260101T030000Z",
        created_at: str = "2026-01-01T03:00:00+00:00",
        corrupt: bool = False,
    ) -> Path:
        directory = tmp_path / "backups" / target / stamp
        directory.mkdir(parents=True, exist_ok=True)

        db_bytes = gzip.compress(b"CREATE TABLE t (id INT);\nINSERT INTO t VALUES (1);\n")
        db_file = directory / "db.sql.gz"
        db_file.write_bytes(db_bytes)

        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
            payload = b"<?php echo 'ok';"
            info = tarfile.TarInfo("index.php")
            info.size = len(payload)
            tar.addfile(info, io.BytesIO(payload))
        files_file = directory / "files.tar.gz"
        files_file.write_bytes(buffer.getvalue())

        manifest = {
            "created_at": created_at,
            "db": {"name": db_file.name, "sha256": hashlib.sha256(db_bytes).hexdigest()},
            "files": {
                "name": files_file.name,
                "sha256": hashlib.sha256(files_file.read_bytes()).hexdigest(),
            },
        }
        if corrupt:
            manifest["db"]["sha256"] = "0" * 64
        (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        return directory

    return _make


class FakeContainer:
    """Records every interaction so tests can assert on teardown and restore."""

    def __init__(self, name: str, exec_handler=None) -> None:
        self.id = f"fake-{name}"
        self.name = name
        self.exec_calls: list[list[str]] = []
        self.stopped = False
        self._exec_handler = exec_handler or (lambda argv, stdin: ExecResult(0, "", ""))

    def published_port(self, internal: int) -> int:
        return 40000 + internal % 1000

    def exec(self, argv, timeout, stdin=None):
        self.exec_calls.append(argv)
        return self._exec_handler(argv, stdin)

    def logs(self, tail: int = 50) -> str:
        return ""

    def stop(self, timeout: float = 30.0) -> None:
        self.stopped = True

    # helpers for assertions
    def restore_db_called(self) -> bool:
        return any(any("mysql" in part for part in call) for call in self.exec_calls)

    def files_restored(self) -> bool:
        return any(any("tar -x" in part for part in call) for call in self.exec_calls)


class FakeRuntime:
    def __init__(self, container: FakeContainer | None = None) -> None:
        self.started: list[tuple[str, str, dict]] = []
        self._container = container
        self.raise_on_start: Exception | None = None

    def start(self, image: str, name: str, environment: dict, ports=None) -> FakeContainer:
        if self.raise_on_start:
            raise self.raise_on_start
        self.started.append((image, name, environment))
        self._container = self._container or FakeContainer(name)
        return self._container


@pytest.fixture
def fake_runtime():
    return FakeRuntime
