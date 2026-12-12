"""YAML sandbox opt-in, version projection and managed scoring."""

import json
import shutil
from contextlib import closing

import pytest
import yaml
from test_isolation import available_sandbox
from test_managed_meta import plan

from evokit import CommandScenario, Meta, Workspace
from evokit.onboarding import doctor

SCORER = """import json, sys
from pathlib import Path
task = json.load(sys.stdin)
assert set(task) == {"id", "group", "payload"}
assert task["id"] == "item-" + str(task["payload"]["x"])
for root in (Path.cwd(), Path("/input")):
    assert {p.name for p in root.iterdir()} == {"score.py", "rule.txt"}
rule = Path("rule.txt").read_text(encoding="utf-8").strip()
Path("rule.txt").write_text("discarded")
print(json.dumps({"outcome": int(rule), "reason": task["id"], "cost": {"calls": 1}}))
"""


def scenario(root, **overrides):
    tasks = [{"id": f"item-{i}", "payload": {"x": i}} for i in range(12)]
    (root / "tasks.json").write_text(json.dumps(tasks))
    (root / "private.txt").write_text("operator notes")
    (root / ".env").write_text("unrelated")
    (root / "rule.txt").write_text("0\n", newline="\n")
    (root / "score.py").write_text(SCORER, newline="\n")
    config = {
        "command": ["python3", "score.py"],
        "editable": ["rule.txt"],
        "tasks": "tasks.json",
        "sandbox": "bwrap",
        "sandbox_files": ["score.py"],
        **overrides,
    }
    path = root / "scenario.yaml"
    path.write_text(yaml.safe_dump(config))
    return path


@pytest.mark.parametrize("mode", ["bwrap", "docker"])
def test_real_sandbox_scores_materialized_candidate_only(tmp_path, mode):
    path = scenario(tmp_path, sandbox=available_sandbox(mode))
    with closing(Workspace.open(path)) as workspace:
        patch = "--- a/rule.txt\n+++ b/rule.txt\n@@ -1 +1 @@\n-0\n+1\n"
        candidate = workspace.create_version(patch=patch)["version"]
        status = workspace.launch(candidate, smoke=True, wait=True)
        rows = workspace.results(status["run_id"])
        assert len(rows) == 2 and not status["errors"]
        assert all(r["outcome"] == 1 and r["reason"] == r["task_id"] for r in rows)
        assert (tmp_path / "rule.txt").read_text() == "0\n"


@pytest.mark.parametrize("mode", ["bwrap", "docker:local"])
def test_managed_meta_blocks_without_runtime(tmp_path, monkeypatch, mode):
    path = scenario(tmp_path, sandbox=mode)
    monkeypatch.setattr(shutil, "which", lambda _: None)
    with closing(Workspace.open(path)) as workspace:
        state = Meta(workspace).start(plan(), min_proposals=1)
        assert state["phase"] == "blocked" and state["reason"] == "invalid_arm"
        [(run_id, _)] = workspace.store.items("run")
        rows = workspace.results(run_id)
        assert rows and all("Requested sandbox requires" in r["reason"] for r in rows)


def test_inline_tasks_and_image_provided_scorer(tmp_path, monkeypatch):
    tasks = [{"id": f"case-{i}", "payload": {"text": "Règle"}} for i in range(12)]
    path = scenario(tmp_path, tasks=tasks, command=["/app/score"], sandbox_files=[])

    def score(argv, *, stdin, files, timeout, sandbox):
        assert argv == ["/app/score"]
        assert files == {"rule.txt": "0\n"}
        assert json.loads(stdin) in [{**row, "group": "default"} for row in tasks]
        return '{"outcome":1,"reason":"ok"}'

    monkeypatch.setattr("evokit.sandbox_scenario.run_process", score)
    with closing(Workspace.open(path)) as workspace:
        assert workspace.launch(workspace.current(), smoke=True, wait=True)["errors"] == 0


@pytest.mark.parametrize("managed", [True, False])
def test_managed_and_doctor_project_one_task(tmp_path, monkeypatch, managed):
    calls = []

    def score(argv, *, stdin, files, timeout, sandbox):
        calls.append((argv, json.loads(stdin), files, timeout, sandbox))
        return '{"outcome":0,"reason":"ok","cost":{"calls":1}}'

    monkeypatch.setattr("evokit.sandbox_scenario.run_process", score)
    path = scenario(tmp_path, timeout_seconds=13)
    with closing(Workspace.open(path)) as workspace:
        epoch = workspace._epoch()
        execution = epoch["policy"]["execution_config"]
        assert execution["sandbox"] == "bwrap" and execution["sandbox_files"] == ["score.py"]
        assert {"evokit:sandbox_scenario.py", "evokit:isolation.py"} <= set(epoch["scorer_sources"])
        if managed:
            assert Meta(workspace).start(plan(), min_proposals=1)["phase"] == "propose"
    if not managed:
        assert doctor(path)["checks"]["dry_run"]["status"] == "skipped"
        assert calls == []
        assert doctor(path, run=True)["checks"]["dry_run"]["status"] == "pass"
    assert calls
    for argv, task, files, timeout, sandbox in calls:
        assert (argv, timeout, sandbox) == (["python3", "score.py"], 13, "bwrap")
        assert task in epoch["tasks"]
        assert task["id"] not in epoch["splits"]["confirmation"]
        assert files == {"score.py": SCORER, "rule.txt": "0\n"}
    config = yaml.safe_load(path.read_text())
    path.write_text(yaml.safe_dump({**config, "sandbox": "docker:replacement"}))
    with pytest.raises(ValueError, match="new epoch"):
        Workspace.open(path)


@pytest.mark.parametrize(
    "settings",
    [
        {"sandbox": "trusted"},
        {"sandbox": "docker:--bad"},
        {"command": "python3 score.py"},
        {"sandbox_files": [".env"]},
        {"sandbox_files": ["../private.txt"]},
        {"sandbox_files": ["*.py"]},
        {"sandbox_files": ["rule.txt"]},
        {"sandbox_files": ["scenario.yaml"]},
        {"sandbox_files": ["tasks.json"]},
        {"sandbox_files": ["missing.py"]},
        {"editable": ["*.json"]},
    ],
)
def test_refuse_unsafe_sandbox_settings_before_initialization(tmp_path, settings):
    path = scenario(tmp_path, **settings)
    with pytest.raises(ValueError):
        Workspace.open(path)
    assert not (tmp_path / ".evokit").exists()


def test_trusted_adapter_cannot_ignore_sandbox_or_partial_settings(tmp_path):
    path = scenario(tmp_path)
    config = yaml.safe_load(path.read_text())
    with pytest.raises(ValueError):
        CommandScenario(tmp_path, config)
    for key in ("sandbox", "sandbox_files"):
        path.write_text(yaml.safe_dump({k: v for k, v in config.items() if k != key}))
        with pytest.raises(ValueError):
            Workspace.open(path)


@pytest.mark.parametrize(
    "reply", ["[]", "invalid", '{"outcome":1,"reason":"ok","trace_path":"private.txt"}']
)
def test_reject_bad_output_and_host_trace_paths(tmp_path, monkeypatch, reply):
    monkeypatch.setattr("evokit.sandbox_scenario.run_process", lambda *a, **kw: reply)
    with closing(Workspace.open(scenario(tmp_path))) as workspace:
        status = workspace.launch(workspace.current(), smoke=True, wait=True)
        assert status["errors"] == 2
        assert all(r["trace_path"] is None for r in workspace.results(status["run_id"]))
