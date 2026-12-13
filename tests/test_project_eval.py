"""Exercise the frozen evaluator with real command scenario subprocesses."""

import json
import shutil
import sys
from pathlib import Path

import pytest

from evokit import CommandScenario, Task, project_eval
from evokit.project_eval import check_controls, parse_dataset


def _run(root: Path, payload: dict, *args: str):
    frozen = root / "_evokit_eval.py"
    shutil.copyfile(project_eval.__file__, frozen)
    config = {
        "command": [sys.executable, "-I", frozen.name, *args],
        "tasks": [],
        "editable": ["src/*.py"],
    }
    return CommandScenario(root, config).run_and_score(root, Task("case", payload))


def test_stable_labelled_inputs_and_controls(tmp_path):
    rows = [
        {"query": "question", "context": ["abc"], "expected_ids": ["a"]},
        {"id": 12, "group": "group-a", "input": "other", "expected_ids": [42]},
    ]
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps(rows), encoding="utf-8")
    tasks = parse_dataset(cases)
    lines = tmp_path / "cases.jsonl"
    lines.write_text("\n".join(map(json.dumps, reversed(rows))), encoding="utf-8-sig")
    assert parse_dataset(lines) == tasks[::-1]
    assert tasks[0]["payload"]["input"] == {"query": "question", "context": ["abc"]}
    assert tasks[1]["id"] == "12" and tasks[1]["group"] == "group-a"
    assert check_controls("hit@5", tasks) == {"positive": 2, "negative": 2}
    with pytest.raises(ValueError, match="Choose"):
        check_controls("exact", tasks)


@pytest.mark.parametrize(
    "rows",
    [
        "[]",
        pytest.param("[" * 10000, id="too-deep"),
        '[{"input": 1}]',
        '[{"query": "", "expected": 1}]',
        '[{"query": "q", "answer":"leaked", "expected": 1}]',
        '[{"input": 1, "expected": 1, "expected_ids": [1]}]',
        '[{"input": 1, "expected": NaN}]',
        '[{"input": 1, "expected": 1, "expected": 2}]',
        '[{"input": 1, "expected_ids": [true]}]',
        '[{"input": 1, "expected_ids": []}]',
        '[{"input": 1, "expected": 2}, {"input": 2, "expected_ids": [3]}]',
        '[{"input": 1, "expected": 2}, {"input": 1, "expected": 3}]',
        '[{"id":"d", "input": 1, "expected": 2}, {"id":"d", "input": 2, "expected": 3}]',
    ],
)
def test_refuse_ambiguous_cases(tmp_path, rows):
    source = tmp_path / "cases.json"
    source.write_text(rows, encoding="utf-8")
    with pytest.raises(ValueError):
        parse_dataset(source)


def test_exact_worker_only_receives_input(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "stale"))
    monkeypatch.setenv("EVOKIT_CONFIG", "private")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "example_logic.py").write_text("answer = 1\n")
    (tmp_path / "worker.py").write_text(
        "import json, os, sys\n"
        "from example_logic import answer\n"
        "assert not any(k.startswith('EVOKIT_') for k in os.environ)\n"
        "assert json.load(sys.stdin) == {'query': 'a'}\n"
        "print(json.dumps({'value': answer}))\n"
    )
    payload = {"input": {"query": "a"}, "expected": {"value": 1}}
    args = ["exact", "--", sys.executable, "worker.py"]
    result = _run(tmp_path, payload, *args)
    assert result.outcome is True and result.cost == {"runs": 1}
    payload["expected"]["value"] = True
    assert _run(tmp_path, payload, *args).outcome is False


def test_retrieval_scores_only_top_k(tmp_path):
    payload = {"input": "q", "expected_ids": [42]}
    command = ["--", sys.executable, "-c", """print('{"ranked_ids":["42",42]}')"""]
    miss = _run(tmp_path, payload, "hit@1", *command)
    assert miss.outcome is False and "below" in miss.reason and "42" not in miss.reason
    assert _run(tmp_path, payload, "hit@2", *command).outcome is True
    with pytest.raises(ValueError, match="positive K"):
        _run(tmp_path, payload, "hit@0", *command)
    with pytest.raises(ValueError, match="one valid JSON"):
        _run(tmp_path, payload, "hit@2", "--", sys.executable, "-c", "print('not json')")


def test_pytest_scores_assertions_separately_from_errors(tmp_path, monkeypatch):
    assert check_controls("pytest", [], python=sys.executable) == {"positive": 1, "negative": 1}
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "example_logic.py").write_text("value = 1\n")
    (tmp_path / "stale").mkdir()
    (tmp_path / "stale" / "example_logic.py").write_text("value = 2\n")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "stale"))
    monkeypatch.setenv("PYTEST_ADDOPTS", "--collect-only")
    (tmp_path / "test_logic.py").write_text(
        "import pytest\n"
        "from example_logic import value\n"
        "def test_good(): assert value == 1\n"
        "def test_bad(): assert value == 2\n"
        "def test_skip(): pytest.skip()\n"
        "def test_error(): raise RuntimeError()\n"
        "@pytest.mark.xfail\n"
        "def test_xpass(): pass\n"
    )

    def score(name):
        return _run(tmp_path, {"nodeid": f"test_logic.py::test_{name}"}, "pytest")

    assert score("good").outcome is True
    assert score("bad").outcome is False
    for case in ("skip", "error", "xpass", "absent"):
        with pytest.raises(ValueError, match="Cannot score"):
            score(case)
    with pytest.raises(ValueError, match="relative pytest node"):
        _run(tmp_path, {"nodeid": "../test_logic.py::test_good"}, "pytest")
