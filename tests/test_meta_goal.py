"""Run META from one goal with fewer than six frozen checks."""

from pathlib import Path

import pytest
from test_auto import POEM, respond

from evokit import AutoRun, EvaluationScenario, Meta
from evokit.analysis import split_tasks

GOAL = "Include each supplied color in palette.txt."
COLORS = ["red", "blue", "green", "orange", "purple"]
APPROVAL = {"passed": True, "feedback": "Checked the proposed files."}


def _palette_agent(calls, *, draft="unknown", revisions=()):
    def agent(request):
        calls.append(request)
        role = request["role"]
        if role == "planner":
            return {"deliverables": ["palette.txt"], "criteria": [GOAL]}
        colors = request["inputs"]["colors.txt"].splitlines()
        if role == "designer":
            return {
                "checks": [
                    {
                        "name": f"Required color {color}",
                        "criterion": GOAL,
                        "file": "palette.txt",
                        "op": "contains",
                        "expected": color,
                    }
                    for color in colors
                ],
                "limitations": [],
            }
        if role == "worker":
            assert request["attempt"] == 1
            return {"files": {"palette.txt": draft}}
        if role == "improver":
            assert "Required color" not in str(request)
            index = request["generation"] - 1
            text = revisions[index] if revisions else " ".join(colors)
            return {
                "files": {"palette.txt": text},
                "mechanism": "Build the palette from source entries.",
                "falsification": "A source color is absent.",
                "predicted_effect": len(colors),
            }
        assert role in {"auditor", "reviewer", "verifier"}
        return APPROVAL

    return agent


def _run(job, count):
    return job.run(GOAL, inputs={"colors.txt": "\n".join(COLORS[:count])})


@pytest.mark.parametrize("count", [3, 4, 5])
def test_small_disjoint_suites_reach_real_confirmation(tmp_path, count):
    job = Meta.for_goal(tmp_path, _palette_agent([]), max_generations=1)
    result = _run(job, count)
    assert result["phase"] == "accepted" and result["mode"] == "meta"
    assert result["evidence"]["level"] == "split" and result["evidence"]["checks"] == count
    assert result["metrics"]["adoptions"] == result["metrics"]["confirmation"]["decisions"] == 1
    assert result["evaluation"]["passed"] == result["evaluation"]["total"] == count
    history = job.status(detail=True)["meta_history"]
    assert {"diagnosis", "control", "evaluate", "confirm"} <= {s["phase"] for s in history}
    assert AutoRun(tmp_path).status() == result


@pytest.mark.parametrize("revision", ["red again", "blue", "unknown"])
def test_paired_tie_or_regression_keeps_the_incumbent(tmp_path, revision):
    agent = _palette_agent([], draft="red", revisions=[revision])
    result = _run(Meta.for_goal(tmp_path, agent, max_generations=1), 2)
    assert result["phase"] == "review" and result["evidence"]["level"] == "paired"
    assert result["metrics"]["proposals"] == 1
    assert result["metrics"]["adoptions"] == result["metrics"]["confirmation"]["decisions"] == 0
    assert (Path(result["output"]) / "palette.txt").read_text() == "red"
    assert [check["passed"] for check in result["evaluation"]["checks"]] == [True, False]


@pytest.mark.parametrize("limit, phase", [(1, "review"), (2, "accepted")])
def test_paired_gain_becomes_the_next_base_within_budget(tmp_path, limit, phase):
    calls = []
    revisions = ["red", "red blue"]
    agent = _palette_agent(calls, revisions=revisions)
    job = Meta.for_goal(tmp_path, agent, max_generations=limit)
    result = _run(job, 2)
    assert result["phase"] == phase and result["generation"] == limit
    assert result["metrics"]["proposals"] == result["metrics"]["adoptions"] == limit
    assert result["metrics"]["confirmation"]["decisions"] == 0
    assert result["evaluation"]["passed"] == limit
    bases = [r["files"]["palette.txt"] for r in calls if r["role"] == "improver"]
    assert bases == ["unknown", "red"][:limit]
    if limit == 2:
        second = [r for r in calls if r["role"] == "improver"][1]
        assert "predicted +2 and scored +1" in second["feedback"]
    assert (Path(result["output"]) / "palette.txt").read_text() == revisions[limit - 1]
    phases = [event["phase"] for event in job.status(detail=True)["meta_history"]]
    assert "evaluate" in phases and "confirm" not in phases


