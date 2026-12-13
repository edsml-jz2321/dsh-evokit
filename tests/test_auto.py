"""Exercise one-goal jobs through the real TaskRun, META, CLI and journal boundaries."""

import json
import runpy
import sys
from pathlib import Path

import pytest
from test_isolation import available_sandbox

from evokit import AutoRun, Meta
from evokit.jobs_cli import run_cli

DEMO = Path(__file__).resolve().parents[1] / "examples" / "goal_agent.py"
fixture = runpy.run_path(str(DEMO))
GOAL = fixture["CATALOG"]
POEM = fixture["POEM"]
respond = fixture["respond"]


def test_one_goal_creates_frozen_tests_and_really_improves(tmp_path):
    requests = []

    def client(request):
        requests.append(request)
        if request["role"] == "worker":
            assert (tmp_path / "suite.json").is_file()
        return respond(request)

    job = AutoRun(tmp_path, client)
    summary = job.run(GOAL)
    assert summary["phase"] == "accepted" and summary["mode"] == "meta"
    assert summary["metrics"]["adoptions"] == summary["metrics"]["confirmation"]["decisions"] == 1
    # The adoption gate rechecks these rows. Only one experiment was run.
    (comparison,) = summary["metrics"]["comparisons"]
    assert comparison["net"] == comparison["fixes"] == 5
    assert comparison["adopted"] and not comparison["breaks"]
    assert summary["progress"] == [
        {"generation": 1, "passed": 0, "total": 5},
        {"generation": 2, "passed": 5, "total": 5},
    ]
    assert summary["evaluation"]["passed"] == summary["evaluation"]["total"] == 12
    assert summary["reviewer"] == "shared" and summary["actions"] == []
    assert json.loads((Path(summary["output"]) / "catalog.json").read_text())["A"] == 1
    (initial,) = (tmp_path / "draft").glob("draft-*/catalog.json")
    assert json.loads(initial.read_text())["A"] == 0
    assert [r["role"] for r in requests] == [
        "planner",
        "designer",
        "auditor",
        "worker",
        "improver",
        "reviewer",
        "verifier",
    ]
    assert len({r["step_id"] for r in requests}) == len(requests)
    for role in ("worker", "improver", "reviewer", "verifier"):
        request = next(req for req in requests if req["role"] == role)
        assert "Price of product A" not in json.dumps(request)
        assert "suite" not in request.get("context", {})
    assert AutoRun(tmp_path).resume() == summary
    assert json.loads(job.status(detail=True)["files"]["catalog.json"])["L"] == 12
    with pytest.raises(ValueError, match="already started"):
        job.run(GOAL)
    (tmp_path / "suite.json").write_text("{}")
    with pytest.raises(ValueError, match="Frozen"):
        job.status()


def test_no_objective_checks_and_human_approval(tmp_path):
    job = AutoRun(tmp_path, respond)
    waiting = job.run(POEM)
    assert waiting["phase"] == "review" and waiting["actions"] == ["accept", "reject"]
    assert waiting["evaluation"]["total"] == 0
    assert waiting["evaluation"]["limitations"]
    assert not (tmp_path / "experiment").exists()
    output = Path(waiting["output"]) / "poem.txt"
    original = output.read_bytes()
    output.write_bytes(b"modified")
    with pytest.raises(ValueError, match="changed"):
        job.decide(waiting["step_id"], passed=True, feedback="Good")
    output.write_bytes(original)
    accepted = AutoRun(tmp_path).decide(waiting["step_id"], passed=True, feedback="Good")
    assert accepted["phase"] == "accepted" and accepted["decision"] == "human"
    assert accepted["evaluation"] == waiting["evaluation"]
    with pytest.raises(ValueError, match="Stale"):
        job.decide(waiting["step_id"], passed=False, feedback="Too late")


@pytest.mark.parametrize("missing", ["planner", "designer", "worker", "reviewer", "verifier"])
def test_reconciliation_never_reissues_uncertain_calls(tmp_path, missing):
    calls = []

    def worker(req):
        calls.append(req)
        if req["role"] == missing:
            raise TimeoutError("no reply")
        return respond(req)

    job = AutoRun(tmp_path, worker)
    with pytest.raises(TimeoutError):
        job.run(GOAL)
    saved = job.status()
    with pytest.raises(ValueError, match="original operator"):
        AutoRun(tmp_path, worker, binding="different").resume()
    with pytest.raises(ValueError, match="Unresolved call"):
        job.resume()
    with pytest.raises(ValueError, match="Stale"):
        job.resolve("wrong", {})
    job.resolve(saved["step_id"], respond(calls[-1]))
    assert job.resume()["phase"] == "accepted"
    assert len([r for r in calls if r["role"] == missing]) == 1


