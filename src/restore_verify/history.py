"""Durable drill history.

A single successful restore proves little. The value is the trend: did this
week's backup restore, and is RTO creeping up as the dataset grows?
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from .models import Outcome, RestoreResult

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target TEXT NOT NULL,
    outcome TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    rto_s REAL,
    rpo_s REAL,
    backup_created_at TEXT,
    error TEXT,
    checks TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_target_started ON runs(target, started_at DESC);
"""


@dataclass
class RunRow:
    target: str
    outcome: str
    started_at: str
    rto_s: float | None
    rpo_s: float | None
    error: str

    @property
    def ok(self) -> bool:
        return self.outcome == Outcome.PASS.value


class HistoryStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def record(self, result: RestoreResult) -> None:
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO runs
                   (target, outcome, started_at, finished_at, rto_s, rpo_s,
                    backup_created_at, error, checks)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    result.target,
                    result.outcome.value,
                    result.started_at.isoformat(),
                    result.finished_at.isoformat() if result.finished_at else None,
                    result.rto_s,
                    result.rpo_s,
                    result.backup_created_at.isoformat() if result.backup_created_at else None,
                    result.error,
                    json.dumps([c.__dict__ for c in result.checks]),
                ),
            )

    def recent(self, target: str | None = None, limit: int = 20) -> list[RunRow]:
        query = "SELECT * FROM runs"
        params: list = []
        if target:
            query += " WHERE target = ?"
            params.append(target)
        query += " ORDER BY started_at DESC LIMIT ?"
        params.append(limit)

        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [
            RunRow(
                target=row["target"],
                outcome=row["outcome"],
                started_at=row["started_at"],
                rto_s=row["rto_s"],
                rpo_s=row["rpo_s"],
                error=row["error"] or "",
            )
            for row in rows
        ]

    def success_rate(self, target: str, limit: int = 12) -> float | None:
        rows = self.recent(target, limit)
        if not rows:
            return None
        return sum(1 for r in rows if r.ok) / len(rows)