def test_paired_reviewer_can_block_a_passing_revision(tmp_path):
    def judge(request):
        if request["role"] == "reviewer":
            assert request["context"]["after"] == {"palette.txt": "red"}
            return {"passed": False, "feedback": "Unrelated modification."}
        return APPROVAL

    job = Meta.for_goal(tmp_path, _palette_agent([]), judge, max_generations=1)
    result = _run(job, 1)
    assert result["phase"] == "review" and result["metrics"]["adoptions"] == 0
    assert result["evaluation"]["passed"] == 0
    assert (Path(result["output"]) / "palette.txt").read_text() == "unknown"


def test_recovered_paired_review_does_not_repeat_calls(tmp_path):
    calls = []

    def judge(request):
        calls.append(request)
        if request["role"] == "reviewer":
            raise TimeoutError
        return APPROVAL

    agent = _palette_agent(calls)
    with pytest.raises(TimeoutError):
        _run(Meta.for_goal(tmp_path, agent, judge), 1)
    job = Meta.for_goal(tmp_path, agent, judge)
    pending = job.status()
    with pytest.raises(ValueError, match="Unresolved call"):
        job.resume()
    job.resolve(pending["step_id"], APPROVAL)
    result = job.resume()
    assert result["phase"] == "accepted" and result["metrics"]["adoptions"] == 1
    assert job.resume() == result
    roles = [r["role"] for r in calls]
    assert roles.count("worker") == roles.count("improver") == roles.count("reviewer") == 1


def test_unscored_goal_requires_human_judgment(tmp_path):
    job = Meta.for_goal(tmp_path, respond)
    result = job.run(POEM)
    assert result["mode"] == "meta" and result["phase"] == "review"
    assert result["evidence"]["level"] == "unscored" and result["evidence"]["checks"] == 0
    assert result["actions"] == ["accept", "reject"] and result["evidence"]["reason"]


def test_negative_confirmation_keeps_the_original_and_reports_only_public_scores(
    tmp_path, monkeypatch
):
    # Arrange a change which fixes selection but drops the single reserved color.
    monkeypatch.setattr("evokit.auto.secrets.randbits", lambda _: 17)
    inputs = {"colors.txt": "\n".join(COLORS[:3])}
    client = _palette_agent([])
    plan = client({"role": "planner"})
    suite = client({"role": "designer", "inputs": inputs})
    tasks = EvaluationScenario(plan, inputs, suite).tasks()
    (reserved,) = split_tasks(tasks, seed=17)["confirmation"]
    hidden = next(
        color for color, task in zip(COLORS[:3], tasks, strict=True) if task.id == reserved
    )
    other = " ".join(color for color in COLORS[:3] if color != hidden)
    agent = _palette_agent([], draft=hidden, revisions=[other])
    state = _run(Meta.for_goal(tmp_path, agent, max_generations=1), 3)
    assert state["phase"] == "review"
    assert state["metrics"]["confirmation"] == {"decisions": 1, "rate": 0}
    assert state["metrics"]["adoptions"] == 0
    (comparison,) = state["metrics"]["comparisons"]
    assert comparison["fixes"] == 1 and comparison["breaks"] == 0
    assert comparison["net"] == 1 and not comparison["adopted"]
    assert hidden not in str(comparison) and reserved not in str(comparison)
    assert (Path(state["output"]) / "palette.txt").read_text() == hidden


def test_paired_reviewed_snapshot_cannot_be_swapped(tmp_path):
    def judge(request):
        if request["role"] == "reviewer":
            from evokit.storage import digest

            snapshot = digest(request["context"]["after"])
            (tmp_path / "paired" / f"{snapshot}.json").write_text("{}")
        return APPROVAL

    job = Meta.for_goal(tmp_path, _palette_agent([]), judge)
    with pytest.raises(ValueError, match="snapshot changed"):
        _run(job, 1)
    assert job.status()["metrics"]["adoptions"] == 0
    assert not list(tmp_path.glob("result-*"))


def test_previously_disclosed_suite_never_supplies_blind_confirmation(tmp_path):
    def agent(request):
        if request["role"] == "worker":
            if request["attempt"] == 1:
                raise TimeoutError
            return {"files": {"palette.txt": "missing"}}
        return _palette_agent([])(request)

    job = Meta.for_goal(tmp_path, agent)
    with pytest.raises(TimeoutError):
        _run(job, 3)
    # Reproduce a retained job interrupted between a TaskRun retry and its
    # outer checkpoint. The retry already received full-suite feedback.
    job.resolve(job.status()["step_id"], {"files": {"palette.txt": "missing"}})
    draft = job._task.resume()
    job._task.decide(draft["step_id"], passed=False, feedback="All checks failed.")
    result = job.resume()
    assert result["phase"] == "accepted"
    assert result["evidence"]["level"] == "paired"
    assert result["metrics"]["confirmation"]["decisions"] == 0
    assert not (tmp_path / "experiment").exists()