def test_crash_between_meta_and_outer_checkpoint_adopts_existing_step(tmp_path, monkeypatch):
    calls = []

    def worker(req):
        calls.append(req["role"])
        return respond(req)

    job = AutoRun(tmp_path, worker)
    original = Meta.submit

    def crash(self, *args):
        original(self, *args)
        raise TimeoutError

    with monkeypatch.context() as patch:
        patch.setattr(Meta, "submit", crash)
        with pytest.raises(TimeoutError):
            job.run(GOAL)
    assert AutoRun(tmp_path, worker).resume()["phase"] == "accepted"
    assert calls.count("improver") == calls.count("reviewer") == 1


@pytest.mark.parametrize("invalid", ["audit", "schema"])
def test_unusable_grading_plan_defers_to_operator(tmp_path, invalid):
    calls = []

    def agent(request):
        role = request["role"]
        calls.append(role)
        if role == "auditor" and invalid == "audit":
            return {"passed": False, "feedback": "Unsupported grading assumptions"}
        if role == "designer" and invalid == "schema":
            return {"command": ["unapproved"]}
        return respond(request)

    state = AutoRun(tmp_path, agent).run(GOAL)
    assert calls.count("designer") == 2
    assert state["phase"] == "review" and not state["audit"]["passed"]
    assert state["evaluation"]["total"] == 0 and "improver" not in calls


def test_reviewer_can_veto_proposals_and_blocks_false_acceptance(tmp_path):
    roles = []

    def reviewer(request):
        role = request["role"]
        roles.append(role)
        if role == "reviewer":
            return {"passed": False, "feedback": "Unsupported change"}
        return respond(request)

    state = AutoRun(tmp_path, respond, reviewer).run(GOAL)
    assert state["reviewer"] == "separate" and state["phase"] == "review"
    assert state["metrics"]["adoptions"] == 0 and state["stop_reason"] == "stagnation"
    assert roles == ["auditor", "reviewer", "reviewer"]


def test_small_suite_uses_paired_meta_with_frozen_source(tmp_path):
    def client(request):
        role = request["role"]
        if role == "planner":
            return {"deliverables": ["sorted.txt"], "criteria": ["Sort unique names"]}
        if role == "designer":
            return {
                "checks": [
                    {
                        "op": "sorted_unique",
                        "criterion": "Sort unique names",
                        "file": "sorted.txt",
                        "source": "in.txt",
                        "name": "Private test name",
                    }
                ],
                "limitations": [],
            }
        if role == "worker":
            return {"files": {"sorted.txt": "wrong"}}
        if role == "improver":
            assert "Sort unique names" in request["feedback"]
            assert "Private test name" not in json.dumps(request)
            return {
                "files": {"sorted.txt": "A\nB\n"},
                "mechanism": "Sort unique lines of the input.",
                "predicted_effect": 1,
                "falsification": "Any repeated or missing input line.",
            }
        assert role in {"auditor", "reviewer", "verifier"}
        return {"passed": True, "feedback": "Checked against input"}

    result = AutoRun(tmp_path, client).run("Sort", inputs={"in.txt": "B\nA\nA"})
    assert result["mode"] == "meta" and result["generation"] == 1
    assert result["evidence"]["level"] == "paired"
    assert result["metrics"]["confirmation"]["decisions"] == 0
    assert result["phase"] == "accepted" and result["evaluation"]["passed"] == 1


