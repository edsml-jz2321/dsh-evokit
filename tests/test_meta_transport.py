"""Managed META across operator CLI, improver MCP and the shared dispatcher."""

import asyncio
import json
import shutil
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest
from conftest import mcp_environment, tool_error
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from evokit.tools import available_tools, call_tool

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = {
    "objective": "Classify toy cases correctly",
    "guards": {"latency_ratio": 2, "cost_ratio": {"stage2": 2}},
    "confirmation_rule": {"min_net": 0},
    "noise_plan": {"repeats": 2, "method": "paired flip rate"},
    "budget": {"unit": "stage2", "total": 1000, "per_generation": 500},
    "stagnation_window": 2,
}
CANDIDATE = {
    "patch": (
        "diff --git a/rules.json b/rules.json\n"
        "--- a/rules.json\n"
        "+++ b/rules.json\n"
        "@@ -1 +1 @@\n"
        '-{"threshold": 100}\n'
        '+{"threshold": 0}\n'
    ),
    "proposal": {
        "targets": ["rules.json"],
        "mechanism": "Remove a systematic global decision offset",
        "predicted_effect": 4,
        "falsification": "Any paired net loss",
        "prior": {"attempt": None, "difference": "First attempt"},
    },
}


def test_managed_tool_profiles_and_defaults():
    public = {t.name for t in available_tools() if t.group == "workflow"}
    assert public == {"meta_status", "meta_submit"}
    operator = {t.name: t for t in available_tools(profile="operator") if t.group == "workflow"}
    assert set(operator) == public | {"meta_start", "meta_resume", "meta_review", "meta_final"}
    parameters = operator["meta_start"].parameters
    assert {name: spec["default"] for name, spec in parameters.items() if "default" in spec} == {
        "max_generations": 1,
        "min_proposals": 4,
        "workers": 1,
        "max_task_cost": 1.0,
    }
    # Rejection of every candidate is a valid, explicit operator decision.
    jsonschema.validate(
        {"config": "s.yaml", "step_id": "s", "approvals": []}, operator["meta_review"].schema
    )


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("meta_start", {"contract": CONTRACT, "max_task_cost": 0}),
        ("meta_start", {"contract": CONTRACT, "min_proposals": 0}),
        ("meta_resume", {"phase": "stopped"}),
        ("meta_submit", {"step_id": "s", "candidates": []}),
        ("meta_submit", {"step_id": "s", "candidates": [{**CANDIDATE, "score": 1}]}),
        ("meta_submit", {"step_id": "s", "candidates": [{**CANDIDATE, "proposal": {}}]}),
        ("meta_review", {"step_id": "s", "approvals": [], "verdict": "promote"}),
        ("meta_review", {"step_id": "s", "approvals": [{"proposal_id": "p", "rationale": " "}]}),
        ("meta_final", {"step_id": " "}),
        ("meta_final", {"step_id": "s", "version": "other"}),
    ],
)
def test_invalid_action_fails_before_opening_workspace(name, arguments):
    with pytest.raises(jsonschema.ValidationError):
        call_tool(name, {"config": "missing.yaml", **arguments}, profile="operator")


def test_managed_lifecycle_across_transports(tmp_path):
    root = tmp_path / "s"
    shutil.copytree(ROOT / "examples/toy-rules", root)
    config = root / "scenario.yaml"
    with config.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write("splits: {diagnosis: 0.3, selection: 0.3, confirmation: 0.2, final: 0.2}\n")
    args = {"config": str(config)}
    with pytest.raises(ValueError):
        call_tool("meta_status", args)

    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "evokit",
            "meta_start",
            "--config",
            str(config),
            "--profile",
            "operator",
            "--args",
            json.dumps({"contract": CONTRACT, "min_proposals": 1}),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    start = json.loads(completed.stdout)
    assert start["phase"] == "propose"
    before = call_tool("meta_metrics", args)["experiment_cost"]

    async def propose():
        server = StdioServerParameters(
            command=sys.executable,
            args=["-m", "evokit", "mcp", "--config", str(config)],
            env=mcp_environment(),
        )
        async with stdio_client(server) as (read, write):
            async with ClientSession(read, write) as client:
                await client.initialize()
                status = await client.call_tool("meta_status", args)
                assert not tool_error(status)
                assert json.loads(status.content[0].text) == start
                assert tool_error(await client.call_tool("meta_resume", args))
                bypass = {**args, "version": start["base"], "wait": True}
                assert tool_error(await client.call_tool("run_launch", bypass))
                batch = {**args, "step_id": start["step_id"], "candidates": [CANDIDATE]}
                submitted = await client.call_tool("meta_submit", batch)
                assert not tool_error(submitted), submitted
                assert tool_error(await client.call_tool("meta_submit", batch))
                return json.loads(submitted.content[0].text)

    review = asyncio.run(propose())
    assert review["phase"] == "review"
    assert call_tool("meta_metrics", args)["experiment_cost"] == before
    assert call_tool("meta_resume", args, profile="operator") == review
    approval = {"proposal_id": review["proposals"][0]["id"], "rationale": "Generic threshold"}
    stopped = call_tool(
        "meta_review",
        {**args, "step_id": review["step_id"], "approvals": [approval]},
        profile="operator",
    )
    assert stopped["phase"] == "stopped"
    assert call_tool("meta_metrics", args)["experiment_cost"]["stage2"] > before["stage2"]
    result = call_tool("meta_final", {**args, "step_id": stopped["step_id"]}, profile="operator")
    assert result["phase"] == "finalized"
    assert "measurement" in result
    public = call_tool("meta_status", args)
    assert public["phase"] == "finalized" and "measurement" not in public
    assert call_tool("meta_resume", args, profile="operator") == result
    with pytest.raises(ValueError):
        call_tool("meta_final", {**args, "step_id": stopped["step_id"]}, profile="operator")
