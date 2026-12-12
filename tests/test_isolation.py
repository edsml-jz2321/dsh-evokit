"""Process and data boundaries for command agents and offline checkers."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from evokit.isolation import run_process, validate_command


def execute(script, *, sandbox="trusted", **args):
    python = sys.executable if sandbox == "trusted" else "python3"
    params = {"stdin": "", "files": {}, "timeout": 10, **args}
    return run_process([python, "-c", script], sandbox=sandbox, **params)


def test_preflight_only_checks_the_local_launcher(monkeypatch):
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("unexpected execution"))
    monkeypatch.setattr(shutil, "which", lambda name: "/bin/host" if name != "missing" else None)
    with pytest.raises(ValueError, match="PATH"):
        validate_command(["missing"], "trusted")
    validate_command(["cli", "--option", ""], "trusted")
    validate_command(["missing"], "bwrap")
    validate_command(["missing"], "docker:localhost:5000/tools/test-image:3.11")
    validate_command(["missing"], "docker:tools/image@sha256:" + "a" * 64)
    for image in ("bad::tag", "x/../y", "name@sha256:bad", "--pull", ""):
        with pytest.raises(ValueError, match="local image"):
            validate_command(["worker"], "docker:" + image)
    monkeypatch.setenv("DOCKER_HOST", "tcp://example.invalid")
    with pytest.raises(ValueError, match="local daemon"):
        validate_command(["worker"], "docker:local")


@pytest.mark.parametrize("argv", [[], "cli", [" "], ["-x"], ["cli", "\0"], ["cli", None]])
def test_preflight_rejects_invalid_argv(argv):
    with pytest.raises(ValueError, match="arguments"):
        validate_command(argv, "trusted")
    with pytest.raises(ValueError, match="arguments"):
        run_process(argv, stdin="", files={}, sandbox="trusted", timeout=10)


def test_trusted_command_receives_only_selected_inputs(tmp_path, monkeypatch):
    monkeypatch.setenv("UNRELATED_TOKEN", "secret")
    marker = tmp_path / "private"
    marker.write_text("unchanged")
    script = """
import json, os, sys
from pathlib import Path
original = Path("src/ab.txt").read_text(encoding="utf-8")
Path("src/ab.txt").write_text("modified")
print(json.dumps([original, sys.stdin.buffer.read().decode("utf-8"), str(Path.cwd()),
                  os.environ["APPROVED"], os.getenv("UNRELATED_TOKEN")]))
