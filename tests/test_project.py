"""Exercise goal-first integration through actual version checkouts and commands."""

import difflib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from evokit import Project, Task
from evokit.analysis import split_tasks
from evokit.project_cli import run_cli

SOURCE = "def double(number):\n    return number + number + 1\n"
GOOD = SOURCE.replace(" + 1", "")
GOAL = "Return twice each input integer."


def fixture(tmp_path, labels=True):
    project = tmp_path / "shop"
    project.mkdir()
    (project / "arithmetic.py").write_bytes(SOURCE.encode())
    if labels:
        rows = [{"input": n, "expected": 2 * n} for n in range(6)]
        (project / "cases.json").write_text(json.dumps(rows))
    return project


def candidate(request, replacement=GOOD):
    assert request["role"] == "improver"
    assert request["files"] == {"arithmetic.py": SOURCE}
    assert "expected" not in str(request["failures"])
    diff = difflib.unified_diff(
        SOURCE.splitlines(True), replacement.splitlines(True), "a/arithmetic.py", "b/arithmetic.py"
    )
    return {
        "candidates": [
            {
                "patch": "".join(diff),
                "proposal": {
                    "targets": ["arithmetic.py"],
                    "mechanism": "Correct the arithmetic rule for all values.",
                    "predicted_effect": 2,
                    "falsification": "No positive net gain.",
                    "prior": {"attempt": None, "difference": "First change to this shared rule."},
                },
            }
        ]
    }


def approve(request):
    assert request["role"] == "reviewer"
    assert request["proposals"][0]["changes"][0]["before"] == SOURCE
    return {
        "approvals": [
            {
                "proposal_id": request["proposals"][0]["id"],
                "rationale": "The same arithmetic rule applies to every input.",
            }
        ]
    }


def test_offline_cli_demo(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "evokit", "demo"],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        check=True,
    )
    report = json.loads(result.stdout)
    assert report["source_unchanged"] and report["metrics"]["adoptions"] == 1
    assert report["metrics"]["confirmation"]["rate"] == 1
    assert list(tmp_path.iterdir()) == []


def test_preview_reads_only_and_explains_missing_evidence(tmp_path):
    project = fixture(tmp_path, labels=False)
    (project / "arithmetic.py").write_text("raise RuntimeError('untrusted')\n" + SOURCE)
    result = run_cli(["evolve", GOAL, "--project", str(project)])
    assert result["phase"] == "needs_input" and result["request"]["role"] == "case_designer"
    assert result["predict"][-1] == "arithmetic.py:double"
    assert list(project.iterdir()) == [project / "arithmetic.py"]
    with pytest.raises(ValueError, match="eligible"):
        Project.inspect(project, GOAL, editable=["tests/*"])
    with pytest.raises(ValueError, match="metric"):
        Project.inspect(project, GOAL, metric="magic")
    (project / "cases.json").write_text('[{"input": 2, "expected": 4}]')
    plan = Project.inspect(project, GOAL)
    assert plan.run(tmp_path / "denied")["phase"] == "needs_input"
    assert not (tmp_path / "denied").exists()


def test_malformed_labels_do_not_trigger_synthetic_replacement(tmp_path):
    project = fixture(tmp_path, labels=False)
    row = '{"input": "secret-value", "expected_ids": [1]}\n'
    (project / "queries.jsonl").write_text(row * 3)
    (project / "menu.json").write_text('["ordinary", "support"]')
    args = ["evolve", "提高Hit@5", "--project", str(project)]
    state = tmp_path / "trial"
    result = run_cli([*args, "--state", str(state), "--execute"])
    assert result["phase"] == "needs_input" and "request" not in result
    assert not state.exists() and "secret-value" not in str(result)
    assert "queries.jsonl — Duplicate input or case id on row 2" in result["discovery"]["warnings"]
    assert "request" in run_cli([*args, "--design"])
    rows = [{"input": i, "expected_ids": [i]} for i in range(3)]
    (project / "cases.json").write_text(json.dumps(rows))
    plan = Project.inspect(project, "提高Hit@5")
    assert not plan.missing
    state.mkdir()
    staged = plan._stage(state, 1.2).parent
    assert (staged / "menu.json").exists()
    assert not (staged / "queries.jsonl").exists() and not (staged / "cases.json").exists()


