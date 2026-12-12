"""Paired strategy trials with a deterministic worker and local scorers."""

import json
from contextlib import closing
from dataclasses import asdict

import pytest
from test_managed_meta import plan

from evokit import Meta, TaskRun, Workspace
from evokit.practice import PracticeScenario
from evokit.scenario import StageCache
from evokit.storage import digest


def case(index=0):
    return {
        "goal": f"Format ticket {index}",
        "inputs": {"input.txt": f"ticket-{index}"},
        "plan": {"deliverables": ["reply.txt"], "criteria": ["Use the required format"]},
        "suite": {
            "checks": [
                {
                    "name": "private check",
                    "criterion": "Use the required format",
                    "op": "exact",
                    "file": "reply.txt",
                    "expected": f"Answer {index}",
                }
            ],
            "limitations": [],
        },
    }


def draft(request):
    return {"files": {"reply.txt": "Answer 0"}}


def checkout(root, instructions=""):
    root.mkdir(exist_ok=True)
    (root / "strategy.json").write_text(json.dumps({"instructions": instructions}))
    return root


def test_replay_matches_live_draft_and_withholds_private_controls(tmp_path):
    requests = []
    archive = [case(), case(1)]

    def worker(request):
        if request["role"] == "planner":
            return case()["plan"]
        requests.append(request)
        return draft(request) if "strategy" in request else {"files": {"reply.txt": "wrong"}}

    TaskRun(tmp_path / "live", worker).run(case()["goal"], inputs=case()["inputs"])
    scenario = PracticeScenario(archive, worker, tmp_path / "dispatch")
    assert scenario.editable == ("strategy.json",)
    task, other = scenario.tasks()
    archive[0]["suite"]["checks"][0]["expected"] = "changed"
    archive[0]["inputs"].clear()
    failed = scenario.run_and_score(checkout(tmp_path), task)
    assert failed.outcome is False and failed.cost == {"calls": 1} and failed.seconds == 1
    assert requests[0] == {**requests[1], "step_id": requests[0]["step_id"]}
    assert "strategy" not in requests[1]

    advice = "Check the required ticket format."
    passed = scenario.run_and_score(checkout(tmp_path, advice), task)
    assert passed.outcome is True and passed.output is None
    assert requests[-1]["strategy"] == {"instructions": advice, "version": digest(advice)}
    assert len({request["step_id"] for request in requests}) == 3
    sent = json.dumps(requests)
    for private in (task.id, other.id, "private check", "Answer 0", "ticket-1", "confirmation"):
        assert private not in sent
    assert "Answer" not in json.dumps([asdict(task), asdict(passed), scenario.execution_config])


def test_independent_repeats_and_durable_replies(tmp_path):
    requests = []

    def worker(request):
        requests.append(request)
        return draft(request)

    directory = tmp_path / "receipts"
    cache = StageCache(tmp_path / "cache")
    root = checkout(tmp_path / "version")
    for _ in range(2):
        scenario = PracticeScenario([case()], worker, directory)
        for repeat in (0, 1):
            result = scenario.run_replay(root, scenario.tasks()[0], cache, repeat)
            assert result.outcome
    assert len(requests) == len({r["step_id"] for r in requests}) == 2


def test_workspace_smoke_and_paired_samples_never_share_dispatches(tmp_path):
    calls = []

    def worker(request):
        calls.append(request["step_id"])
        return draft(request)

    archive = [case(i) for i in range(12)]
    scenario = PracticeScenario(archive, worker, tmp_path / "receipts")
    root = checkout(tmp_path / "workspace")
    with closing(Workspace(root, scenario)) as workspace:
        count = workspace.initialize(seed=7)["counts"]["selection"]
        workspace.launch(workspace.current(), split="selection", smoke=True, wait=True)
        workspace.launch(workspace.current(), split="selection", repeats=2, wait=True)
        assert len(set(calls)) == len(calls) == min(count, 2) + 2 * count
    changed = PracticeScenario(archive, worker, tmp_path / "receipts", worker_version="updated")
    with closing(Workspace(root, changed)) as workspace, pytest.raises(ValueError, match="changed"):
        workspace.initialize(seed=7)


def test_trusted_evaluator_gets_detached_case_and_only_boolean_judgments(tmp_path):
    original = case()
    original.pop("suite")

    def evaluate(record, files):
        assert record == original and record is not original
        record["inputs"].clear()
        return files.pop("reply.txt") == "Answer 0"

    scenario = PracticeScenario([original], draft, tmp_path, evaluator=evaluate)
    for _ in range(2):
        assert scenario.run_and_score(checkout(tmp_path), scenario.tasks()[0]).outcome
        assert original["inputs"] == case()["inputs"]
    invalid = PracticeScenario([original], draft, tmp_path, evaluator=lambda record, files: 1)
    assert scenario.execution_config != invalid.execution_config
    with pytest.raises(ValueError, match="evaluation failed"):
        invalid.run_and_score(tmp_path, invalid.tasks()[0])


