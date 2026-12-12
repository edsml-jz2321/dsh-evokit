"""Exercise the offline example through ordinary jobs and real paired META runs."""

import runpy
from pathlib import Path

from test_auto import GOAL, respond

from evokit import AutoRun, StrategyLibrary, StrategyTrainer
from evokit.analysis import split_tasks
from evokit.practice import PracticeScenario

DEMO = runpy.run_path(str(Path(__file__).resolve().parents[1] / "examples" / "strategy_loop.py"))


def test_correction_promoted_and_reused_by_a_new_job(tmp_path):
    drafts = []

    def observe(request):
        if request["role"] == "worker":
            drafts.append(request)
        return DEMO["writer"](request)

    result = DEMO["run"](tmp_path, observe)
    assert result["training"] == "promoted"
    assert result["selection_net"] > 0
    assert result["confirmation_net"] > 0
    assert result["experiences"] == 2
    assert (result["first_attempts"], result["next_attempts"]) == (2, 1)

    library = StrategyLibrary(tmp_path / "pool", "reports")
    first, second = library.experiences()
    assert first["phase"] == second["phase"] == "accepted"
    assert first["failures"] == [DEMO["CORRECTION"]]
    assert second["failures"] == []
    assert first["job_id"] != second["job_id"]
    assert first["strategy_version"] != second["strategy_version"] == library.current()["version"]
    assert first["files"] == {"report.txt": "apple\npear\nplum\n"}
    assert second["files"] == {"report.txt": "earth\nmars\nvenus\n"}

    cases = DEMO["practice_cases"]()
    assert len({case["goal"] for case in cases} | {first["goal"], second["goal"]}) == 14
    first_drafts = [req for req in drafts if req["goal"] == first["goal"]]
    assert len(first_drafts) == 2
    assert all("strategy" not in req for req in first_drafts)
    assert first_drafts[1]["feedback"] == DEMO["CORRECTION"]
    (new_draft,) = [req for req in drafts if req["goal"] == second["goal"]]
    assert new_draft["strategy"] == library.current()
    assert new_draft["strategy"]["instructions"] == DEMO["RULE"]
    assert "feedback" not in new_draft
    assert "experiences" not in new_draft


def test_public_improvement_without_confirmation_keeps_the_old_strategy(tmp_path, monkeypatch):
    # Only the fixture knows the split. Simulate a writer whose improvement
    # works for familiar topics but does not transfer to the remaining ones.
    monkeypatch.setattr("evokit.training.secrets.randbits", lambda bits: 7)
    cases = DEMO["practice_cases"]()
    scenario = PracticeScenario(
        cases,
        DEMO["writer"],
        tmp_path / "fixture",
        evaluator=DEMO["evaluate"],
        evaluator_version=DEMO["EVALUATOR_VERSION"],
    )
    tasks = scenario.tasks()
    goals = {task.id: case["goal"] for task, case in zip(tasks, cases, strict=True)}
    sealed = {goals[key] for key in split_tasks(tasks, seed=7)["confirmation"]}
    assert sealed
    seen = {goal: set() for goal in sealed}
    ordinary = []

    def overfit(request):
        if request["role"] == "worker":
            goal = request["goal"]
            if goal in sealed:
                seen[goal].add("strategy" in request)
                request = {k: v for k, v in request.items() if k != "strategy"}
            elif goal not in goals.values():
                ordinary.append(request)
        return DEMO["writer"](request)

    library = StrategyLibrary(tmp_path / "pool", "reports")
    previous = library.current()
    result = DEMO["run"](tmp_path, overfit)
    assert result["training"] == "retained"
    assert result["reason"] == "confirmation"
    assert result["selection_net"] > 0
    assert result["confirmation_net"] == 0
    assert all(arms == {False, True} for arms in seen.values())
    assert library.current() == previous
    assert (result["first_attempts"], result["next_attempts"]) == (2, 2)
    assert len(ordinary) == 4
    assert all("strategy" not in request for request in ordinary)
    first, second = library.experiences()
    assert first["strategy_version"] == second["strategy_version"] == previous["version"]
    assert second["failures"] == [DEMO["CORRECTION"]]


def test_external_benchmark_uses_prior_automatic_feedback_without_reusing_exposed_cases(tmp_path):
    library = StrategyLibrary(tmp_path / "pool", "catalog")
    job = AutoRun(tmp_path / "catalog", respond, library=library).run(GOAL)
    assert job["phase"] == "accepted"
    previous = library.current()
    seen = []

    def proposer(request):
        seen.extend(request["experiences"])
        return {
            "instructions": "Check numbering before writing the report.",
            "mechanism": "Start with the requested index.",
            "falsification": "Any remaining indexing errors.",
            "predicted_effect": 1,
        }

    def veto(request):
        return {"passed": False, "feedback": "Insufficient generality."}

    trainer = StrategyTrainer(library, DEMO["writer"], proposer, veto, evaluator=DEMO["evaluate"])
    cases = DEMO["practice_cases"]()
    result = trainer.train(cases=cases)
    assert result["phase"] == "retained" and result["reason"] == "review"
    assert [item["goal"] for item in seen] == [GOAL] and seen[0]["failures"]
    assert "files" not in seen[0] and "suite" not in seen[0]
    assert library.current() == previous
    assert trainer.train(cases=cases) == result
    assert len(seen) == 1
    changed = [{**item, "plan": {**item["plan"], "criteria": ["Changed"]}} for item in cases]
    assert trainer.train(cases=changed)["phase"] == "blocked"
    episode = library.experiences()[0]
    exposed = {key: episode[key] for key in ("goal", "inputs", "plan", "suite")}
    fresh = [{**item, "goal": item["goal"] + " Please."} for item in cases]
    assert trainer.train(cases=[exposed, *fresh])["phase"] == "blocked"
    assert len(seen) == 1
