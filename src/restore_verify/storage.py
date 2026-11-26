"""Backup sources.

A source answers one question: what is the newest restorable backup for this
target, and where are its parts? Everything downstream is source-agnostic.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol


class BackupError(RuntimeError):
    """Raised when a backup is missing, incomplete or corrupt."""


@dataclass(frozen=True)
class BackupArtifact:
    """One restorable backup set: database dump plus files archive."""

    target: str
    created_at: datetime
    db_path: Path
    files_path: Path
    manifest: dict

    @property
    def age_seconds(self) -> float:
        return (datetime.now(UTC) - self.created_at).total_seconds()


class BackupSource(Protocol):
    def latest(self, target: str) -> BackupArtifact:
        """Return the newest complete backup for `target`."""
        ...


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(chunk):
            digest.update(block)
    return digest.hexdigest()


class LocalDirectorySource:
    """Reads a directory tree shaped like::

        <root>/<target>/<timestamp>/manifest.json
        <root>/<target>/<timestamp>/db.sql.gz
        <root>/<target>/<timestamp>/files.tar.gz

    The manifest is written by the backup job and carries a sha256 per artifact.
    Verifying those hashes before restoring is the difference between testing a
    backup and testing a corrupt file that happens to exist.
    """

    def __init__(self, root: str | Path, verify_checksums: bool = True) -> None:
        self.root = Path(root)
        self.verify_checksums = verify_checksums
        if not self.root.is_dir():
            raise BackupError(f"backup root does not exist: {self.root}")

    def latest(self, target: str) -> BackupArtifact:
        target_dir = self.root / target
        if not target_dir.is_dir():
            raise BackupError(f"no backups for target {target!r} under {self.root}")

        candidates = sorted(
            (d for d in target_dir.iterdir() if d.is_dir() and (d / "manifest.json").is_file()),
            key=lambda d: d.name,
            reverse=True,
        )
        if not candidates:
            raise BackupError(f"no backup sets with a manifest for target {target!r}")

        return self._load(target, candidates[0])

    def _load(self, target: str, directory: Path) -> BackupArtifact:
        try:
            manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise BackupError(f"{directory}/manifest.json is not valid JSON: {exc}") from exc

        missing = [key for key in ("created_at", "db", "files") if key not in manifest]
        if missing:
            raise BackupError(f"{directory}/manifest.json missing keys: {missing}")

        db_path = directory / manifest["db"]["name"]
        files_path = directory / manifest["files"]["name"]
        for path in (db_path, files_path):
            if not path.is_file():
                raise BackupError(f"artifact missing: {path}")

        if self.verify_checksums:
            for label, path in (("db", db_path), ("files", files_path)):
                expected = manifest.get(label, {}).get("sha256")
                if not expected:
                    continue
                actual = sha256_file(path)
                if actual != expected:
                    raise BackupError(
                        f"{path.name} checksum mismatch: "
                        f"expected {expected[:12]}…, got {actual[:12]}…"
                    )

        created_at = datetime.fromisoformat(manifest["created_at"])
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)

        return BackupArtifact(
            target=target,
            created_at=created_at,
            db_path=db_path,
            files_path=files_path,
            manifest=manifest,
        )