def test_cli_and_studio_share_visible_job_directories(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    args = [
        "--agent",
        "command",
        "--command",
        json.dumps([sys.executable, str(DEMO)]),
        "--sandbox",
        "trusted",
    ]
    with pytest.raises(ValueError, match="Strict"):
        run_cli(["auto", GOAL, *args, "--strict"])
    with pytest.raises(ValueError, match="isolation|bwrap"):
        run_cli(["auto", GOAL, *args, "--program-sandbox", "trusted"])
    result = run_cli(["auto", POEM, *args])
    location = result["state"]
    assert Path(location).parent == tmp_path.resolve() / ".evokit" / "jobs"
    assert run_cli(["status", "--state", location]) == result
    with pytest.raises(ValueError):
        run_cli(["auto", "--resume", "--state", location, *args, "--max-generations", "2"])
    decision = run_cli(
        ["decide", "--state", location, "--step-id", result["step_id"], "--reject", "Prefer prose"]
    )
    assert decision["phase"] == "rejected"
    assert run_cli(["auto", "--resume", "--state", location, *args]) == decision


def test_isolated_program_goal_enters_real_meta(tmp_path):
    sandbox = available_sandbox("bwrap")

    def agent(request):
        role = request["role"]
        if role == "planner":
            assert "JSON" in request["instruction"]
            return {"deliverables": ["double.py"], "criteria": ["Double the input integer"]}
        if role == "designer":
            return {
                "checks": [
                    {
                        "name": f"Integer {n}",
                        "file": "double.py",
                        "op": "program_json",
                        "criterion": "Double the input integer",
                        "stdin": n,
                        "expected": 2 * n,
                    }
                    for n in range(1, 9)
                ],
                "limitations": [],
            }
        if role == "worker":
            return {"files": {"double.py": "print(0)\n"}}
        if role == "improver":
            return {
                "files": {"double.py": "import json\nprint(json.loads(input())*2)\n"},
                "mechanism": "Multiply the input by two",
                "falsification": "Wrong result",
                "predicted_effect": 3,
            }
        return {"passed": True, "feedback": "Consistent doubling rule"}

    result = AutoRun(tmp_path, agent, sandbox=sandbox, max_generations=1).run("Double an integer")
    assert result["phase"] == "accepted"
    assert result["metrics"]["adoptions"] == 1 and result["evaluation"]["passed"] == 8


def test_large_initial_draft_uses_disjoint_meta_without_full_suite_feedback(tmp_path):
    def agent(request):
        if request["role"] == "worker":
            assert request["attempt"] == 1
            return {"files": {"catalog.json": "x" * (512 * 1024 + 1)}}
        if request["role"] == "improver":
            assert "Price of product" not in json.dumps(request)
        return respond(request)

    state = AutoRun(tmp_path, agent).run(GOAL)
    assert state["mode"] == "meta" and state["evidence"]["level"] == "split"
    assert state["phase"] == "accepted" and state["evaluation"]["passed"] == 12
    assert state["metrics"]["adoptions"] == state["metrics"]["confirmation"]["decisions"] == 1


def test_final_check_evidence_survives_a_lost_verifier(tmp_path, monkeypatch):
    from evokit import EvaluationScenario

    def fail_verify(req):
        if req["role"] == "verifier":
            raise TimeoutError
        return respond(req)

    job = AutoRun(tmp_path, fail_verify)
    with pytest.raises(TimeoutError):
        job.run(GOAL)
    saved = job.status()
    assert saved["phase"] == "verify" and saved["evaluation"]["passed"] == 12
    with pytest.raises(ValueError, match="operator"):
        AutoRun(tmp_path, fail_verify, respond).resume()
    monkeypatch.setattr(EvaluationScenario, "summary", lambda *_: pytest.fail("scored twice"))
    job.resolve(saved["step_id"], {"passed": True, "feedback": "Recovered"})
    assert job.resume()["phase"] == "accepted"


@pytest.mark.parametrize("name", ["report[1].txt", "__pycache__/note.txt", "demo|bar"])
def test_auto_rejects_unusable_plan_before_committing_it(tmp_path, name):
    def agent(request):
        if request["role"] == "planner":
            return {"deliverables": [name], "criteria": ["Check"]}
        return respond(request)

    job = AutoRun(tmp_path, agent)
    with pytest.raises(ValueError, match="portable"):
        job.run(POEM, required=[name])
    assert not (tmp_path / "auto.jsonl").exists()
    with pytest.raises(ValueError, match="portable"):
        job.run(POEM)
    state = job.status()
    assert state["phase"] == "plan"
    job.resolve(state["step_id"], respond({"goal": POEM, "role": "planner"}))
    assert job.resume()["phase"] == "review"


def test_external_active_driver_is_visible(tmp_path):
    def agent(request):
        live = AutoRun(tmp_path).status()
        assert live["running"] and not live["actions"]
        return respond(request)

    assert AutoRun(tmp_path, agent).run(POEM)["phase"] == "review"


def test_strict_offline_agent_uses_declared_action_only(tmp_path):
    sandbox = available_sandbox("bwrap")
    program = """
import json,sys
r=json.load(sys.stdin)
role=r["role"]
if role=="planner":
    answer={"deliverables":["answer.txt"],"criteria":["Count words"]}
elif role=="designer":
    answer={"checks":[],"limitations":["Inspect the count."]}
elif not r["action_results"]:
    answer={"action":{"name":"words","arguments":{"text":r["goal"]}}}
else:
    answer={"files":{"answer.txt":r["action_results"][0]["result"]}}
print(json.dumps(answer))
"""
    counter = "import json,sys;print(json.dumps({'result':str(len(json.load(sys.stdin)['text'].split()))}))"
    policy = {
        "max_actions": 1,
        "tools": {
            "words": {
                "description": "Count words",
                "arguments": {"text": "string"},
                "command": ["python3", "-c", counter],
                "sandbox": sandbox,
            }
        },
    }
    policy_file = tmp_path / "policy.json"
    policy_file.write_text(json.dumps(policy))
    state = run_cli(
        [
            "auto",
            "Two words",
            "--strict",
            "--tools",
            str(policy_file),
            "--agent",
            "command",
            "--command",
            json.dumps(["python3", "-c", program]),
            "--sandbox",
            sandbox,
            "--state",
            str(tmp_path / "job"),
        ]
    )
    assert (Path(state["output"]) / "answer.txt").read_text() == "2"
    assert len(list((tmp_path / "job" / "actions").glob("*/tool-0.json"))) == 1
