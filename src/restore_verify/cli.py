"""Command line interface."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .config import ConfigError, load_config
from .history import HistoryStore
from .models import Outcome
from .report import console_summary, history_markdown, to_markdown
from .restore import run_drill
from .runtime import DockerRuntime, RuntimeError_
from .storage import BackupError, LocalDirectorySource


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rv",
        description="Prove backups are restorable: restore drills with RTO/RPO reporting.",
    )
    parser.add_argument("--version", action="version", version=f"restore-verify {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="run restore drills")
    run.add_argument("--config", required=True, help="path to the drill config")
    run.add_argument("--target", action="append", help="only drill this target (repeatable)")
    run.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    run.add_argument(
        "--no-history", action="store_true", help="do not write to the history database"
    )

    hist = sub.add_parser("history", help="show past drill results")
    hist.add_argument(
        "--config", required=True, help="path to the drill config (for the history path)"
    )
    hist.add_argument("--target", help="filter by target")
    hist.add_argument("--limit", type=int, default=20)

    return parser


def _run(args: argparse.Namespace) -> int:
    try:
        spec = load_config(args.config)
    except (OSError, ConfigError) as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2

    selected = spec.targets
    if args.target:
        wanted = set(args.target)
        unknown = wanted - {t.name for t in spec.targets}
        if unknown:
            print(f"unknown target(s): {', '.join(sorted(unknown))}", file=sys.stderr)
            return 2
        selected = [t for t in spec.targets if t.name in wanted]

    try:
        source = LocalDirectorySource(spec.backup_root, verify_checksums=spec.verify_checksums)
        runtime = DockerRuntime()
    except (BackupError, RuntimeError_) as exc:
        print(f"setup error: {exc}", file=sys.stderr)
        return 2

    store = None if args.no_history else HistoryStore(spec.history_path)

    results = []
    for target in selected:
        result = run_drill(target, source, runtime)
        results.append(result)
        if store is not None:
            store.record(result)

    if args.json:
        print(
            json.dumps(
                [
                    r.__dict__
                    | {
                        "started_at": r.started_at.isoformat(),
                        "finished_at": r.finished_at.isoformat() if r.finished_at else None,
                        "backup_created_at": r.backup_created_at.isoformat()
                        if r.backup_created_at
                        else None,
                        "outcome": r.outcome.value,
                        "checks": [c.__dict__ | {"outcome": c.outcome.value} for c in r.checks],
                    }
                    for r in results
                ],
                indent=2,
            )
        )
    else:
        for result in results:
            print(console_summary(result))
        print()
        for result in results:
            print(to_markdown(result))
            print()

    # Non-zero exit for CI: a failed drill must fail the pipeline.
    return 0 if all(r.outcome is Outcome.PASS for r in results) else 1


def _history(args: argparse.Namespace) -> int:
    try:
        spec = load_config(args.config)
    except (OSError, ConfigError) as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2

    if not Path(spec.history_path).exists():
        print("no history yet — run a drill first", file=sys.stderr)
        return 1

    store = HistoryStore(spec.history_path)
    rows = store.recent(args.target, args.limit)
    print(history_markdown(rows, args.target))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "run":
        return _run(args)
    return _history(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
