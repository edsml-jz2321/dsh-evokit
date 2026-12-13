"""Exercise the preview installer without touching any host profile."""

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/setup_plugin.py"


def test_setup_preview_is_standalone_and_works_outside_checkout(tmp_path):
    result = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "both", "--dry-run", "--profile", "headless"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    assert "evokit tools --profile chat" in result.stdout
    assert "codex plugin add dsh-evokit@evokit-local" in result.stdout
    assert "dsh plugin --profile headless add " in result.stdout
    assert not list(tmp_path.iterdir())


@pytest.fixture
def host(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("setup_plugin", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    root = tmp_path / "source preview"
    for name in ("pyproject.toml", "integrations/dsh/package.json"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, root / name)
    module.ROOT = root
    bundle = json.loads((root / "integrations/dsh/package.json").read_text())
    commands = []
    outputs = {
        "uv tool dir --bin": str(tmp_path),
        "codex plugin marketplace list --json": json.dumps({"marketplaces": []}),
        "codex mcp list --json": "[]",
        "evokit tools --profile chat": json.dumps([{"name": name} for name in module.TOOLS]),
    }

    def execute(argv, *, cwd, check, **kwargs):
        assert cwd == root and check and not kwargs.get("shell")
        command = " ".join([Path(argv[0]).name, *argv[1:]])
        commands.append(command)
        if command.startswith("npm pack "):
            assert "--ignore-scripts" in argv
            (root / argv[-1] / f"dsh-evokit-{bundle['version']}.tgz").write_bytes(b"pack")
        if command.startswith("dsh plugin --profile web add "):
            assert (root / argv[-1]).read_bytes() == b"pack"
        return subprocess.CompletedProcess(argv, 0, outputs.get(command))

    monkeypatch.setattr(shutil, "which", lambda name: str(tmp_path / name))
    monkeypatch.setattr(subprocess, "run", execute)
    return module, commands, outputs


def test_setup_registers_once_and_reuses_only_the_same_marketplace(host):
    setup, commands, outputs = host
    assert setup.main(["both", "--dry-run"]) == 0
    assert not commands and not (setup.ROOT / ".evokit").exists()
    assert setup.main(["both"]) == 0
    check = commands.index("evokit tools --profile chat")
    assert "uv tool install --with pytest --reinstall-package dsh-evokit ." in commands[:check]
    assert check < commands.index("codex plugin marketplace add .")
    assert commands[-1] == "dsh plugin --profile web list"
    assert not any("--force" in cmd or "remove" in cmd for cmd in commands)
    outputs["codex plugin marketplace list --json"] = json.dumps(
        {"marketplaces": [{"name": "evokit-local", "root": str(setup.ROOT)}]}
    )
    cache = setup.ROOT / "plugins" / "cache" / "evokit-local" / "dsh-evokit" / "0.1.11"
    transport = {
        "command": "evokit",
        "args": ["mcp", "--profile", "chat"],
        "env": {"PLUGIN_ROOT": str(cache)},
    }
    outputs["codex mcp list --json"] = json.dumps([{"name": "evokit", "transport": transport}])
    assert setup.main(["both"]) == 0
    assert commands.count("codex plugin marketplace add .") == 1
    assert len(list((setup.ROOT / ".evokit").rglob("*.tgz"))) == 1
    for env in ({}, {"PLUGIN_ROOT": str(setup.ROOT / "other" / "dsh-evokit" / "0.2.0")}):
        transport["env"] = env
        commands.clear()
        outputs["codex mcp list --json"] = json.dumps([{"name": "evokit", "transport": transport}])
        assert setup.main(["codex"]) == 1
        assert commands[-1] == "codex mcp list --json"


@pytest.mark.parametrize("conflict", ["mcp", "marketplace", "path", "tools"])
def test_setup_stops_before_registering_a_broken_plugin(host, conflict, capsys):
    setup, commands, outputs = host
    if conflict == "mcp":
        outputs["codex mcp list --json"] = '[{"name":"evokit"}]'
    elif conflict == "marketplace":
        outputs["codex plugin marketplace list --json"] = json.dumps(
            {"marketplaces": [{"name": "evokit-local", "root": str(setup.ROOT.parent)}]}
        )
    elif conflict == "path":
        outputs["uv tool dir --bin"] = str(setup.ROOT / "shadowed")
    else:
        outputs["evokit tools --profile chat"] = "[]"
    assert setup.main(["codex"]) == 1
    assert "Setup stopped" in capsys.readouterr().err
    assert not any("add " in command for command in commands)
    assert any("install" in command for command in commands) == (conflict == "tools")


def test_setup_requires_explicit_choice_for_two_clients(host, monkeypatch):
    setup, commands, _ = host
    with pytest.raises(SystemExit, match="2"):
        setup.main([])
    with pytest.raises(SystemExit, match="2"):
        setup.main(["dsh", "--profile", "../web"])
    assert not commands
    which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name: None if name == "dsh" else which(name))
    assert setup.main([]) == 0
    assert "codex plugin add dsh-evokit@evokit-local" in commands
    assert not any(command.startswith(("dsh ", "npm ")) for command in commands)


def test_unknown_host_inventory_offers_manual_setup_without_writes(host, capsys):
    setup, commands, outputs = host
    outputs["codex plugin marketplace list --json"] = "{}"
    assert setup.main(["codex"]) == 1
    assert "docs/chat.md" in capsys.readouterr().err
    assert commands == ["codex plugin marketplace list --json"]
