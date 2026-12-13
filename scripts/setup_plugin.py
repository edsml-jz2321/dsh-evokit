"""Install the chat engine and selected plugin from this source checkout."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:
    sys.exit("Use Python 3.11+ or 'uv run --no-project --python 3.11 scripts/setup_plugin.py'.")

ROOT = Path(__file__).resolve().parents[1]
CLIENTS = ("codex", "dsh")
TOOLS = {"task_start", "task_status", "task_reply", "task_result"}


def _run(*args: str, capture: bool = False, preview: bool = False) -> str:
    print("+", *args, flush=True)
    if preview:
        return ""
    executable = shutil.which(args[0])
    if not executable:
        raise ValueError(f"Install {args[0]} and put it on PATH before retrying.")
    result = subprocess.run(
        [executable, *args[1:]],
        cwd=ROOT,
        check=True,
        stdout=subprocess.PIPE if capture else None,
        encoding="utf-8",
        timeout=60 if capture else 600,
    )
    return result.stdout or ""


def _plugin_server(row: dict) -> bool:
    """Identify a server injected by the cached local plugin, including older versions."""
    transport = row.get("transport") or {}
    root = (transport.get("env") or {}).get("PLUGIN_ROOT")
    return bool(
        isinstance(root, str)
        and Path(root).parent.parts[-2:] == ("evokit-local", "dsh-evokit")
        and transport.get("command") == "evokit"
        and transport.get("args") == ["mcp", "--profile", "chat"]
    )


def _codex_registered() -> bool:
    """Check existing registrations before changing the engine or host."""
    report = _run("codex", "plugin", "marketplace", "list", "--json", capture=True)
    markets = json.loads(report)["marketplaces"]
    if not isinstance(markets, list):
        raise ValueError("Cannot read the Codex marketplace inventory.")
    matches = [row for row in markets if row["name"] == "evokit-local"]
    if matches and (len(matches) != 1 or Path(matches[0]["root"]).resolve() != ROOT):
        raise ValueError(
            "evokit-local points elsewhere. Run setup in the registered checkout "
            "or review 'codex plugin marketplace list' first."
        )
    servers = json.loads(_run("codex", "mcp", "list", "--json", capture=True))
    if not isinstance(servers, list):
        raise ValueError("Cannot read the Codex MCP inventory.")
    if any(row["name"] == "evokit" and not (matches and _plugin_server(row)) for row in servers):
        raise ValueError(
            "A standalone evokit MCP server is configured. Check 'codex mcp list' "
            "and choose either that server or the plugin before retrying."
        )
    return bool(matches)


def _engine(preview: bool) -> None:
    """Check which executable the host will find, including after an upgrade."""
    if not preview:
        directory = Path(_run("uv", "tool", "dir", "--bin", capture=True).strip()).resolve()
        for name in ("evokit", "dsh-evokit"):
            path = shutil.which(name)
            if path and Path(path).parent.resolve() != directory:
                raise ValueError(
                    f"{path} shadows uv tools. Leave the active virtual environment "
                    f"or adjust PATH to use {directory} before retrying."
                )
    # The engine is the default test interpreter for projects without their own virtualenv.
    _run(
        "uv",
        "tool",
        "install",
        "--with",
        "pytest",
        "--reinstall-package",
        "dsh-evokit",
        ".",
        preview=preview,
    )
    if not preview:
        path = shutil.which("evokit")
        if not path or Path(path).parent.resolve() != directory:
            raise ValueError(
                f"Add {directory} to your client PATH. Run 'uv tool update-shell' "
                "and retry in a new terminal."
            )
    report = _run("evokit", "tools", "--profile", "chat", capture=True, preview=preview)
    if not preview and not TOOLS.issubset({row["name"] for row in json.loads(report)}):
        raise ValueError("Incomplete chat tools. Check the evokit executable on PATH.")


def _dsh(profile: str, version: str, preview: bool) -> None:
    """Keep the local package available for DSH profile dependency resolution."""
    pack = ("npm", "pack", "./integrations/dsh", "--ignore-scripts", "--pack-destination")
    archive = f"dsh-evokit-{version}.tgz"
    target = Path(".evokit") / "plugins"
    if preview:
        _run(*pack, "<temporary-directory>", preview=True)
        target /= "<digest>"
    else:
        with tempfile.TemporaryDirectory(dir=ROOT) as temp:
            _run(*pack, Path(temp).name)
            data = (Path(temp) / archive).read_bytes()
            target /= hashlib.sha256(data).hexdigest()
            (ROOT / target).mkdir(parents=True, exist_ok=True)
            path = ROOT / target / archive
            if path.exists():
                if path.read_bytes() != data:
                    raise ValueError(f"Unexpected archive at {path}. Inspect it before retrying.")
            else:
                with path.open("xb") as stream:
                    stream.write(data)
    plugin = ("dsh", "plugin", "--profile", profile)
    _run(*plugin, "add", "./" + (target / archive).as_posix(), preview=preview)
    _run(*plugin, "list", preview=preview)
    print(f"Open a new DSH conversation using the {profile} profile.")


def main(argv: list[str] | None = None) -> int:
    """Install matching source components or preview the commands.

    Args:
        argv (list[str] | None): CLI arguments, defaulting to the process arguments.

    Returns:
        int: Zero for completion, one for a failed setup step.

    Raises:
        SystemExit: For invalid CLI arguments or a help request.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("client", nargs="?", choices=(*CLIENTS, "both"))
    parser.add_argument("--profile", default="web", help="DSH profile, e.g. web or headless")
    parser.add_argument("--dry-run", action="store_true", help="Print the steps without changes")
    args = parser.parse_args(argv)
    client = args.client
    if not client:
        found = [name for name in CLIENTS if shutil.which(name)]
        if len(found) != 1:
            parser.error("Choose codex, dsh or both explicitly.")
        client = found[0]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", args.profile):
        parser.error("Use a DSH profile name such as web or headless.")
    codex, dsh = client != "dsh", client != "codex"
    preview = args.dry_run
    try:
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        bundle = json.loads((ROOT / "integrations/dsh/package.json").read_text(encoding="utf-8"))
        if (
            project["name"] != "dsh-evokit"
            or project["name"] != bundle["name"]
            or project["version"] != bundle["version"]
        ):
            raise ValueError("Engine and plugin metadata differ. Use one complete source checkout.")
        required = ["git", "uv"]
        if codex:
            required.append("codex")
        if dsh:
            required.extend(["dsh", "node", "npm", "pnpm"])
        if preview:
            print("Preview only. Setup requires", ", ".join(required))
        elif missing := [name for name in required if not shutil.which(name)]:
            raise ValueError(f"Install these commands and add them to PATH: {', '.join(missing)}")
        registered = codex and not preview and _codex_registered()
        _engine(preview)
        if codex:
            if not registered:
                _run("codex", "plugin", "marketplace", "add", ".", preview=preview)
            _run("codex", "plugin", "add", "dsh-evokit@evokit-local", preview=preview)
            report = _run("codex", "mcp", "list", "--json", capture=True, preview=preview)
            if not preview and not any(
                row["name"] == "evokit" and row.get("enabled", True) and _plugin_server(row)
                for row in json.loads(report)
            ):
                print("EvoKit is not visible yet. Check 'codex mcp list' after restarting.")
            print("Restart Codex and open a fresh conversation.")
        if dsh:
            _dsh(args.profile, project["version"], preview)
            overrides = ("EVOKIT_MCP_PROFILE", "EVOKIT_CONFIG", "EVOKIT_MCP_COMMAND")
            if any(k in os.environ for k in overrides):
                print("Check EVOKIT_MCP_PROFILE, EVOKIT_CONFIG and EVOKIT_MCP_COMMAND for chat.")
        print("Keep this checkout in place. Try 'Use EvoKit to sort Grace, Ada into names.txt'.")
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(f"Setup stopped. {exc}", file=sys.stderr)
        print("Completed steps are retained. Correct the issue and rerun setup.", file=sys.stderr)
        if codex:
            print(
                "Use a Codex CLI supporting 'codex plugin marketplace list --json' "
                "and 'codex mcp list --json'. For MCP-only setup, see docs/chat.md.",
                file=sys.stderr,
            )
        if dsh:
            print(
                "Use Node 24 and a DSH CLI with 'dsh plugin --profile web add'. "
                "See integrations/dsh/README.md for manual setup.",
                file=sys.stderr,
            )
        return 1


if __name__ == "__main__":
    sys.exit(main())
