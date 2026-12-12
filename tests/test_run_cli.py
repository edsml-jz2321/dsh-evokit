"""Drive the packaged CLI and demo across independent host and agent processes."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from test_managed_meta import plan

DEMO = Path(__file__).resolve().parents[1] / "examples" / "task_agent.py"
GOAL = "Sort the unique names from names.txt into report.txt"
EXPECTED = "Alice\nZoë\nΓιάννης\n"


def invoke(directory, *args, success=True):
    result = subprocess.run(
        [sys.executable, "-m", "evokit", *args],
        cwd=directory,
        capture_output=True,
        encoding="utf-8",
        timeout=60,
    )
    if success:
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)
    assert result.returncode != 0
    assert result.stderr


@pytest.fixture
def task(tmp_path):
    (tmp_path / "names.txt").write_text("Γιάννης\n  Zoë \n\nAlice\nZoë\n", encoding="utf-8")
    (tmp_path / "report.txt").write_text("untouched", encoding="utf-8")
    return [
        "run",
        GOAL,
        "--state",
        "state",
        "--agent",
        "command",
        "--command",
        json.dumps([sys.executable, str(DEMO)]),
        "--sandbox",
        "trusted",
        "--max-attempts",
        "2",
    ]


def assert_delivered(directory, state):
    assert state["phase"] == "accepted"
    output = Path(state["output"])
    assert output.is_absolute()
    assert (output / "report.txt").read_text(encoding="utf-8") == EXPECTED
    assert (directory / "report.txt").read_text(encoding="utf-8") == "untouched"


def test_demo_with_command_reviewer_and_resume(tmp_path, task):
    task.extend(
        [
            "--reviewer",
            "command",
            "--review-command",
            json.dumps([sys.executable, str(DEMO), "--review"]),
            "--review-sandbox",
            "trusted",
        ]
    )
    result = invoke(tmp_path, *task, "--input", "names.txt")
    assert result["attempt"] == 1
    assert_delivered(tmp_path, result)
    (tmp_path / "names.txt").unlink()
    replay = invoke(tmp_path, *task, "--resume")
    assert replay["step_id"] == result["step_id"]
    assert_delivered(tmp_path, replay)


def test_manual_review_rejects_stale_decision_and_uses_frozen_input(tmp_path, task):
    first = invoke(tmp_path, *task, "--input", "names.txt")
    assert first["phase"] == "review"
    assert invoke(tmp_path, "status", "--state", "state")["step_id"] == first["step_id"]
    decide = ["decide", "--state", "state", "--step-id"]
    invoke(tmp_path, *decide, first["step_id"], "--reject", "Check the names once more.")
    (tmp_path / "names.txt").write_text("changed\n", encoding="utf-8")
    second = invoke(tmp_path, *task, "--resume")
    assert second["attempt"] == 2 and second["phase"] == "review"
    assert second["step_id"] != first["step_id"]
    invoke(tmp_path, *decide, first["step_id"], "--accept", success=False)
    result = invoke(tmp_path, *decide, second["step_id"], "--accept")
    assert_delivered(tmp_path, result)
    assert invoke(tmp_path, "status", "--state", "state")["phase"] == "accepted"


def test_demo_reviewer_checks_file_contents():
    result = subprocess.run(
        [sys.executable, str(DEMO), "--review"],
        input=json.dumps(
            {
                "role": "reviewer",
                "inputs": {"names.txt": "A\nB\n"},
                "files": {"report.txt": "B\nA\n"},
            }
        ),
        capture_output=True,
        encoding="utf-8",
        check=True,
        timeout=10,
    )
    reply = json.loads(result.stdout)
    assert reply["passed"] is False and reply["feedback"]


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is needed for command-echo")
def test_scenario_cli_handoff_keeps_the_same_step_and_limits(tmp_path):
    shutil.copytree(
        DEMO.parent / "command-echo", tmp_path / "echo", ignore=shutil.ignore_patterns(".evokit")
    )
    (tmp_path / "contract.json").write_text(json.dumps(plan()), encoding="utf-8")
    args = ["run", "Echo the message", "--config", "echo/scenario.yaml", "--agent", "mcp"]
    state = invoke(tmp_path, *args, "--contract", "contract.json", "--min-proposals", "1")
    assert state["phase"] == "propose" and state["min_proposals"] == 1
    invoke(tmp_path, *args, "--resume", "--min-proposals", "2", success=False)
    assert invoke(tmp_path, *args, "--resume") == state
