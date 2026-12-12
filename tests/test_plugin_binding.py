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


def _native_args(config=None):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required to evaluate the DSH patch expressions")
    env = {key: value for key, value in os.environ.items() if not key.startswith("EVOKIT_")}
    if config is not None:
        env["EVOKIT_CONFIG"] = config
    evaluated = subprocess.run(
        [
            node,
            "-e",
            "console.log(JSON.stringify(eval(process.argv[1])))",
            _bundle_expressions()["args"],
        ],
        check=True,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return json.loads(evaluated.stdout)


def test_default_native_plugin_starts_one_goal_without_scenario_or_studio(tmp_path):
    args = _native_args()

    async def exercise():
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "evokit", *args],
            cwd=tmp_path,
            env={**mcp_environment(), "EVOKIT_CHAT_ROOT": str(tmp_path / "chat")},
        )
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                await client.initialize()
                names = {tool.name for tool in (await client.list_tools()).tools}
                assert names == {"task_start", "task_status", "task_reply", "task_result"}
                start = await client.call_tool("task_start", {"goal": "Write a poem"})
                assert not tool_error(start)
                result = json.loads(start.content[0].text)
                assert result["job_id"] and result["request"]["role"] == "planner"

    asyncio.run(exercise())


def test_bound_plugin_excludes_other_scenarios_and_operator_tools(tmp_path):
    example = Path(__file__).resolve().parents[1] / "examples" / "command-echo"
    ignore = shutil.ignore_patterns(".evokit")
    root = shutil.copytree(example, tmp_path / "bound scenario", ignore=ignore)
    other = shutil.copytree(example, tmp_path / "other", ignore=ignore)
    config = str(root / "scenario.yaml")
    args = _native_args(config)

    async def exercise():
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "evokit", *args],
            env=mcp_environment(),
        )
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                await client.initialize()
                names = {tool.name for tool in (await client.list_tools()).tools}
                assert {"meta_status", "meta_submit", "version_files"} <= names
                assert "task_start" not in names
                assert names.isdisjoint({"meta_start", "meta_resume", "meta_review", "meta_final"})
                assert not tool_error(await client.call_tool("version_current", {"config": config}))
                denied = await client.call_tool(
                    "version_current", {"config": str(other / "scenario.yaml")}
                )
                assert tool_error(denied)

    asyncio.run(exercise())
    assert not (other / ".evokit").exists()
