"""Exercise the native DSH patch's actual arguments against the stdio server."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import mcp_environment, tool_error
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from test_bundle import _bundle_expressions


def test_bound_plugin_excludes_other_scenarios_and_operator_tools(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required to evaluate the DSH patch expressions")
    example = Path(__file__).resolve().parents[1] / "examples" / "command-echo"
    ignore = shutil.ignore_patterns(".evokit")
    root = shutil.copytree(example, tmp_path / "bound scenario", ignore=ignore)
    other = shutil.copytree(example, tmp_path / "other", ignore=ignore)
    config = str(root / "scenario.yaml")
    evaluated = subprocess.run(
        [
            node,
            "-e",
            "console.log(JSON.stringify(eval(process.argv[1])))",
            _bundle_expressions()["args"],
        ],
        check=True,
        env={**os.environ, "EVOKIT_CONFIG": config},
        capture_output=True,
        text=True,
        timeout=30,
    )

    async def exercise():
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "evokit", *json.loads(evaluated.stdout)],
            env=mcp_environment(),
        )
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                await client.initialize()
                names = {tool.name for tool in (await client.list_tools()).tools}
                assert {"meta_status", "meta_submit", "version_files"} <= names
                assert names.isdisjoint({"meta_start", "meta_resume", "meta_review", "meta_final"})
                assert not tool_error(await client.call_tool("version_current", {"config": config}))
                denied = await client.call_tool(
                    "version_current", {"config": str(other / "scenario.yaml")}
                )
                assert tool_error(denied)

    asyncio.run(exercise())
    assert not (other / ".evokit").exists()
