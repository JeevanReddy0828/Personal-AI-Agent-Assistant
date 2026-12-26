"""A sealed place to run code this app wrote: a container with no network, none of the laptop's files and
no keys, thrown away after each run.

A separate folder isolates files, not execution, so a generated patch is never run anywhere else: when the
container is not there, `ready` says why and the caller refuses. There is no fallback, and Docker is never
started and the image never downloaded from here; both are the owner's to do.

What goes in is a tar on standard input, unpacked into memory. What comes out is text. Nothing is mounted.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
import uuid
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from laptop_agent.cancellation import check_cancelled
from laptop_agent.failures import record_failure

# The official python:3.13-slim for amd64 as of 2026-12-23, by digest, so the name cannot be moved under it.
IMAGE = "python@sha256:493c6c74ffc9a9c235ac232846b1fef2820e08dcdf3ac3218b31a9ca074ff66d"
KEPT_OUTPUT = 400_000
_DESKTOP = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Docker/Docker/resources/bin/docker.exe"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

SEALED = (
    "--pull=never",
    "--network=none",
    "--read-only",
    "--cap-drop=ALL",
    "--security-opt=no-new-privileges",
    "--user=65534:65534",
    "--pids-limit=512",
    "--memory=3g",
    "--memory-swap=3g",
    "--cpus=4",
    "--tmpfs=/work:rw,nosuid,nodev,size=512m,mode=1777",
    "--tmpfs=/tmp:rw,nosuid,nodev,size=512m,mode=1777",
    "--workdir=/work",
    "--env=HOME=/tmp",
    "--env=PYTHONDONTWRITEBYTECODE=1",
    # Docker copies the laptop's proxy settings, which can hold a password, into every container unless named here.
    *(f"--env={name}=" for name in ("HTTP_PROXY", "HTTPS_PROXY", "FTP_PROXY", "ALL_PROXY", "NO_PROXY")),
    *(f"--env={name}=" for name in ("http_proxy", "https_proxy", "ftp_proxy", "all_proxy", "no_proxy")),
)


@dataclass(frozen=True)
class Outcome:
    code: int
    output: str
    timed_out: bool = False


class DockerSandbox:
    def __init__(self, docker: str | None = None) -> None:
        self._docker = docker or shutil.which("docker") or str(_DESKTOP)

    @staticmethod
    def _env() -> dict[str, str]:
        # Only the engine on this laptop: DOCKER_HOST can point the same command at another machine.
        return {key: value for key, value in os.environ.items() if key not in {"DOCKER_HOST", "DOCKER_CONTEXT"}}

    def _ask(self, *words: str) -> tuple[int, str]:
        try:
            done = subprocess.run(
                [self._docker, *words],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                stdin=subprocess.DEVNULL,
                env=self._env(),
                creationflags=_NO_WINDOW,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            record_failure("sandbox/docker", exc, what=words[0])
            return -1, type(exc).__name__
        return done.returncode, (done.stdout + done.stderr).strip()

    def ready(self) -> str:
        """ "" when a sealed run can start, else what the owner has to do first."""
        code, said = self._ask("version", "--format", "{{.Server.Os}}")
        if code == -1 and said == "FileNotFoundError":
            return "I test a patch in a sealed Docker container, and Docker isn't installed."
        if code != 0:
            return "I test a patch in a sealed Docker container, and Docker isn't running. Start Docker Desktop first."
        if said.splitlines()[0].strip() != "linux":
            return "I test a patch in a sealed Linux container, and Docker is set to Windows containers."
        if self._ask("image", "inspect", "--format", "{{.Id}}", IMAGE)[0] != 0:
            return f"The sealed container needs one download first (43 MB, from Docker Hub): `docker pull {IMAGE}`"
        return ""

    def run(self, files: bytes, command: Sequence[str], timeout: float) -> Outcome:
        """`command` over the unpacked tar `files`. Stop and the time limit both end the container itself:
        ending only the `docker` command would leave the code running."""
        name = f"jarvis-sealed-{uuid.uuid4().hex[:12]}"
        # The inner limit ends the run even if this app is closed while it goes.
        inside = 'tar -xf - && exec timeout -s KILL "$0" "$@"'
        words = [self._docker, "run", "--rm", "--interactive", f"--name={name}", *SEALED, IMAGE]
        words += ["sh", "-c", inside, str(int(timeout) + 5), *command]
        kept: deque[bytes] = deque()
        process = subprocess.Popen(
            words,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=self._env(),
            creationflags=_NO_WINDOW,
        )

        def feed() -> None:
            assert process.stdin is not None
            try:
                process.stdin.write(files)
                process.stdin.close()
            except OSError as exc:  # the container ended before it had read everything; its exit code says so
                record_failure("sandbox/feed", exc)

        def read() -> None:
            assert process.stdout is not None
            size = 0
            while chunk := process.stdout.read1(65536):  # type: ignore[attr-defined]
                kept.append(chunk)
                size += len(chunk)
                while size - len(kept[0]) >= KEPT_OUTPUT:  # the end is what says how it went
                    size -= len(kept.popleft())

        threads = [threading.Thread(target=work, daemon=True, name="sandbox-io") for work in (feed, read)]
        deadline, timed_out = time.monotonic() + timeout, False
        try:
            for thread in threads:
                thread.start()
            while process.poll() is None:
                check_cancelled()
                if time.monotonic() > deadline:
                    timed_out = True
                    break
                time.sleep(0.2)
        finally:
            if process.poll() is None:
                self._ask("kill", name)
                self._ask("rm", "--force", name)
                try:
                    process.wait(20)
                except subprocess.TimeoutExpired as exc:
                    record_failure("sandbox/stop", exc)
                    process.kill()
            for thread in threads:
                thread.join(10)
            for pipe in (process.stdin, process.stdout):
                try:
                    if pipe is not None:
                        pipe.close()
                except OSError as exc:
                    record_failure("sandbox/close", exc)
        output = b"".join(list(kept)).decode("utf-8", errors="replace")[-KEPT_OUTPUT:]
        return Outcome(-1 if timed_out else int(process.returncode or 0), output, timed_out)
