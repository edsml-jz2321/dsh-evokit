"""Bounded execution of operator-selected commands in disposable working directories."""

from __future__ import annotations

import math
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from typing import BinaryIO

from .storage import public_path

_STREAM_LIMIT = 4 * 1024 * 1024
# The script is constant. All command arguments remain positional, including
# whitespace and metacharacters. The input mount itself stays read-only.
_STAGE = ["-ec", 'cp -R /input/. /work/ && exec "$@"', "evokit"]


def _materialize(work: Path, files: dict[str, str]) -> None:
    work.mkdir()
    for name, text in files.items():
        if not isinstance(name, str) or not isinstance(text, str):
            raise ValueError("Expected relative file names and text content")
        path = work / public_path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(text.encode("utf-8"))
        # The enclosing TemporaryDirectory stays private. A container user may
        # need access to the explicitly mounted subtree under a different uid.
        path.chmod(0o644)
    for directory, _, _ in os.walk(work):
        Path(directory).chmod(0o755)


def _launcher(argv: list[str], sandbox: str) -> str:
    if (
        not isinstance(argv, list)
        or not argv
        or not all(isinstance(arg, str) and "\0" not in arg for arg in argv)
        or not argv[0].strip()
        or argv[0].startswith("-")
    ):
        raise ValueError("Expected an executable and literal arguments")
    if sandbox == "trusted":
        name = argv[0]
    elif sandbox == "bwrap":
        name = "bwrap"
    elif isinstance(sandbox, str) and sandbox.startswith("docker:"):
        image = sandbox.removeprefix("docker:")
        if not re.fullmatch(
            r"(?:[a-z0-9.-]+:[0-9]+/)?"
            r"[a-z0-9]+(?:(?:[./_]|__|-+)[a-z0-9]+)*"
            r"(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?"
            r"(?:@sha256:[0-9a-f]{64})?",
            image,
        ):
            raise ValueError("Expected docker:<local image>")
        host = os.environ.get("DOCKER_HOST")
        if host and not host.startswith(("unix://", "npipe://")):
            raise ValueError("Docker sandbox requires a local daemon")
        name = "docker"
    else:
        raise ValueError("Unknown execution sandbox")
    executable = shutil.which(name)
    if not executable:
        if sandbox == "trusted":
            raise ValueError("Trusted executable is unavailable on the host PATH")
        raise ValueError(f"Requested sandbox requires {name} on PATH")
    return str(Path(executable).absolute())


def validate_command(argv: list[str], sandbox: str) -> None:
    """Check a command definition and the host launcher without running anything.

    Args:
        argv: Executable and literal arguments chosen by the operator.
        sandbox: Explicit trusted, bwrap or docker:<image> mode.

    Returns:
        None. Runtime permissions, image availability and in-sandbox executable
        discovery are checked when the command starts.

    Raises:
        ValueError: Invalid syntax, unsupported mode or absent host launcher.
    """
    _launcher(argv, sandbox)


def _docker_args(image: str, work: Path, name: str, argv: list[str]) -> list[str]:
    if any(ch in str(work) for ch in ',"\r\n'):
        raise ValueError("Docker requires a simple temporary directory path")
    return [
        "run",
        "--rm",
        "--pull=never",
        "--interactive",
        f"--name={name}",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user=65534:65534",
        "--pids-limit=64",
        "--cpus=1",
        "--memory=512m",
        "--memory-swap=512m",
        "--log-driver=none",
        "--no-healthcheck",
        "--env=HOME=/tmp",
        "--workdir=/work",
        "--tmpfs=/tmp:rw,noexec,nodev,nosuid,size=64m,mode=1777",
        "--tmpfs=/work:rw,nodev,nosuid,size=64m,mode=1777",
        f"--mount=type=bind,src={work},dst=/input,readonly",
        "--entrypoint=/bin/sh",
        image,
        *_STAGE,
        *argv,
    ]


def _bubblewrap_args(work: Path, argv: list[str]) -> list[str]:
    command = [
        "--unshare-all",
        "--unshare-user",
        "--uid",
        "65534",
        "--gid",
        "65534",
        "--die-with-parent",
        "--new-session",
        "--cap-drop",
        "ALL",
    ]
    for path in ("/usr/bin", "/usr/lib", "/usr/lib64", "/bin", "/lib", "/lib64"):
        if Path(path).is_dir():
            command.extend(["--ro-bind", path, path])
    return [
        *command,
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--tmpfs",
        "/work",
        "--ro-bind",
        str(work),
        "/input",
        "--chdir",
        "/work",
        "--",
        "/bin/sh",
        *_STAGE,
        *argv,
    ]


