"""Configuration parsing and validation."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml


class ConfigError(ValueError):
    """Raised for invalid configuration."""


@dataclass(frozen=True)
class DatabaseSpec:
    """How to bring a database back up inside the restore target."""

    engine: str = "mysql"
    image: str = "mysql:8.4"
    environment: dict[str, str] = field(default_factory=dict)
    port: int = 3306
    ready_timeout_s: float = 120.0

    def default_restore_argv(self) -> list[str]:
        if self.engine == "mysql":
            return ["sh", "-c", 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"']
        if self.engine == "postgres":
            return [
                "sh",
                "-c",
                'exec psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"',
            ]
        raise ConfigError(f"unsupported database engine: {self.engine}")


@dataclass(frozen=True)
class FilesSpec:
    """Where the file archive should be unpacked inside the target."""

    extract_to: str = "/var/www/html"


@dataclass(frozen=True)
class CheckSpec:
    type: str
    name: str = ""
    params: dict = field(default_factory=dict)

    def label(self) -> str:
        return self.name or f"{self.type}:{self.params.get('path') or self.params.get('url') or ''}"


@dataclass(frozen=True)
class TargetSpec:
    name: str
    db: DatabaseSpec
    files: FilesSpec
    checks: list[CheckSpec]
    health_timeout_s: float = 180.0
    poll_interval_s: float = 2.0


@dataclass(frozen=True)
class RunSpec:
    targets: list[TargetSpec]
    backup_root: str
    verify_checksums: bool = True
    history_path: str = "restore-history.db"

    def target(self, name: str) -> TargetSpec:
        for spec in self.targets:
            if spec.name == name:
                return spec
        raise ConfigError(f"unknown target: {name}")


def _require(mapping: dict, key: str, where: str):
    if key not in mapping:
        raise ConfigError(f"{where}: missing required key {key!r}")
    return mapping[key]


def load_config(path: str | Path) -> RunSpec:
    raw_path = Path(path)
    try:
        raw = yaml.safe_load(raw_path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"{raw_path}: invalid YAML: {exc}") from exc

    targets_raw = raw.get("targets")
    if not isinstance(targets_raw, list) or not targets_raw:
        raise ConfigError(f"{raw_path}: 'targets' must be a non-empty list")

    targets: list[TargetSpec] = []
    seen: set[str] = set()
    for index, entry in enumerate(targets_raw):
        where = f"{raw_path}: targets[{index}]"
        name = _require(entry, "name", where)
        if name in seen:
            raise ConfigError(f"{where}: duplicate target name {name!r}")
        seen.add(name)

        db_raw = _require(entry, "db", where)
        db = DatabaseSpec(
            engine=db_raw.get("engine", "mysql"),
            image=db_raw.get("image", "mysql:8.4"),
            environment={str(k): str(v) for k, v in (db_raw.get("environment") or {}).items()},
            port=int(db_raw.get("port", 3306)),
            ready_timeout_s=float(db_raw.get("ready_timeout_s", 120)),
        )
        if db.engine == "mysql" and "MYSQL_ROOT_PASSWORD" not in db.environment:
            raise ConfigError(
                f"{where}: mysql target requires MYSQL_ROOT_PASSWORD in db.environment"
            )

        files = FilesSpec(extract_to=(entry.get("files") or {}).get("extract_to", "/var/www/html"))

        checks_raw = entry.get("checks") or []
        if not checks_raw:
            raise ConfigError(
                f"{where}: at least one check is required — an unverified restore is not a drill"
            )
        checks = [
            CheckSpec(
                type=_require(c, "type", f"{where}.checks[{i}]"),
                name=c.get("name", ""),
                params={k: v for k, v in c.items() if k not in ("type", "name")},
            )
            for i, c in enumerate(checks_raw)
        ]

        targets.append(
            TargetSpec(
                name=name,
                db=db,
                files=files,
                checks=checks,
                health_timeout_s=float(entry.get("health_timeout_s", 180)),
                poll_interval_s=float(entry.get("poll_interval_s", 2)),
            )
        )

    return RunSpec(
        targets=targets,
        backup_root=str(_require(raw, "backup_root", str(raw_path))),
        verify_checksums=bool(raw.get("verify_checksums", True)),
        history_path=str(raw.get("history_path", "restore-history.db")),
    )
