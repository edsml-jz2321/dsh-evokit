"""Generated check validation, reproducibility and isolation over real staged files."""

import json
from contextlib import closing
from dataclasses import asdict

import jsonschema
import pytest
from test_isolation import available_sandbox

from evokit import Workspace
from evokit.evaluation import EvaluationScenario, suite_request

CRITERION = "Transform the supplied data"
PLAN = {"deliverables": ["result.txt"], "criteria": [CRITERION]}
INPUTS = {"source.txt": "z\na\nz\n"}


def item(op, **fields):
    return {"op": op, "name": op, "criterion": CRITERION, "file": "result.txt", **fields}


def suite(*checks):
    return {"checks": list(checks), "limitations": []}


@pytest.mark.parametrize(
    ("check", "passing", "failing"),
    [
        (item("contains", expected=".*"), "literal .*", "text"),
        (item("exact", expected="Hello"), "Hello", "Hello\n"),
        (item("line_count", expected=2), "a\r\nb\n", "a\n"),
        (item("lines_equal", expected=["a", "b"]), "a\r\nb", "b\na"),
        (item("copy_input", source="source.txt"), INPUTS["source.txt"], "z\na\nz"),
        (item("contains_input", source="source.txt"), "x\nz\na\nz\n", "z\na\n"),
        (item("sorted_unique", source="source.txt"), "a\nz\n", "a\nz\nz\n"),
        (item("json_field", path=["field", 0], expected=1), '{"field":[1]}', '{"field":[true]}'),
        (item("json_field", path=["n"], expected=None), '{"n":null}', "{}"),
        (item("csv_cell", row=1, column="name", expected="A,B"), 'name\nx\n"A,B"', "name\nA,B"),
    ],
)
def test_fixed_predicates_match_checkout_and_terminal_scores(tmp_path, check, passing, failing):
    request = suite_request("Process the data", PLAN, INPUTS)
    assert request["role"] == "designer" and request["inputs"] == INPUTS
    assert "program_json" not in json.dumps(request)
    jsonschema.validate(suite(check), request["response_schema"])
    scenario = EvaluationScenario(PLAN, INPUTS, suite(check))
    (task,) = scenario.tasks()
    assert scenario.editable == ("result.txt",)
    for value, outcome in ((passing, True), (failing, False), ("", False), (" \n", False)):
        files = {"result.txt": value}
        (tmp_path / "result.txt").write_bytes(value.encode())
        result = scenario.run_and_score(tmp_path, task)
        result.validate()
        assert result.outcome is outcome
        assert result.cost == {"checks": 1} and result.seconds == 1
        assert scenario.summary(files) == {
            "total": 1,
            "passed": int(outcome),
            "checks": [{"name": check["name"], "passed": outcome}],
            "limitations": [],
        }


def test_structured_outputs_require_unambiguous_valid_documents():
    scenario = EvaluationScenario(PLAN, {}, suite(item("json_field", path=["key"], expected=1)))
    for text in (
        '{"key":0,"key":1}',
        '{"key":1,"x":NaN}',
        '{"key":1,"x":1e1000}',
        '{"key":1}{}',
        '[{"key":1}]',
    ):
        assert not scenario.summary({"result.txt": text})["passed"]
    scenario = EvaluationScenario(
        PLAN, {}, suite(item("csv_cell", row=0, column="key", expected="ok"))
    )
    for text in ("key,key\nok,bad", "key\nok\nx,y", 'key\n"ok', "key\n"):
        assert not scenario.summary({"result.txt": text})["passed"]


def test_empty_suite_requires_explicit_limitations_and_reports_gaps():
    plan = {"deliverables": ["result.txt", "notes.md"], "criteria": [CRITERION, "Persuasive"]}
    files = {"result.txt": "answer", "notes.md": "Prose"}
    scenario = EvaluationScenario(plan, {}, {"checks": [], "limitations": ["Human review"]})
    assert not scenario.tasks()
    report = scenario.summary(files)
    assert report["total"] == report["passed"] == 0
    assert "Human review" in report["limitations"]
    scenario = EvaluationScenario(plan, {}, suite(item("contains", expected="answer")))
    assert scenario.summary(files)["limitations"] == [
        "Unchecked criterion: Persuasive",
        "Unchecked deliverable: notes.md",
    ]
    assert not scenario.summary({"result.txt": "answer"})["passed"]


def test_revision_feedback_contains_only_public_failed_criteria():
    plan = {**PLAN, "criteria": [CRITERION, "Explain"]}
    checks = suite(
        item("contains", expected="secret", name="hidden name"),
        item("contains", expected="extra", name="other check"),
        item("contains", expected="ok", criterion="Explain"),
    )
    scenario = EvaluationScenario(plan, {}, checks)
    report = scenario.summary({"result.txt": "ok"})
    assert scenario.feedback(report) == f"result.txt: {CRITERION}"
    assert not scenario.feedback(scenario.summary({"result.txt": "secret extra ok"}))
    report["checks"][0]["name"] = "changed"
    with pytest.raises(ValueError, match="frozen"):
        scenario.feedback(report)


