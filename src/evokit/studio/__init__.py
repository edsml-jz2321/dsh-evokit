"""Loopback web interface for operator-configured AutoRun jobs."""

from __future__ import annotations

import os
import re
import secrets
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Any

from ..agents import _decode
from ..storage import canonical, file_lock, safe_name
from ..task_run import _validate_files

if TYPE_CHECKING:
    from ..auto import AutoRun

_ASSETS = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}
_JOB = r"[a-f0-9]{32}"
_MAX_BODY = 2 * 1024 * 1024
_FAILURE = "Job interrupted. Check the latest checkpoint before resuming."


class _Problem(Exception):
    def __init__(self, status: int, message: str) -> None:
        self.status = status
        super().__init__(message)


class _Jobs:
    """Track work in flight. AutoRun owns all persistent workflow state."""

    def __init__(self, root: Path, factory: Callable[[Path], AutoRun]) -> None:
        self.root = root
        self.factory = factory
        self.lock = Lock()
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="studio")
        self.running: dict[str, str] = {}
        self.failed: dict[str, str | None] = {}

    def _directory(self, job: str) -> Path:
        directory = self.root / job
        if (
            not re.fullmatch(_JOB, job)
            or not directory.is_dir()
            or directory.is_symlink()
            or directory.resolve() != directory
        ):
            raise _Problem(404, "Unknown job")
        return directory

    def read(self, job: str, *, detail: bool) -> dict[str, Any]:
        directory = self._directory(job)
        with self.lock:
            goal = self.running.get(job)
            failed_step = self.failed.get(job)
        try:
            status = self.factory(directory).status(detail=detail)
            failed = bool(failed_step and failed_step == status.get("step_id"))
        except Exception:
            # A newly submitted job may still be creating its first checkpoint.
            status = {"goal": goal or "", "phase": "starting" if goal else "blocked", "actions": []}
            failed = not goal
        running = bool(goal or status.get("running"))
        if running:
            status["actions"] = []
        elif failed:
            status["error"] = _FAILURE
        return {**status, "id": job, "running": running, "updated_at": directory.stat().st_mtime}

    def summaries(self) -> list[dict[str, Any]]:
        rows = []
        for directory in self.root.iterdir():
            if not re.fullmatch(_JOB, directory.name):
                continue
            try:
                status = self.read(directory.name, detail=False)
            except _Problem:
                continue
            rows.append({k: status[k] for k in ("id", "goal", "phase", "updated_at")})
        return sorted(rows, key=lambda row: row["updated_at"], reverse=True)

    def _schedule(self, job: str, goal: str, operation: Callable[[], Any]) -> str:
        # Called with the reservation lock held, never run model calls under it.
        def execute() -> None:
            failed = True
            try:
                operation()
                os.utime(self._directory(job))
                failed = False
            finally:
                failed_step = None
                if failed:
                    try:
                        failed_step = self.factory(self._directory(job)).status().get("step_id")
                    except Exception:
                        pass  # An unreadable checkpoint is already reported by read().
                with self.lock:
                    self.running.pop(job)
                    if failed:
                        self.failed[job] = failed_step

        self.running[job] = goal
        self.failed.pop(job, None)
        self.pool.submit(execute)
        return job

    def start(self, body: dict) -> str:
        goal = body.get("goal")
        inputs = body.get("inputs", {})
        if (
            body.keys() - {"goal", "inputs"}
            or not isinstance(goal, str)
            or not goal.strip()
            or "\0" in goal
            or len(goal) > 8192
        ):
            raise _Problem(400, "Expected a goal of 1–8192 characters and optional text inputs")
        try:
            _validate_files(inputs)
        except ValueError:
            message = "Use up to 64 public UTF-8 text files totaling at most 1 MiB"
            raise _Problem(400, message) from None
        with self.lock:
            job = secrets.token_hex(16)
            directory = self.root / job
            directory.mkdir(mode=0o700)
            return self._schedule(
                job, goal, lambda: self.factory(directory).run(goal, inputs=inputs)
            )

    def act(self, job: str, action: str, body: dict) -> str:
        step = body.get("step_id")
        feedback = body.get("feedback", "")
        if (
            body.keys() - {"step_id", "feedback"}
            or not isinstance(step, str)
            or not isinstance(feedback, str)
            or len(feedback) > 4096
            or "\0" in feedback
        ):
            raise _Problem(400, "Expected a step_id and optional feedback up to 4096 characters")
        try:
            safe_name(step)
        except ValueError:
            raise _Problem(400, "Invalid step_id") from None
        with self.lock:
            if job in self.running:
                raise _Problem(409, "Job already running")
            run = self.factory(self._directory(job))
            try:
                current = run.status()
            except ValueError:
                raise _Problem(409, "The job has no usable checkpoint") from None
            if step != current.get("step_id") or action not in current.get("actions", []):
                raise _Problem(409, "Refresh the job to see its current actions")
            if action == "resume":
                return self._schedule(job, current["goal"], run.resume)
            passed = action == "accept"
            reason = feedback.strip() or ("Accepted in Studio" if passed else "Rejected in Studio")
            return self._schedule(
                job, current["goal"], lambda: run.decide(step, passed=passed, feedback=reason)
            )


