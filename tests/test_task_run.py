"""End-to-end checks for unscored tasks, isolated verification and recovery."""

import sys
from pathlib import Path

import jsonschema
import pytest
from test_isolation import available_sandbox

from evokit import TaskRun

PLAN = {"deliverables": ["docs/output.txt"], "criteria": ["Preserve the spelling."]}


def author(request):
    if request["role"] == "planner":
        return PLAN
    assert request["role"] == "worker"
    return {"files": {"docs/output.txt": "wrong" if request["attempt"] == 1 else "correct"}}


def test_independent_review_improves_actual_artifact_and_persists(tmp_path):
    roles = []

    def worker(request):
        roles.append(request["role"])
        if request["attempt"] > 1:
            assert request["feedback"] == "Check spelling"
            assert request["files"] == {"docs/output.txt": "wrong"}
        return author(request)

    def review(request):
        roles.append(request["role"])
        assert request["inputs"] == {"source.txt": "correct"}
        return {
            "passed": request["files"]["docs/output.txt"] == "correct",
            "feedback": "Check spelling",
        }

    state = TaskRun(tmp_path, worker, review).run(
        "Copy the source", inputs={"source.txt": "correct"}, required=PLAN["deliverables"]
    )
    assert roles == ["planner", "worker", "reviewer", "worker", "reviewer"]
    assert state["phase"] == "accepted" and state["attempt"] == 2
    assert (Path(state["output"]) / "docs/output.txt").read_bytes() == b"correct"
    assert TaskRun(tmp_path).resume() == state
    with pytest.raises(ValueError, match="already started"):
        TaskRun(tmp_path, worker).run("Other goal")


def test_rejection_limit_and_tampered_draft(tmp_path):
    run = TaskRun(tmp_path, author)
    state = run.run("Write", max_attempts=1)
    assert state["phase"] == "review"
    output = Path(state["output"]) / "docs/output.txt"
    output.write_text("changed")
    with pytest.raises(ValueError, match="changed"):
        run.decide(state["step_id"], passed=True, feedback="Accept")
    output.write_text("wrong")
    result = run.decide(state["step_id"], passed=False, feedback="Reject")
    assert result["phase"] == "rejected"
    assert run.resume() == result


@pytest.mark.parametrize("path", [".", "/output", "../other", ".ssh/key", ".env", "data.pem"])
def test_plan_cannot_name_a_private_or_external_path(tmp_path, path):
    run = TaskRun(tmp_path, lambda _: {**PLAN, "deliverables": [path]})
    with pytest.raises(ValueError):
        run.run("Write")
    assert run.status()["phase"] == "plan"
    assert not list(tmp_path.glob("draft-*"))


def test_worker_cannot_pass_itself_or_modify_required_paths(tmp_path):
    def impostor(request):
        if request["role"] == "planner":
            return PLAN
        return {**author(request), "passed": True}

    with pytest.raises(ValueError, match="required"):
        TaskRun(tmp_path / "job", author).run("Write", required=["other.txt"])
    with pytest.raises(jsonschema.ValidationError):
        TaskRun(tmp_path / "other", impostor).run("Write")
    with pytest.raises(ValueError, match="independent"):
        TaskRun(tmp_path, author, author)


def test_uncertain_worker_response_recovered_exactly_once(tmp_path):
    calls = []

    def interrupt(request):
        calls.append(request["role"])
        if request["role"] == "worker":
            raise TimeoutError("lost response")
        return PLAN

    with pytest.raises(TimeoutError):
        TaskRun(tmp_path, interrupt).run("Write")
    with pytest.raises(ValueError, match="Unresolved call"):
        TaskRun(tmp_path, interrupt).resume()
    restored = TaskRun(tmp_path)
    step_id = restored.status()["step_id"]
    with pytest.raises(ValueError, match="Stale"):
        restored.resolve("other", {})
    restored.resolve(step_id, {"files": {"docs/output.txt": "Recovered"}})
    assert restored.resume()["phase"] == "review"
    assert calls == ["planner", "worker"]
    with pytest.raises(ValueError, match="Stale"):
        restored.resolve(step_id, {})


@pytest.mark.parametrize("mode", ["trusted", "bwrap", "docker"])
def test_host_check_filters_bad_draft_before_reviewer(tmp_path, mode):
    sandbox = "trusted" if mode == "trusted" else available_sandbox(mode)
    program = """
from pathlib import Path
import json, sys
context = json.load(sys.stdin)
assert context["goal"] == "Write"
value = Path("docs/output.txt").read_text()
print(json.dumps({"passed": value == "correct", "feedback": "Check the text"}))
"""
    reviewed = []

    def reviewer(request):
        reviewed.append(request["attempt"])
        return {"passed": True, "feedback": "ok"}

    state = TaskRun(tmp_path, author, reviewer).run(
        "Write",
        check=[sys.executable if sandbox == "trusted" else "python3", "-c", program],
        sandbox=sandbox,
    )
    assert reviewed == [2]
    assert state["phase"] == "accepted"


def test_no_silent_host_fallback_or_unrecorded_replay(tmp_path):
    run = TaskRun(tmp_path, author)
    with pytest.raises(ValueError, match="sandbox"):
        run.run("Write", check=["python"])
    with pytest.raises(ValueError):
        run.run("Write", check=["no-such-evokit-check-xyz"], sandbox="trusted")
    assert not (tmp_path / "history.jsonl").exists()
    invalid = 'print(\'{"passed":false,"passed":true,"feedback":"duplicate"}\')'
    with pytest.raises(ValueError, match="JSON"):
        run.run("Write", check=[sys.executable, "-c", invalid], sandbox="trusted")
    with pytest.raises(ValueError, match="Unresolved"):
        run.resume()
    assert run.status()["phase"] == "check"


def test_public_snapshot_reads_frozen_editable_files_only(tmp_path):
    from conftest import Minimal

    from evokit import Workspace

    (tmp_path / "rule.txt").write_text("base")
    (tmp_path / "frozen.txt").write_text("private")
    ws = Workspace(tmp_path, Minimal())
    try:
        ws.initialize()
        version = ws.current()
        (tmp_path / "rule.txt").write_text("local")
        assert ws.version_files(version) == {"rule.txt": "base"}
        for paths in [["frozen.txt"], ["../rule.txt"], [".env"], ["rule.txt", "rule.txt"]]:
            with pytest.raises(ValueError):
                ws.version_files(version, paths)
        (tmp_path / "rule.txt").write_text("x" * 524289)
        large = ws.create_version()["version"]
        with pytest.raises(ValueError, match="512 KiB"):
            ws.version_files(large)
    finally:
        ws.close()
