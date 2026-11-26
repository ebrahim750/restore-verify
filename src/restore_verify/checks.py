"""Post-restore verification.

A restore that returns zero is not proof; these checks assert the restored
system actually answers. Each check is independent so one failure names itself
instead of collapsing the run into 'restore failed'.
"""

from __future__ import annotations

import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Protocol

from .config import CheckSpec, DatabaseSpec
from .models import CheckResult, Outcome
from .runtime import ContainerHandle


class CheckError(RuntimeError):
    pass


@dataclass
class CheckContext:
    """Everything a check needs to probe the restored target."""

    container: ContainerHandle
    db: DatabaseSpec

    def url_for(self, template: str) -> str:
        """Substitute {port} with the host port the container published."""
        if "{port}" not in template:
            return template
        return template.replace("{port}", str(self.container.published_port(self.db.port)))


class Check(Protocol):
    name: str

    def evaluate(self, ctx: CheckContext) -> CheckResult: ...


class HttpCheck:
    """Asserts a URL answers, optionally with a status and a body substring."""

    def __init__(
        self,
        name: str,
        url: str,
        expect_status: int = 200,
        body_contains: str | None = None,
        timeout_s: float = 10.0,
    ) -> None:
        self.name = name
        self.url = url
        self.expect_status = expect_status
        self.body_contains = body_contains
        self.timeout_s = timeout_s

    def evaluate(self, ctx: CheckContext) -> CheckResult:
        started = time.perf_counter()
        url = ctx.url_for(self.url)
        request = urllib.request.Request(url, headers={"User-Agent": "restore-verify"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                status = response.status
                body = response.read(65536).decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            return CheckResult(
                self.name,
                Outcome.FAIL,
                f"HTTP {exc.code} from {url}",
                time.perf_counter() - started,
            )
        except (urllib.error.URLError, OSError) as exc:
            return CheckResult(
                self.name, Outcome.FAIL, f"unreachable {url}: {exc}", time.perf_counter() - started
            )

        elapsed = time.perf_counter() - started
        if status != self.expect_status:
            return CheckResult(
                self.name, Outcome.FAIL, f"expected {self.expect_status}, got {status}", elapsed
            )
        if self.body_contains and self.body_contains not in body:
            return CheckResult(
                self.name, Outcome.FAIL, f"body missing {self.body_contains!r}", elapsed
            )
        return CheckResult(
            self.name, Outcome.PASS, f"HTTP {status} in {elapsed * 1000:.0f}ms", elapsed
        )


class SqlCheck:
    """Runs a query against the restored database and asserts a row count.

    This is the check that catches a database restored from the wrong dump: the
    container is healthy, the product still fails, because the data is empty.
    """

    def __init__(self, name: str, query: str, min_rows: int = 1, timeout_s: float = 30.0) -> None:
        self.name = name
        self.query = query
        self.min_rows = min_rows
        self.timeout_s = timeout_s

    def evaluate(self, ctx: CheckContext) -> CheckResult:
        started = time.perf_counter()
        if ctx.db.engine == "mysql":
            argv = [
                "sh",
                "-c",
                'exec mysql -N -B -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE" -e "$0"',
                self.query,
            ]
        elif ctx.db.engine == "postgres":
            argv = [
                "sh",
                "-c",
                'exec psql -tA -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "$0"',
                self.query,
            ]
        else:
            return CheckResult(
                self.name,
                Outcome.ERROR,
                f"unsupported engine {ctx.db.engine}",
                time.perf_counter() - started,
            )

        result = ctx.container.exec(argv, timeout=self.timeout_s)
        elapsed = time.perf_counter() - started
        if not result.ok:
            return CheckResult(
                self.name, Outcome.FAIL, f"query failed: {result.stderr.strip()[:200]}", elapsed
            )

        value = result.stdout.strip().splitlines()[0] if result.stdout.strip() else "0"
        try:
            rows = int(float(value))
        except ValueError:
            return CheckResult(self.name, Outcome.FAIL, f"non-numeric result {value!r}", elapsed)

        if rows < self.min_rows:
            return CheckResult(
                self.name, Outcome.FAIL, f"{rows} rows, expected at least {self.min_rows}", elapsed
            )
        return CheckResult(self.name, Outcome.PASS, f"{rows} rows >= {self.min_rows}", elapsed)


class CommandCheck:
    """Asserts an argv exits zero inside the restored container."""

    def __init__(self, name: str, argv: list[str], timeout_s: float = 30.0) -> None:
        self.name = name
        self.argv = argv
        self.timeout_s = timeout_s

    def evaluate(self, ctx: CheckContext) -> CheckResult:
        started = time.perf_counter()
        result = ctx.container.exec(self.argv, timeout=self.timeout_s)
        elapsed = time.perf_counter() - started
        if not result.ok:
            return CheckResult(
                self.name,
                Outcome.FAIL,
                f"exit {result.returncode}: {result.stderr.strip()[:200]}",
                elapsed,
            )
        return CheckResult(self.name, Outcome.PASS, "exit 0", elapsed)


class FileExistsCheck:
    """Asserts a restored file exists and is not empty."""

    def __init__(self, name: str, path: str, timeout_s: float = 20.0) -> None:
        self.name = name
        self.path = path
        self.timeout_s = timeout_s

    def evaluate(self, ctx: CheckContext) -> CheckResult:
        started = time.perf_counter()
        result = ctx.container.exec(["sh", "-c", 'test -s "$0"', self.path], timeout=self.timeout_s)
        elapsed = time.perf_counter() - started
        if not result.ok:
            return CheckResult(self.name, Outcome.FAIL, f"missing or empty: {self.path}", elapsed)
        return CheckResult(self.name, Outcome.PASS, f"{self.path} present", elapsed)


def build_checks(specs: list[CheckSpec]) -> list[Check]:
    """Turn config entries into check objects."""
    built: list[Check] = []
    for index, spec in enumerate(specs):
        label = spec.name or f"{spec.type}-{index}"
        params = spec.params
        if spec.type == "http":
            if "url" not in params:
                raise CheckError(f"check {label}: 'url' is required")
            built.append(
                HttpCheck(
                    name=label,
                    url=params["url"],
                    expect_status=int(params.get("expect_status", 200)),
                    body_contains=params.get("body_contains"),
                    timeout_s=float(params.get("timeout_s", 10)),
                )
            )
        elif spec.type == "sql":
            if "query" not in params:
                raise CheckError(f"check {label}: 'query' is required")
            built.append(
                SqlCheck(
                    name=label,
                    query=params["query"],
                    min_rows=int(params.get("min_rows", 1)),
                    timeout_s=float(params.get("timeout_s", 30)),
                )
            )
        elif spec.type == "command":
            if "argv" not in params:
                raise CheckError(f"check {label}: 'argv' is required")
            built.append(
                CommandCheck(
                    name=label,
                    argv=list(params["argv"]),
                    timeout_s=float(params.get("timeout_s", 30)),
                )
            )
        elif spec.type == "file":
            if "path" not in params:
                raise CheckError(f"check {label}: 'path' is required")
            built.append(
                FileExistsCheck(
                    name=label,
                    path=params["path"],
                    timeout_s=float(params.get("timeout_s", 20)),
                )
            )
        else:
            raise CheckError(f"check {label}: unknown type {spec.type!r}")
    return built