@pytest.mark.parametrize(
    "invalid",
    [
        suite(),
        suite(item("regex", expected=".*")),
        suite(item("contains", expected="  ")),
        suite(item("exact", expected="x", command=["run"])),
        suite(item("line_count", expected=0)),
        suite(item("lines_equal", expected=["a\nb"])),
        suite(item("lines_equal", expected=[""])),
        suite(item("json_field", path=[], expected=True)),
        suite(item("json_field", path=[-1], expected=True)),
        suite(item("json_field", path=[50000], expected=True)),
        suite(item("csv_cell", row=0, column="", expected="x")),
        suite(item("copy_input", source="missing")),
        suite(item("exact", file="other", expected="x")),
        suite(item("exact", criterion="Invented", expected="x")),
        suite(
            item("exact", expected=INPUTS["source.txt"]), item("copy_input", source="source.txt")
        ),
        suite(item("contains", expected="x"), item("contains", name="Other", expected="x")),
        suite(item("line_count", expected=1), item("line_count", name="Two", expected=2)),
        suite(item("line_count", expected=1), item("exact", name="LINE_COUNT", expected="x")),
        suite(*[item("contains", name=str(i), expected=str(i)) for i in range(65)]),
        suite(item("json_field", path=["x"], expected="x" * (256 * 1024))),
    ],
)
def test_invalid_or_duplicate_predicates_are_refused(invalid):
    with pytest.raises(ValueError):
        EvaluationScenario(PLAN, INPUTS, invalid)


@pytest.mark.parametrize("name", ["*.txt", "x[0]", "../outside", "/secret", ".env"])
def test_file_selection_is_literal_and_portable(name):
    plan = {**PLAN, "deliverables": [name]}
    with pytest.raises(ValueError):
        suite_request("Goal", plan, {})
    with pytest.raises(ValueError):
        EvaluationScenario(plan, {}, suite(item("exact", file=name, expected="x")))


def test_invalid_checkout_fails_closed(tmp_path):
    scenario = EvaluationScenario(PLAN, {}, suite(item("contains", expected="ok")))
    (task,) = scenario.tasks()
    for content in [None, b"ok\0", b"ok\xff", b"ok" * 600000]:
        if content:
            (tmp_path / "result.txt").write_bytes(content)
        assert scenario.run_and_score(tmp_path, task).outcome is False


def test_frozen_suite_anchors_and_diagnosis_withhold_controls(tmp_path):
    checks = [item("contains", name=f"hidden name {i}", expected=f"secret {i}") for i in range(12)]
    original = EvaluationScenario(PLAN, INPUTS, suite(*checks))
    same = EvaluationScenario(PLAN, INPUTS, suite(*checks))
    checks[0]["expected"] = "changed"
    changed = EvaluationScenario(PLAN, INPUTS, suite(*checks))
    assert original.tasks() == same.tasks() != changed.tasks()
    assert len({task.id for task in original.tasks()}) == 12
    assert len({task.group for task in original.tasks()}) == 1
    assert original.execution_config == same.execution_config != changed.execution_config
    (tmp_path / "result.txt").write_text("draft")
    with closing(Workspace(tmp_path, original)) as ws:
        ws.initialize(seed=9)
        run = ws.launch(ws.current(), split="diagnosis", wait=True)
        cards = ws.cards(run["run_id"])
        assert cards and all(CRITERION in card["reason"] for card in cards)
        public = json.dumps([cards, ws.describe(), [asdict(task) for task in original.tasks()]])
        for marker in ("secret", "hidden name", "changed"):
            assert marker not in public
    with closing(Workspace(tmp_path, changed)) as ws, pytest.raises(ValueError, match="changed"):
        ws.initialize(seed=9)


def program(name="solve.py", sandbox="bwrap"):
    plan = {**PLAN, "deliverables": [name]}
    check = item("program_json", file=name, stdin={"n": 2}, expected={"answer": 4})
    return EvaluationScenario(plan, {}, suite(check), sandbox=sandbox)


def test_programs_require_isolation_and_project_only_data(monkeypatch):
    for mode in (None, "trusted", "docker:", "other"):
        with pytest.raises(ValueError):
            program(sandbox=mode)
    with pytest.raises(ValueError):
        program("run.sh")
    calls = []
    replies = iter(['{"answer":4}', '{"answer":4} extra', '{"answer":4,"answer":4}'])

    def execute(argv, **kwargs):
        calls.append((argv, kwargs))
        return next(replies)

    monkeypatch.setattr("evokit.evaluation.run_process", execute)
    scenario = program("-flag.py", "docker:runner")
    assert not calls
    files = {"-flag.py": "code"}
    assert [scenario.summary(files)["passed"] for _ in range(3)] == [1, 0, 0]
    argv, kwargs = calls[0]
    assert argv == ["python3", "-I", "-B", "./-flag.py"]
    assert kwargs == {
        "stdin": '{"n":2}\n',
        "files": files,
        "sandbox": "docker:runner",
        "timeout": 5,
    }

    def timeout(*args, **kwargs):
        raise TimeoutError("no response")

    monkeypatch.setattr("evokit.evaluation.run_process", timeout)
    assert not program("solve.js").summary({"solve.js": "code"})["passed"]


@pytest.mark.parametrize("mode", ["bwrap", "docker"])
def test_real_json_stream_program(mode):
    scenario = program(sandbox=available_sandbox(mode))
    code = 'import json, sys\nprint(json.dumps({"answer": json.load(sys.stdin)["n"] ** 2}))'
    assert scenario.summary({"solve.py": code})["passed"] == 1
    assert scenario.summary({"solve.py": "print(0)"})["passed"] == 0
