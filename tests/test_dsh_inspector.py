import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from evokit.tools import available_tools


@pytest.mark.parametrize(
    ("explicit_command", "profile"), [(True, "improver"), (False, "chat"), (False, "improver")]
)
def test_native_inspector_derives_profile_inventory(explicit_command, profile, tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for the DSH inspector contract")
    executable = Path(sys.executable).parent / ("evokit.exe" if os.name == "nt" else "evokit")
    root = Path(__file__).resolve().parents[1]
    module = root / "integrations/dsh/list-tools.mjs"
    expected = ["mcp__evokit__" + tool.name for tool in available_tools(profile=profile)]
    script = f"""
        import {{apply}} from {json.dumps(module.as_uri())};
        const names = {json.dumps(expected)};
        const ctx = {{
          get: name => name === 'appExit' ? code => process.exit(code) : name === 'skills' ? ctx.skills : undefined,
          tools: {{ definitions: () => names.map(name => ({{ name }})) }},
          skills: {{ list: async () => [
            ...['onboard', 'meta', 'evolve', 'evokit'].map(name => ({{
              name, provider: 'evokit', path: `/bundle/skills/${{name}}/SKILL.md` }})),
            {{ name: 'other', provider: 'filesystem' }},
          ] }},
          effect: () => {{}}
        }};
        apply(ctx);
    """
    env = {key: value for key, value in os.environ.items() if not key.startswith("EVOKIT_")}
    if explicit_command:
        shutil.copytree(
            root / "examples/command-echo",
            tmp_path / "scenario",
            ignore=shutil.ignore_patterns(".evokit"),
        )
        env.update(
            EVOKIT_MCP_COMMAND=str(executable),
            EVOKIT_WORKSPACE=str(tmp_path / "scenario"),
            EVOKIT_CONFIG="scenario.yaml",
        )
    else:
        env["PATH"] = str(executable.parent) + os.pathsep + env.get("PATH", "")
        if profile == "improver":
            env["EVOKIT_MCP_PROFILE"] = profile
    result = subprocess.run(
        [node, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        timeout=35,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    if explicit_command:
        assert (tmp_path / "scenario" / ".evokit").is_dir()
    receipt = json.loads(result.stdout)
    assert receipt == {
        "tools": sorted(expected),
        "skills": ["evokit", "evolve", "meta", "onboard"],
        "skillRoots": ["/bundle/skills"],
        "modelRequests": 0,
    }
    assert "mcp__evokit__ledger_adopt" not in expected
