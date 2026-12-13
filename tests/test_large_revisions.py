"""Automatic jobs can revise the full TaskRun map while public snapshots stay bounded."""

from contextlib import closing
from pathlib import Path

import jsonschema
import pytest
from conftest import Minimal
from test_auto import GOAL, respond
from test_revisions import reply

from evokit import AutoRun, Workspace
from evokit.guards import introduced_literal
from evokit.revisions import candidate, revision_request, validated_revision


def test_small_draft_can_grow_past_public_limit_and_survive_confirmation(tmp_path):
    padding = " " * (512 * 1024 + 1)

    def agent(request):
        answer = respond(request)
        if request["role"] == "improver":
            answer["files"]["catalog.json"] = padding + answer["files"]["catalog.json"]
        if request["role"] == "reviewer":
            assert request["context"]["after"]["catalog.json"].startswith(padding)
        return answer

    state = AutoRun(tmp_path, agent).run(GOAL)
    assert state["phase"] == "accepted" and state["mode"] == "meta"
    assert state["metrics"]["adoptions"] == state["metrics"]["confirmation"]["decisions"] == 1
    assert state["evaluation"]["passed"] == 12
    assert (Path(state["output"]) / "catalog.json").read_bytes().startswith(padding.encode())
    assert AutoRun(tmp_path).resume() == state


def test_large_snapshots_are_private_to_the_host_and_round_trip_exactly(tmp_path):
    before = {"rule.txt": ("no\n" * 180_000) + "old\r\n"}
    after = {"rule.txt": ("ok\n" * 180_000) + "\u672b\u5c3e"}
    plan = {"deliverables": list(before), "criteria": ["Use the latest rule"]}
    path = tmp_path / "rule.txt"
    path.write_bytes(before["rule.txt"].encode())

    with closing(Workspace(tmp_path, Minimal())) as workspace:
        workspace.initialize()
        parent = workspace.current()
        for operation in (
            lambda: workspace.version_files(parent),
            lambda: revision_request("Fix", plan, {}, before, [], 1),
            lambda: candidate(before, reply(after)),
        ):
            with pytest.raises(ValueError, match="512 KiB"):
                operation()
        request = revision_request("Fix", plan, {}, before, [], 1, task_run=True)
        assert request["files"] == workspace._draft_files(parent)
        change = candidate(request["files"], reply(after), task_run=True)
        child = workspace.create_version(patch=change["patch"], parent=parent)
        assert workspace._draft_files(child["version"]) == after
        assert workspace._draft_files(parent) == before
        with pytest.raises(ValueError, match="512 KiB"):
            workspace.version_files(child["version"])


def test_task_revision_enforces_the_serialized_file_map_and_reply_contract(tmp_path):
    before = {"rule.txt": "old"}
    oversized = {"rule.txt": "\u6587" * 180_000}
    assert len(oversized["rule.txt"].encode()) < 1024 * 1024
    with pytest.raises(ValueError, match="1 MiB"):
        validated_revision(before, reply(oversized), task_run=True)
    with pytest.raises(jsonschema.ValidationError):
        validated_revision(before, {**reply(before), "task_run": True})
    assert validated_revision(before, reply(before), task_run=True) is None
    (tmp_path / "rule.txt").write_bytes(oversized["rule.txt"].encode())
    with closing(Workspace(tmp_path, Minimal())) as workspace:
        workspace.initialize()
        with pytest.raises(ValueError, match="1 MiB"):
            workspace._draft_files(workspace.current())


def test_literal_check_handles_many_replaced_lines_and_ignores_an_unchanged_header():
    header = b"existing-marker\n"
    before = {"rule.txt": header + b"no\n" * 180_000}
    after = {"rule.txt": header + b"ok\n" * 180_000 + b"new-marker\n"}
    assert introduced_literal(before, after, ["new-marker"], [])
    assert not introduced_literal(before, after, [], ["existing-marker"])
