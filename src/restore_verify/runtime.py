"""Ephemeral restore targets.

The runtime is deliberately abstracted to a protocol: the orchestrator does not
know whether a target is a Docker container, a throwaway VM or a scratch
instance. That keeps the restore logic testable without a daemon.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from typing import Protocol


class RuntimeError_(RuntimeError):
    """Raised when a container cannot be started, reached or torn down."""


@dataclass
class ExecResult:
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


class ContainerHandle(Protocol):
    """A live, disposable target."""

    id: str

    def published_port(self, internal: int) -> int: ...

    def exec(self, argv: list[str], timeout: float, stdin: bytes | None = None) -> ExecResult: ...

    def logs(self, tail: int = 50) -> str: ...

    def stop(self, timeout: float = 30.0) -> None: ...


class RestoreRuntime(Protocol):
    def start(
        self,
        image: str,
        name: str,
        environment: dict[str, str],
        ports: dict[int, int] | None = None,
    ) -> ContainerHandle: ...


class DockerRuntime:
    """Starts containers through the docker CLI.

    The CLI is used rather than the SDK on purpose: it is one less dependency,
    and `docker run` semantics are easy to verify in a shell when something goes
    wrong at 3am.
    """

    def __init__(self, docker_bin: str = "docker", timeout: float = 120.0) -> None:
        self.docker_bin = docker_bin
        self.timeout = timeout
        if shutil.which(docker_bin) is None:
            raise RuntimeError_(f"{docker_bin!r} not found on PATH")

    def _run(
        self, argv: list[str], timeout: float | None = None, stdin: bytes | None = None
    ) -> ExecResult:
        try:
            proc = subprocess.run(
                argv,
                input=stdin,
                capture_output=True,
                timeout=timeout or self.timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError_(
                f"command timed out after {timeout or self.timeout}s: {' '.join(argv)}"
            ) from exc
        return ExecResult(
            returncode=proc.returncode,
            stdout=proc.stdout.decode("utf-8", "replace"),
            stderr=proc.stderr.decode("utf-8", "replace"),
        )

    def start(
        self,
        image: str,
        name: str,
        environment: dict[str, str],
        ports: dict[int, int] | None = None,
    ) -> ContainerHandle:
        self._run([self.docker_bin, "rm", "-f", name], timeout=30)

        argv = [self.docker_bin, "run", "-d", "--name", name]
        for key, value in environment.items():
            argv += ["-e", f"{key}={value}"]
        # Bind published ports to loopback only: a restore target must never be
        # reachable from the network.
        for internal in ports or {}:
            argv += ["-p", f"127.0.0.1::{internal}"]
        argv.append(image)

        result = self._run(argv)
        if not result.ok:
            raise RuntimeError_(f"docker run failed for {image}: {result.stderr.strip()[:300]}")
        return DockerContainer(handle_id=result.stdout.strip(), name=name, runtime=self)


class DockerContainer:
    """Handle to a running container."""

    def __init__(self, handle_id: str, name: str, runtime: DockerRuntime) -> None:
        self.id = handle_id
        self.name = name
        self._runtime = runtime

    def published_port(self, internal: int) -> int:
        result = self._runtime._run(
            [self._runtime.docker_bin, "port", self.name, f"{internal}/tcp"]
        )
        if not result.ok or not result.stdout.strip():
            raise RuntimeError_(f"port {internal} is not published on {self.name}")
        return int(result.stdout.strip().splitlines()[0].rsplit(":", 1)[1])

    def exec(self, argv: list[str], timeout: float, stdin: bytes | None = None) -> ExecResult:
        return self._runtime._run(
            [self._runtime.docker_bin, "exec", "-i", self.name, *argv],
            timeout=timeout,
            stdin=stdin,
        )

    def logs(self, tail: int = 50) -> str:
        result = self._runtime._run(
            [self._runtime.docker_bin, "logs", "--tail", str(tail), self.name], timeout=30
        )
        return (result.stdout + result.stderr).strip()

    def stop(self, timeout: float = 30.0) -> None:
        # -f so a wedged container cannot leak and consume the host's disk.
        self._runtime._run([self._runtime.docker_bin, "rm", "-f", self.name], timeout=timeout)
