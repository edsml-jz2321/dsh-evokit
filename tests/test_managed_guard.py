"""A META claim persists across handles and closes the manual lifecycle."""

import shutil
from contextvars import Context, copy_context
from pathlib import Path

import pytest

from evokit import Workspace
from evokit.onboarding import doctor
from evokit.tools import call_tool


def test_manual_lifecycle_cannot_change_a_claimed_workspace(workspace):
    parent = workspace.current()
    workspace.ledger.append("meta_started", {})
    with workspace._managed_control():
        workspace._prepare_run(parent, "selection", 1, 1, False, "public")
        workspace._prepare_run(parent, "confirmation", 1, 1, False, "private")
    events = workspace.ledger.history()
    for action in (
        workspace.create_version,
        lambda: workspace.propose(parent, {}),
        lambda: workspace.launch(parent, wait=True),
        lambda: workspace.interleaved({"a": parent, "b": parent}),
        lambda: workspace.execute("public"),
        lambda: workspace.execute("private"),
        lambda: workspace.noise("public"),
        lambda: workspace.gate("proposal", "public", "other", "noise", "mean"),
        lambda: workspace.adopt("verdict", "reason"),
        lambda: workspace.adopt("verdict", "reason", queue=True),
        lambda: workspace.contract_record({}),
        lambda: workspace.migrate_confirmation_contract({}, "reason"),
        lambda: workspace.measure_holdout(parent),
        lambda: workspace.confirm_adoption(parent),
        lambda: workspace.ledger_revert("reason"),
        workspace.final_measure,
    ):
        with pytest.raises(ValueError, match="managed by META"):
            action()
    assert workspace.current() == parent
    assert workspace.status("public")["state"] == "pending"
    assert workspace.results("public") == []
    assert workspace.ledger.history() == events


def test_control_is_scoped_to_one_handle_and_context_and_resets_on_error(workspace):
    parent = workspace.current()
    workspace.ledger.append("meta_started", {})
    with pytest.raises(RuntimeError, match="interrupted"), workspace._managed_control():
        captured = copy_context()
        arm = workspace.launch(parent, smoke=True, wait=True)
        with pytest.raises(ValueError, match="managed by META"):
            Context().run(workspace.create_version)
        other = Workspace(workspace.root, workspace.scenario)
        try:
            with pytest.raises(ValueError, match="managed by META"):
                other.launch(parent, wait=True)
        finally:
            other.close()
        raise RuntimeError("interrupted")
    assert len(workspace.results(arm["run_id"])) == 2
    with pytest.raises(ValueError, match="managed by META"):
        workspace.create_version()
    with pytest.raises(ValueError, match="managed by META"):
        captured.run(workspace.create_version)


def test_doctor_and_tools_reopen_claim_without_work_or_new_versions(tmp_path, backend_config):
    root = tmp_path / "s"
    shutil.copytree(Path(__file__).resolve().parents[1] / "examples/toy-rules", root)
    config = root / "scenario.yaml"
    backend_config(config)
    workspace = Workspace.open(config)
    try:
        parent = workspace.current()
        workspace.ledger.append("meta_started", {})
        events = workspace.ledger.history()
    finally:
        workspace.close()
    assert doctor(config)["checks"]["dry_run"]["status"] == "skipped"
    with pytest.raises(ValueError, match="managed by META"):
        doctor(config, run=True)
    args = {"config": str(config)}
    assert call_tool("version_current", args) == {"version": parent}
    with pytest.raises(ValueError, match="managed by META"):
        call_tool("run_launch", {**args, "version": parent})
    with pytest.raises(ValueError, match="managed by META"):
        call_tool("final_measure", args, profile="operator")
    workspace = Workspace.open(config)
    try:
        assert workspace.ledger.history() == events
    finally:
        workspace.close()