"""
    files = {"src/ab.txt": "Olá"}
    result = execute(script, stdin="Ζεύς", files=files, env={"APPROVED": "yes"})
    value, payload, work, approved, leaked = json.loads(result)
    assert [value, payload, approved, leaked] == ["Olá", "Ζεύς", "yes", None]
    assert not Path(work).exists()
    assert marker.read_text() == "unchanged"
    assert files == {"src/ab.txt": "Olá"}


@pytest.mark.parametrize(
    "path", [".", "", "/private", "../x", "a/../b", "a\\b", "D:/x", "com1", ".env", "x/.ssh/key"]
)
def test_reject_invalid_staged_paths(path):
    with pytest.raises(ValueError):
        execute("pass", files={path: "bad"})


@pytest.mark.parametrize("sandbox", ["", "auto", "docker:", "docker:--privileged", "docker:x y"])
def test_reject_unknown_modes_and_invalid_images(sandbox):
    with pytest.raises(ValueError):
        execute("pass", sandbox=sandbox)


@pytest.mark.parametrize("sandbox", ["bwrap", "docker:local"])
def test_sandbox_never_downgrades_or_passes_environment(sandbox, monkeypatch):
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.setattr(shutil, "which", lambda _: None)
    with pytest.raises(ValueError, match="requires"):
        execute("pass", sandbox=sandbox)
    with pytest.raises(ValueError, match="overrides"):
        execute("pass", sandbox=sandbox, env={"X": "secret"})


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_bound_both_pipes(stream):
    with pytest.raises(RuntimeError, match=f"{stream} limit"):
        execute(f"import sys; sys.{stream}.buffer.write(b'x' * 5000000)")


def test_failures_do_not_echo_command_or_child_diagnostics():
    with pytest.raises(RuntimeError, match="status 7") as error:
        execute("import sys; print('private'); print('secret',file=sys.stderr); sys.exit(7)")
    assert "secret" not in str(error.value) and "private" not in str(error.value)
    with pytest.raises(RuntimeError, match="UTF-8"):
        execute("import sys; sys.stdout.buffer.write(bytes([255]))")


def test_deadline_and_timeout_validation():
    for invalid in (True, -1, float("inf"), float("nan")):
        with pytest.raises(ValueError, match="timeout"):
            execute("pass", timeout=invalid)
    with pytest.raises(TimeoutError):
        execute("import time; time.sleep(60)", timeout=0.2)


def test_docker_launch_options_and_literal_arguments(monkeypatch):
    seen = {}

    def capture(argv, **kwargs):
        seen.update(argv=argv, **kwargs)
        raise OSError

    monkeypatch.setenv("UNRELATED_TOKEN", "secret")
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.setattr(shutil, "which", lambda _: "/opt/bin/docker")
    monkeypatch.setattr(subprocess, "Popen", capture)
    script = 'print("literal $HOME")'
    with pytest.raises(RuntimeError, match="Unable to start"):
        execute(script, sandbox="docker:my-runner:1")
    args = seen["argv"]
    assert args[-3:] == ["python3", "-c", script]
    assert {
        "--network=none",
        "--read-only",
        "--pull=never",
        "--user=65534:65534",
        "--security-opt=no-new-privileges",
        "--cap-drop=ALL",
        "--pids-limit=64",
        "--cpus=1",
        "--memory=512m",
    } <= set(args)
    assert "UNRELATED_TOKEN" not in seen["env"]
    mounts = [item for item in args if item.startswith("--mount=")]
    assert len(mounts) == 1 and mounts[0].endswith(",dst=/input,readonly")


def available_sandbox(mode: str) -> str:
    if mode == "bwrap":
        if not shutil.which("bwrap") or not Path("/usr/bin/python3").exists():
            pytest.skip("Requires Bubblewrap and system Python")
        argv = ["bwrap", "--unshare-all", "--unshare-user"]
        for path in ("/usr/bin", "/usr/lib", "/usr/lib64", "/lib", "/lib64"):
            if Path(path).is_dir():
                argv.extend(["--ro-bind", path, path])
        probe = subprocess.run([*argv, "/usr/bin/true"], capture_output=True, timeout=10)
        if b"Operation not permitted" in probe.stderr or b"namespace" in probe.stderr:
            pytest.skip("This host denies unprivileged Bubblewrap namespaces")
        return "bwrap"
    image = os.environ.get("EVOKIT_TEST_DOCKER_IMAGE")
    if not image:
        pytest.skip("Set EVOKIT_TEST_DOCKER_IMAGE to an approved local Python image")
    return "docker:" + image


@pytest.mark.parametrize("mode", ["bwrap", "docker"])
def test_sandbox_denies_private_host_file_and_network(tmp_path, monkeypatch, mode):
    sandbox = available_sandbox(mode)
    secret = tmp_path / "operator"
    secret.write_text("private")
    monkeypatch.setenv("HOST_ONLY", "private")
    script = """
import json, os, socket, sys
from pathlib import Path
path = Path(sys.stdin.read())
assert not path.exists()
assert "HOST_ONLY" not in os.environ
assert Path.cwd() == Path("/work")
assert Path("data/item.txt").read_text() == "public"
Path("data/item.txt").write_text("scratch")
print(json.dumps([name for _, name in socket.if_nameindex()]))
"""
    result = execute(script, sandbox=sandbox, stdin=str(secret), files={"data/item.txt": "public"})
    assert set(json.loads(result)) <= {"lo"}
    assert secret.read_text() == "private"