def test_ranked_evidence_and_explicit_bounds(tmp_path):
    project = fixture(tmp_path, labels=False)
    rows = [{"query": str(i), "expected_ids": [i]} for i in range(5)]
    path = project / "queries.json"
    path.write_text(json.dumps(rows))
    assert Project.inspect(project, "Improve retrieval").missing
    plan = Project.inspect(project, "提高Hit@5")
    assert plan.preview()["metric"] == "hit@5"
    assert not plan.missing
    with pytest.raises(ValueError, match="at least"):
        plan.run(tmp_path / "denied", budget=1)
    assert not (tmp_path / "denied").exists()


def test_bundled_retrieval_project_needs_only_a_goal():
    project = Path(__file__).resolve().parents[1] / "examples" / "retrieval"
    result = run_cli(["evolve", "提高检索 Hit@5", "--project", str(project)])
    assert result["phase"] == "planned" and result["metric"] == "hit@5"
    assert result["counts"] == {"diagnosis": 5, "selection": 5, "confirmation": 2}
    assert result["editable"] == ["rank.py"] and result["predict"][-1] == "rank.py:rank"
    assert "expected_ids" not in str(result)


def test_stepwise_cli_stages_then_resumes_without_replaying(tmp_path):
    project = fixture(tmp_path)
    state = tmp_path / "trial"
    start = [
        "evolve",
        GOAL,
        "--project",
        str(project),
        "--state",
        str(state),
        "--latency-ratio",
        "8",
    ]
    start.extend(["--max-generations", "1"])
    preview = run_cli(start)
    assert preview["phase"] == "planned" and not state.exists()
    result = run_cli([*start, "--execute"])
    assert result["phase"] == "propose"
    assert result["request"]["response_schema"]["properties"]["candidates"]["maxItems"] == 1
    assert not (state / "scenario" / "cases.json").exists()
    assert result["calibration"]["controls"] == {"positive": 6, "negative": 6}
    resume = ["evolve", "--resume", str(state)]
    assert run_cli(resume)["request"] == result["request"]
    payload = tmp_path / "reply.json"
    payload.write_text(json.dumps(candidate(result["request"])))
    submit = [*resume, "--step-id", result["step_id"], "--reply", str(payload)]
    with pytest.raises(ValueError, match="execute"):
        run_cli(submit)
    review = run_cli([*submit, "--execute"])
    assert review["phase"] == "review"
    with pytest.raises(ValueError, match="Stale"):
        run_cli([*submit, "--execute"])
    payload.write_text(json.dumps(approve(review["request"])))
    final = run_cli([*resume, "--step-id", review["step_id"], "--reply", str(payload), "--execute"])
    assert final["phase"] == "stopped"
    assert final["metrics"]["adoptions"] == 1
    assert (Path(final["artifacts"]) / "arithmetic.py").read_bytes() == GOOD.encode()
    assert final["changed"] == ["arithmetic.py"] and "+    return number + number" in final["patch"]
    assert (project / "arithmetic.py").read_bytes() == SOURCE.encode()
    assert run_cli([*resume, "--execute"])["metrics"] == final["metrics"]
    with pytest.raises(ValueError, match="exists"):
        run_cli([*start, "--execute"])
    (state / "contract.json").write_text("{}")
    with pytest.raises(ValueError, match="settings changed"):
        run_cli(resume)


@pytest.mark.parametrize("regression", [False, True])
def test_tie_or_confirmation_loss_never_changes_the_base(tmp_path, regression):
    project = fixture(tmp_path)
    if regression:
        splits = split_tasks([Task(str(n), {}) for n in range(6)], seed=41, stratified=False)
        rows = [
            {"id": str(n), "input": n, "expected": 2 * n + int(str(n) in splits["confirmation"])}
            for n in range(6)
        ]
        (project / "cases.json").write_text(json.dumps(rows))
    plan = Project.inspect(project, GOAL)
    change = GOOD if regression else SOURCE.replace(" + 1", " + 2")
    result = plan.run(
        tmp_path / "trial",
        agent=lambda req: candidate(req, change),
        reviewer=approve,
        latency_ratio=8,
    )
    assert result["phase"] == "stopped"
    assert result["metrics"]["confirmation"]["decisions"] == int(regression)
    assert result["metrics"]["adoptions"] == 0 and result["patch"] == ""
    assert (project / "arithmetic.py").read_bytes() == SOURCE.encode()