class _Handler(BaseHTTPRequestHandler):
    server: _Studio
    timeout = 10

    def log_message(self, format: str, *args: Any) -> None:
        """Keep request targets and user data out of terminal logs."""

    def _send(self, status: int, content: bytes, kind: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
            "object-src 'none'; form-action 'none'",
        )
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def send_error(self, code: int, message=None, explain=None) -> None:
        """Hide parser diagnostics and client-supplied request text."""
        self._send(code, canonical({"error": "Invalid HTTP request"}))

    def _authorize(self) -> None:
        host = self.server.host
        origin = self.headers.get_all("Origin", [])
        if self.headers.get_all("Host") != [host] or (
            (origin or self.command == "POST") and origin != [f"http://{host}"]
        ):
            raise _Problem(403, "Invalid Studio origin")
        if self.command == "GET" and self.path in _ASSETS:
            return
        tokens = self.headers.get_all("X-EvoKit-Token", [])
        if (
            self.headers.get_all("X-EvoKit") != ["studio"]
            or len(tokens) != 1
            or not secrets.compare_digest(tokens[0].encode(), self.server.token.encode())
        ):
            raise _Problem(403, "Open the session URL printed by EvoKit")

    def _body(self) -> dict[str, Any]:
        if (
            len(self.headers.get_all("Content-Type", [])) != 1
            or self.headers.get_content_type() != "application/json"
            or "Transfer-Encoding" in self.headers
            or "Content-Encoding" in self.headers
        ):
            raise _Problem(415, "Expected UTF-8 application/json")
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not re.fullmatch("[0-9]{1,10}", lengths[0]):
            raise _Problem(400, "Expected a single Content-Length")
        size = int(lengths[0])
        if size > _MAX_BODY:
            raise _Problem(413, "Request exceeds 2 MiB")
        try:
            payload = self.rfile.read(size)
            if len(payload) != size:
                raise ValueError
            return _decode(payload.decode("utf-8"))
        except (ValueError, TimeoutError):
            raise _Problem(400, "Expected one UTF-8 JSON object") from None

    def _route(self) -> tuple[int, dict]:
        jobs = self.server.jobs
        if self.path == "/api/jobs":
            if self.command == "GET":
                return 200, {"jobs": jobs.summaries()}
            return 202, {"id": jobs.start(self._body())}
        if self.command == "GET":
            match = re.fullmatch(rf"/api/jobs/({_JOB})", self.path)
            if match:
                return 200, jobs.read(match[1], detail=True)
        else:
            match = re.fullmatch(rf"/api/jobs/({_JOB})/(resume|accept|reject)", self.path)
            if match:
                return 202, {"id": jobs.act(match[1], match[2], self._body())}
        raise _Problem(404, "Unknown Studio endpoint")

    def do_GET(self) -> None:
        """Serve bundled assets and authenticated job operations."""
        try:
            self._authorize()
            if self.command == "GET" and self.path in _ASSETS:
                name, kind = _ASSETS[self.path]
                content = files(__package__).joinpath(name).read_bytes()
                self._send(200, content, kind)
                return
            code, response = self._route()
            content = canonical(response)
        except _Problem as exc:
            code, content = exc.status, canonical({"error": str(exc)})
        except Exception:
            code, content = 500, canonical({"error": "Unable to access this job"})
        self._send(code, content)

    do_POST = do_GET


class _Studio(ThreadingHTTPServer):
    # Drain accepted requests before releasing the private root lock.
    daemon_threads = False

    def __init__(self, root: Path, factory: Callable[[Path], AutoRun], port: int = 0) -> None:
        super().__init__(("127.0.0.1", port), _Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.token = secrets.token_urlsafe(32)
        self.jobs = _Jobs(root, factory)

    def server_close(self) -> None:
        """Finish accepted work before releasing the Studio directory."""
        super().server_close()
        if hasattr(self, "jobs"):
            self.jobs.pool.shutdown()


@contextmanager
def _studio(root: Path, factory: Callable[[Path], AutoRun], port: int = 0) -> Iterator[_Studio]:
    root = root.resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = root.stat()
    if os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError("Choose a private Studio directory owned by you with mode 0700")
    with file_lock(root / "studio.lock", timeout=0), _Studio(root, factory, port) as server:
        yield server


def serve(root: Path, factory: Callable[[Path], AutoRun], *, port: int = 0) -> None:
    """Serve Studio on loopback and print a private URL valid for this session.

    Args:
        root: Private local directory dedicated to Studio jobs.
        factory: Build an AutoRun for a server-selected directory. The host
            owns all worker, judge and execution settings.
        port: Local TCP port. Zero requests a free port.

    Raises:
        ValueError: The directory is shared or another Studio owns its lock.
        OSError: Binding the server or opening the directory failed.
    """
    with _studio(root, factory, port) as server:
        print(f"http://{server.host}/#token={server.token}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
