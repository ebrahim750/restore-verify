from __future__ import annotations

import pytest

from restore_verify.storage import BackupError, LocalDirectorySource


def test_latest_returns_newest_backup(tmp_path, make_backup):
    make_backup(stamp="20260101T030000Z", created_at="2026-01-01T03:00:00+00:00")
    make_backup(stamp="20260201T030000Z", created_at="2026-02-01T03:00:00+00:00")

    artifact = LocalDirectorySource(tmp_path / "backups").latest("site-a")

    assert artifact.created_at.year == 2026
    assert artifact.created_at.month == 2


def test_checksum_mismatch_is_rejected(tmp_path, make_backup):
    make_backup(corrupt=True)

    with pytest.raises(BackupError, match="checksum mismatch"):
        LocalDirectorySource(tmp_path / "backups").latest("site-a")


def test_checksum_verification_can_be_disabled(tmp_path, make_backup):
    make_backup(corrupt=True)

    artifact = LocalDirectorySource(tmp_path / "backups", verify_checksums=False).latest("site-a")

    assert artifact.db_path.exists()


def test_missing_target_is_rejected(tmp_path, make_backup):
    make_backup()

    with pytest.raises(BackupError, match="no backups for target"):
        LocalDirectorySource(tmp_path / "backups").latest("does-not-exist")


def test_missing_artifact_is_rejected(tmp_path, make_backup):
    directory = make_backup()
    (directory / "files.tar.gz").unlink()

    with pytest.raises(BackupError, match="artifact missing"):
        LocalDirectorySource(tmp_path / "backups").latest("site-a")


def test_age_seconds_is_positive(tmp_path, make_backup):
    make_backup(created_at="2020-01-01T00:00:00+00:00")

    artifact = LocalDirectorySource(tmp_path / "backups").latest("site-a")

    assert artifact.age_seconds > 0