def test_broken_command_never_reaches_proposal(tmp_path):
    project = fixture(tmp_path)
    plan = Project.inspect(project, GOAL, predict=[sys.executable, "-c", "print('bad json')"])
    result = plan.run(tmp_path / "trial", agent=lambda _: pytest.fail("unready"))
    assert result["phase"] == "calibration_failed"
    assert result["calibration"]["checks"]["dry_run"]["status"] == "fail"
    assert not (tmp_path / "trial" / "project.json").exists()


def test_generate_and_review_from_goal_then_measure(tmp_path, monkeypatch):
    project = fixture(tmp_path, labels=False)
    paths = [
        "evolve",
        GOAL,
        "--execute",
        "--project",
        str(project),
        "--state",
        str(tmp_path / "trial"),
        "--latency-ratio",
        "8",
    ]
    paths.extend(["--max-generations", "1"])
    rows = [{"input": n, "expected": 2 * n} for n in range(5)]
    roles = []

    def worker(request):
        roles.append(request["role"])
        if request["role"] == "case_designer":
            return {"cases": rows}
        return candidate(request)

    def judge(request):
        roles.append(request["role"])
        if request["role"] == "case_reviewer":
            assert "cases" not in request and "expected" not in request
            return {"approved": True, "answers": [n * 2 for n in request["inputs"]]}
        return approve(request)

    monkeypatch.setattr(
        "evokit.project_cli._agent", lambda opts, reviewer=False: judge if reviewer else worker
    )
    report = run_cli(paths)
    assert roles == ["case_designer", "case_reviewer", "improver", "reviewer"]
    assert report["metrics"]["adoptions"] == 1
    assert report["design"]["agreed"] == 5
    assert Project.resume(tmp_path / "trial")["calibration"]["evidence"] == "reviewed_synthetic"


def test_existing_pytest_assertions_supply_the_score(tmp_path):
    project = fixture(tmp_path, labels=False)
    (project / "test_double.py").write_text(
        "from arithmetic import double\n"
        + "".join(f"def test_{n}():\n    assert double({n}) == {2 * n}\n" for n in range(3))
    )
    plan = Project.inspect(project, GOAL)
    assert plan.metric == "pytest" and plan.editable == ["arithmetic.py"]
    initial = plan.run(tmp_path / "trial")
    assert initial["phase"] == "propose" and initial["request"]["failures"]
    assert initial["calibration"]["controls"] == {"positive": 1, "negative": 1}
    assert "test_double.py" not in json.dumps(initial["request"])


def test_private_design_and_project_state_do_not_become_new_benchmarks(tmp_path):
    project = fixture(tmp_path, labels=False)
    state = project / "trial"
    args = ["evolve", GOAL, "--project", str(project), "--execute", "--state", str(state)]
    draft = run_cli(args)
    assert draft["phase"] == "needs_designer"
    rows = [{"input": i, "expected": i * 2} for i in range(3)]
    path = project / ".trial-design" / "cases.json"
    path.write_text(json.dumps(rows))
    assert run_cli(args)["phase"] == "draft"
    state.mkdir()
    (state / ".evokit-project").touch()
    (state / "cases.json").write_text(json.dumps(rows))
    preview = run_cli(["evolve", GOAL, "--project", str(project)])
    assert preview["cases"] == 0 and preview["phase"] == "needs_input"
    normalized = Project.inspect(
        project, GOAL, predict=[sys.executable, str(project / "arithmetic.py")]
    )
    assert normalized.predict[1] == "arithmetic.py"


def test_prior_public_feedback_reaches_following_generation(tmp_path):
    plan = Project.inspect(fixture(tmp_path), GOAL)

    def improve(request):
        assert request["response_schema"]["properties"]["candidates"]["maxItems"] == 1
        if request["generation"] == 1:
            return candidate(request, SOURCE.replace(" + 1", " + 2"))
        assert request["comparisons"][0]["net"] == 0
        assert not request["comparisons"][0]["adopted"]
        assert request["prior_attempts"][0]["targets"] == ["arithmetic.py"]
        return candidate(request)

    result = plan.run(
        tmp_path / "trial", agent=improve, reviewer=approve, max_generations=2, latency_ratio=8
    )
    assert [c["adopted"] for c in result["metrics"]["comparisons"]] == [False, True]