@pytest.mark.parametrize("omit_checks", [True, False])
def test_generated_suite_cannot_pass_with_missing_evidence(tmp_path, omit_checks):
    record = case()
    record["suite"]["limitations"].append("Manual review required")
    if omit_checks:
        record["suite"]["checks"].clear()
    scenario = PracticeScenario([record], draft, tmp_path)
    assert scenario.run_and_score(checkout(tmp_path), scenario.tasks()[0]).outcome is False


def test_rejects_duplicates_bad_plans_and_programs_even_with_custom_scorer(tmp_path):
    first = case()
    second = case(1)
    second.update(goal=first["goal"], inputs=first["inputs"])
    for records in (
        [],
        [first, second],
        [{k: v for k, v in first.items() if k != "suite"}],
        [{**first, "plan": {**first["plan"], "deliverables": ["*.txt"]}}],
        [{**first, "inputs": {"../secret.txt": "contents"}}],
        [{**first, "command": "unexpected"}],
    ):
        with pytest.raises(ValueError):
            PracticeScenario(records, draft, tmp_path)
    first["plan"]["deliverables"] = ["solve.py"]
    first["suite"]["checks"][0].update(file="solve.py", op="program_json", stdin=1)
    with pytest.raises(ValueError):
        PracticeScenario([first], draft, tmp_path, evaluator=lambda record, files: True)


@pytest.mark.parametrize(
    "text",
    [
        '{"instructions":"a","instructions":"b"}',
        '{"instructions":"   "}',
        '{"instructions":"a","command":["cmd"]}',
        json.dumps({"instructions": "a" * 4097}),
    ],
)
def test_invalid_strategy_stops_before_dispatch(tmp_path, text):
    (tmp_path / "strategy.json").write_text(text)
    directory = tmp_path / "calls"
    scenario = PracticeScenario([case()], draft, directory)
    with pytest.raises(ValueError):
        scenario.run_and_score(tmp_path, scenario.tasks()[0])
    assert not directory.exists()


def test_unresolved_call_is_not_repeated_or_exposed(tmp_path):
    calls = []

    def worker(request):
        calls.append(request["step_id"])
        raise TimeoutError("private provider message")

    scenario = PracticeScenario([case()], worker, tmp_path / "calls")
    for _ in range(2):
        with pytest.raises(ValueError, match="Practice call") as exc:
            scenario.run_and_score(checkout(tmp_path), scenario.tasks()[0])
        assert "private" not in str(exc.value)
    assert len(calls) == 1


@pytest.mark.parametrize(
    "reply",
    [
        {"files": {"wrong.txt": "output"}},
        {"files": {"reply.txt": "Answer 0"}, "passed": True},
        {"files": {"reply.txt": "bad\0text"}},
    ],
)
def test_malformed_worker_cannot_be_scored_as_a_baseline_loss(tmp_path, reply):
    scenario = PracticeScenario([case(i) for i in range(8)], lambda r: reply, tmp_path / "calls")
    with closing(Workspace(checkout(tmp_path / "root"), scenario)) as workspace:
        workspace.initialize(seed=7)
        result = Meta(workspace).start(plan(), min_proposals=1)
        assert result["phase"] == "blocked" and result["reason"] == "invalid_arm"


def test_strategy_guard_requires_strict_gain_without_per_task_regressions(tmp_path):
    scenario = PracticeScenario([case(i) for i in range(3)], draft, tmp_path)

    def rows(*scores):
        return [
            {
                "task_id": task.id,
                "group": task.group,
                "repeat": repeat,
                "outcome": value,
                "seconds": 1,
            }
            for task, values in zip(scenario.tasks(), scores, strict=True)
            for repeat, value in enumerate(values)
        ]

    parent = rows((0, 1), (0, 0), (0, 0))
    unchanged = rows((1, 0), (0, 0), (0, 0))
    mixed = rows((0, 0), (1, 1), (1, 1))
    better = rows((1, 0), (0, 1), (0, 0))
    assert not scenario.secondary_guards(parent, unchanged, [])["passed"]
    assert not scenario.secondary_guards(parent, mixed, [])["passed"]
    assert scenario.secondary_guards(parent, better, []) == {
        "passed": True,
        "metrics": {"net": 0.5, "regressions": 0},
    }
