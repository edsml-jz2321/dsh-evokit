"""Exercise opt-in learning through the public job commands and offline demo."""

import json
import sys
from pathlib import Path

import pytest
from test_auto import DEMO, GOAL, POEM

from evokit import StrategyLibrary
from evokit.jobs_cli import run_cli

ARGV = json.dumps([sys.executable, str(DEMO)])
WORKER = ["--agent", "command", "--command", ARGV, "--sandbox", "trusted"]
REVIEWER = ["--reviewer", "command", "--review-command", ARGV, "--review-sandbox", "trusted"]


def test_auto_learning_and_explicit_cases_wait_for_more_evidence(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    args = ["--family", "catalog", "--library", "pool", *WORKER, *REVIEWER]
    job = run_cli(["auto", GOAL, "--learn", *args])
    assert job["phase"] == "accepted" and job["reviewer"] == "separate"
    assert job["learning"]["phase"] == "waiting" and job["learning"]["available"] == 1
    assert run_cli(["status", "--state", job["state"]]) == job
    (episode,) = StrategyLibrary(tmp_path / "pool", "catalog").experiences()
    assert episode["strategy_version"] == job["strategy_version"]
    case = {key: episode[key] for key in ("goal", "inputs", "plan", "suite")}
    cases = tmp_path / "cases.json"
    with pytest.raises(ValueError, match="--cases"):
        run_cli(["learn", *args, "--cases", str(cases)])
    second = {**case, "goal": GOAL + " in a compact JSON object"}
    cases.write_text(json.dumps([case, second]), encoding="utf-8")
    trial = run_cli(["learn", *args, "--cases", str(cases)])
    assert trial["phase"] == "waiting" and trial["available"] == 2


def test_run_records_human_decision_in_default_family_library(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    job = run_cli(["run", POEM, "--family", "poems", *WORKER])
    library = StrategyLibrary(Path(".evokit/experience"), "poems")
    assert job["phase"] == "review" and library.experiences() == []
    result = run_cli(["decide", "--step-id", job["step_id"], "--accept"])
    assert result["family"] == "poems" and result["phase"] == "accepted"
    (episode,) = library.experiences()
    assert episode["decision"] == "human" and episode["goal"] == POEM
    trial = run_cli(["learn", "--family", "poems", *WORKER, *REVIEWER])
    assert trial["phase"] == "waiting" and trial["available"] == 0


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["auto", GOAL, "--learn", *REVIEWER], "--family"),
        (["auto", GOAL, "--family", "demo", "--learn"], "--reviewer"),
        (["learn", "--family", "demo"], "--reviewer"),
        (["run", GOAL, "--library", "pool"], "--family"),
        (["run", GOAL, "--family", "demo", "--config", "scenario.yaml"], "--config"),
    ],
)
def test_invalid_learning_settings_fail_before_dispatch(tmp_path, monkeypatch, args, message):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match=message):
        run_cli([*args, *WORKER])
    assert not list(tmp_path.rglob("*.jsonl"))


@pytest.mark.parametrize("isolated", ["--sandbox", "--review-sandbox"])
def test_strict_learning_rejects_either_trusted_role(tmp_path, monkeypatch, isolated):
    monkeypatch.chdir(tmp_path)
    args = ["learn", "--family", "demo", "--strict", *WORKER, *REVIEWER]
    args[args.index(isolated) + 1] = "bwrap"
    with pytest.raises(ValueError, match="Strict"):
        run_cli(args)