def _stop(process: subprocess.Popen[bytes]) -> None:
    if process.returncode is not None:
        return  # Already reaped. Never signal a recycled process id.
    if os.name == "nt":
        if process.poll() is None:
            try:
                executable = Path(os.environ["SystemRoot"]) / "System32" / "taskkill.exe"
                subprocess.run(
                    [str(executable), "/T", "/F", "/PID", str(process.pid)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
            except (OSError, subprocess.TimeoutExpired):
                process.kill()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass  # The session has already exited.
    if process.poll() is None:
        process.kill()
    process.wait()


def _collect(process: subprocess.Popen[bytes], timeout: float) -> bytes:
    # Drain both pipes concurrently. communicate() would buffer unbounded data.
    done: Queue[tuple[str, bytes | None]] = Queue()

    def read(key: str, stream: BinaryIO) -> None:
        try:
            with stream:
                done.put((key, stream.read(_STREAM_LIMIT + 1)))
        except OSError:
            done.put((key, None))

    deadline = time.monotonic() + timeout
    for key, stream in (("stdout", process.stdout), ("stderr", process.stderr)):
        Thread(target=read, args=(key, stream), daemon=True).start()
    stdout = b""
    try:
        for _ in range(2):
            key, data = done.get(timeout=max(0, deadline - time.monotonic()))
            if data is None:
                raise RuntimeError("Failed to read command output")
            if len(data) > _STREAM_LIMIT:
                raise RuntimeError(f"Command exceeded the {key} limit")
            if key == "stdout":
                stdout = data
        code = process.wait(timeout=max(0, deadline - time.monotonic()))
    except (Empty, subprocess.TimeoutExpired):
        raise TimeoutError("Command exceeded the wall-clock timeout") from None
    if code:
        raise RuntimeError(f"Command exited with status {code}")
    return stdout


def run_process(
    argv: list[str],
    *,
    stdin: str,
    files: dict[str, str],
    timeout: float,
    sandbox: str,
    env: dict[str, str] | None = None,
) -> str:
    """Run one trusted command definition on an explicit UTF-8 input projection.

    Args:
        argv: Executable and literal arguments chosen by the operator.
        stdin: Input text, separate from the argument vector.
        files: Relative paths and initial text for this call only.
        timeout: Positive wall-clock limit in seconds.
        sandbox: Explicitly choose trusted host execution, bwrap or docker:<image>.
        env: Operator-provided overrides for trusted host execution only.

    Returns:
        str: Successful stdout. Working directory changes are discarded.

    Raises:
        ValueError: Invalid inputs or absent isolation runtime.
        TimeoutError: The subprocess missed its deadline.
        RuntimeError: Execution, output validation or cleanup failed.
    """
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Expected a positive finite command timeout")
    if not isinstance(sandbox, str) or not isinstance(files, dict) or not isinstance(stdin, str):
        raise ValueError("Expected a sandbox name, file mapping and input text")
    if sandbox != "trusted" and env:
        raise ValueError("Environment overrides require trusted execution")
    launcher = _launcher(argv, sandbox)
    with tempfile.TemporaryDirectory(prefix="evokit-exec-") as temporary:
        root = Path(temporary).resolve()
        work = root / "work"
        home = root / "home"
        home.mkdir()
        _materialize(work, files)
        child_env = {
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": str(home),
            "USERPROFILE": str(home),
            "LANG": "C.UTF-8",
        }
        if os.name == "nt":
            child_env["SystemRoot"] = os.environ["SystemRoot"]
            child_env["PYTHONUTF8"] = "1"
        name = None
        if sandbox == "trusted":
            command = [launcher, *argv[1:]]
            child_env.update(env or {})
        elif sandbox == "bwrap":
            command = [launcher, *_bubblewrap_args(work, argv)]
            child_env = {"PATH": "/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8"}
        else:
            name = "evokit-" + uuid.uuid4().hex
            args = _docker_args(sandbox.removeprefix("docker:"), work, name, argv)
            command = [launcher, *args]
            child_env["DOCKER_CONFIG"] = str(home)
            host = os.environ.get("DOCKER_HOST")
            if host:
                child_env["DOCKER_HOST"] = host
        request_path = root / "request"
        request_path.write_bytes(stdin.encode("utf-8"))
        with request_path.open("rb") as request:
            try:
                process = subprocess.Popen(
                    command,
                    cwd=work,
                    env=child_env,
                    stdin=request,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    start_new_session=os.name != "nt",
                )
            except OSError:
                raise RuntimeError("Unable to start the requested command") from None
            try:
                output = _collect(process, timeout)
            except BaseException:
                _stop(process)
                if name:
                    # The daemon owns the container even if its CLI has died.
                    subprocess.run(
                        [command[0], "rm", "--force", name],
                        env=child_env,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=10,
                    )
                raise
            try:
                return output.decode("utf-8")
            except UnicodeDecodeError:
                raise RuntimeError("Command stdout must be valid UTF-8") from None
