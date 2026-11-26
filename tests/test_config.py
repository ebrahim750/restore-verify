from __future__ import annotations

import pytest

from restore_verify.config import ConfigError, load_config

VALID = """
backup_root: ./backups
targets:
  - name: site-a
    db:
      engine: mysql
      environment:
        MYSQL_ROOT_PASSWORD: secret
        MYSQL_DATABASE: app
    checks:
      - type: http
        url: "http://127.0.0.1:{port}/healthz"
"""


def _write(tmp_path, text):
    path = tmp_path / "drill.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_loads_valid_config(tmp_path):
    spec = load_config(_write(tmp_path, VALID))

    assert spec.backup_root == "./backups"
    assert len(spec.targets) == 1
    assert spec.targets[0].db.engine == "mysql"
    assert spec.targets[0].checks[0].type == "http"


def test_missing_targets_is_rejected(tmp_path):
    with pytest.raises(ConfigError, match="targets"):
        load_config(_write(tmp_path, "backup_root: ./b\n"))


def test_duplicate_target_names_are_rejected(tmp_path):
    text = (
        VALID
        + """
  - name: site-a
    db:
      engine: mysql
      environment:
        MYSQL_ROOT_PASSWORD: secret
    checks:
      - type: file
        path: /tmp/x
"""
    )
    with pytest.raises(ConfigError, match="duplicate target"):
        load_config(_write(tmp_path, text))


def test_mysql_target_requires_root_password(tmp_path):
    text = """
backup_root: ./b
targets:
  - name: s
    db:
      engine: mysql
      environment:
        MYSQL_DATABASE: app
    checks:
      - type: file
        path: /tmp/x
"""
    with pytest.raises(ConfigError, match="MYSQL_ROOT_PASSWORD"):
        load_config(_write(tmp_path, text))


def test_target_without_checks_is_rejected(tmp_path):
    text = """
backup_root: ./b
targets:
  - name: s
    db:
      engine: mysql
      environment:
        MYSQL_ROOT_PASSWORD: secret
    checks: []
"""
    with pytest.raises(ConfigError, match="at least one check"):
        load_config(_write(tmp_path, text))


def test_unknown_target_lookup_raises(tmp_path):
    spec = load_config(_write(tmp_path, VALID))
    with pytest.raises(ConfigError, match="unknown target"):
        spec.target("nope")
