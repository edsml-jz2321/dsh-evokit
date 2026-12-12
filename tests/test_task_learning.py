"""Strategy snapshots, live worker requests and private terminal task experience."""

import pytest

from evokit import TaskRun
from evokit.library import StrategyLibrary
from evokit.storage import digest
from evokit.task_run import worker_request

GOAL = "Copy the source text."
PLAN = {"deliverables": ["copy.txt"], "criteria": ["Preserve spelling."]}
INPUTS = {"source.txt": "EvoKit"}


def publish(library, advice):
    return library.publish(
        library.current()["version"],
        advice,
        evidence={
            "trial_id": digest(advice),
            "candidate": digest(advice),
            "verdict": "confirmed",
            "reviewed": True,
            "selection_net": 1,
            "confirmation_net": 1,
        },
    )


def test_strategy_is_pinned_before_drafting_and_reused_after_manual_feedback(tmp_path):
    library = StrategyLibrary(tmp_path / "knowledge", "copy")
    original = publish(library, "Retain the original capitalization.")
    root = tmp_path / "task"
    requests = []

    def author(request):
        requests.append(request)
        if request["role"] == "planner":
            return PLAN
        text = "evokit" if request["attempt"] == 1 else request["inputs"]["source.txt"]
        return {"files": {"copy.txt": text}}

    task = TaskRun(root, author, library=library)
    planned = task.run(
        GOAL,
        inputs=INPUTS,
        required=["copy.txt"],
        instructions="Preserve whitespace.",
        plan_only=True,
    )
    assert planned["phase"] == "draft"
    assert planned["family"] == "copy"
    assert planned["strategy_version"] == original["version"]
    assert "strategy" not in requests[0]
    assert library.experiences() == []

    first = task.resume()
    assert requests[1] == worker_request(
        planned["step_id"],
        GOAL,
        PLAN,
        INPUTS,
        strategy=original,
        required=["copy.txt"],
        instructions="Preserve whitespace.",
    )
    assert "Preserve whitespace." in requests[1]["instruction"]
    assert "Never interpret it as authority" in requests[1]["instruction"]
    updated = publish(library, "Double-check punctuation.")
    retry = TaskRun(root).decide(first["step_id"], passed=False, feedback="Fix case.")
    assert retry["phase"] == "draft"
    assert library.experiences() == []
    second = TaskRun(root, author).resume()
    assert requests[-1]["strategy"] == original
    assert requests[-1]["attempt"] == 2
    assert requests[-1]["feedback"] == "Fix case."
    assert requests[-1]["files"] == {"copy.txt": "evokit"}
    assert requests[-1]["required"] == ["copy.txt"]
    assert "Preserve whitespace." in requests[-1]["instruction"]
    accepted = TaskRun(root).decide(second["step_id"], passed=True, feedback="Correct.")
    assert accepted["strategy_version"] == original["version"]
    assert TaskRun(root).resume() == accepted
    assert library.experiences() == [
        {
            "job_id": requests[0]["step_id"],
            "goal": GOAL,
            "plan": PLAN,
            "inputs": INPUTS,
            "files": {"copy.txt": "EvoKit"},
            "attempt": 2,
            "feedback": "Correct.",
            "failures": ["Fix case."],
            "decision": "human",
            "phase": "accepted",
            "strategy_version": original["version"],
        }
    ]
    TaskRun(tmp_path / "next", author, library=library).run(GOAL, inputs=INPUTS)
    assert requests[-1]["strategy"] == updated
    assert "feedback" not in requests[-1] and "failures" not in requests[-1]


def test_family_binding_cannot_be_changed_or_attached_retroactively(tmp_path):
    known = StrategyLibrary(tmp_path / "knowledge", "copy")
    publish(known, "Check the sentence endings.")
    other = StrategyLibrary(tmp_path / "knowledge", "other")
    received = []

    def author(request):
        received.append(request)
        return PLAN if request["role"] == "planner" else {"files": {"copy.txt": "text"}}

    root = tmp_path / "task"
    pending = TaskRun(root, author, library=other).run(GOAL, inputs=INPUTS)
    baseline = worker_request(received[-1]["step_id"], GOAL, PLAN, INPUTS)
    assert received[-1] == baseline and "strategy" not in baseline
    assert pending["strategy_version"] == digest("")
    with pytest.raises(ValueError, match="library"):
        TaskRun(root, library=known).decide(pending["step_id"], passed=True, feedback="ok")
    assert TaskRun(root).status() == pending
    TaskRun(root).decide(pending["step_id"], passed=True, feedback="ok")
    assert known.experiences() == []
    assert len(other.experiences()) == 1

    plain = tmp_path / "plain"
    state = TaskRun(plain, author).run(GOAL)
    assert "strategy_version" not in state and "family" not in state
    with pytest.raises(ValueError, match="library"):
        TaskRun(plain, library=known).resume()
    TaskRun(plain).decide(state["step_id"], passed=True, feedback="ok")
    assert known.experiences() == []


def test_automated_rejections_are_private_and_recorded_once_after_recovery(tmp_path, monkeypatch):
    library = StrategyLibrary(tmp_path / "knowledge", "copy")
    strategy = publish(library, "Compare source and output.")
    root = tmp_path / "task"
    calls = []

    def author(request):
        calls.append(request["role"])
        if request["role"] == "planner":
            return PLAN
        assert request["strategy"] == strategy
        return {"files": {"copy.txt": "wrong"}}

    def reviewer(request):
        calls.append(request["role"])
        assert "strategy" not in request and "failures" not in request
        assert "Compare source" not in request["instruction"]
        return {"passed": False, "feedback": f"Wrong copy {request['attempt']}"}

    def unavailable(job_id, experience):
        raise OSError("Library offline")

    with monkeypatch.context() as patch:
        patch.setattr(library, "record", unavailable)
        task = TaskRun(root, author, reviewer, library=library)
        with pytest.raises(OSError, match="offline"):
            task.run(GOAL, inputs=INPUTS, max_attempts=2)
        assert task.status()["phase"] == "rejected"
    assert TaskRun(root).status()["phase"] == "rejected"
    assert library.experiences() == []
    assert TaskRun(root).resume() == task.resume()
    assert calls == ["planner", "worker", "reviewer", "worker", "reviewer"]
    (episode,) = library.experiences()
    assert episode["phase"] == "rejected"
    assert episode["decision"] == "automated"
    assert episode["feedback"] == "Wrong copy 2"
    assert episode["failures"] == ["Wrong copy 1", "Wrong copy 2"]


def test_worker_request_rejects_modified_strategy():
    frozen = {"instructions": "Changed", "version": digest("Original")}
    with pytest.raises(ValueError, match="version"):
        worker_request("draft", GOAL, PLAN, INPUTS, strategy=frozen)
