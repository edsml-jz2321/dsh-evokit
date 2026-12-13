"""Frozen, standalone command scorer for labelled examples and individual pytest cases."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict:
    row = dict(pairs)
    if len(row) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return row


def _canonical(value: Any) -> str:
    # This file also runs standalone in the project's Python environment.
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except RecursionError:
        raise ValueError("JSON nesting exceeds the supported depth") from None


def _ids(value: Any) -> list[int | str]:
    if not isinstance(value, list) or any(
        type(item) is not int and not (isinstance(item, str) and item.strip()) for item in value
    ):
        raise ValueError("Expected a JSON array of integer or nonempty string IDs")
    if len(set(value)) != len(value):
        raise ValueError("Duplicate IDs in a ranking or label")
    return value


def parse_dataset(path: Path) -> list[dict]:
    """Normalize labelled rows into distinct, stable tasks without executing project code.

    Args:
        path (Path): UTF-8 JSON array or JSON Lines file. Supply input and either
            expected or expected_ids. A flat query and its context can replace input.

    Returns:
        list[dict]: Scenario tasks carrying the label separately from the worker input.

    Raises:
        ValueError: Empty, invalid, mixed or duplicate cases.
        OSError: The dataset could not be read.
    """
    text = path.read_text(encoding="utf-8-sig")
    try:
        if path.suffix.lower() == ".jsonl":
            rows = [
                json.loads(s, object_pairs_hook=_unique_keys) for s in text.split("\n") if s.strip()
            ]
        else:
            rows = json.loads(text, object_pairs_hook=_unique_keys)
    except RecursionError:
        raise ValueError("Dataset nesting exceeds the supported depth") from None
    return normalize_dataset(rows)


def normalize_dataset(rows: list[dict]) -> list[dict]:
    """Validate labelled JSON records before assigning them to experiment splits.

    Args:
        rows (list[dict]): Decoded records in the format accepted by parse_dataset.

    Returns:
        list[dict]: Stable scenario tasks with unique IDs and distinct inputs.

    Raises:
        ValueError: Empty, invalid, mixed or duplicate cases.
    """
    if not isinstance(rows, list) or not rows:
        raise ValueError("Expected a nonempty dataset of labelled examples")
    tasks = []
    seen_inputs, seen_ids = set(), set()
    reserved = {"answer", "answers", "gold", "label", "labels", "target", "output", "ground_truth"}
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or ("expected" in row) == ("expected_ids" in row):
            raise ValueError(f"Row {index} needs exactly one of expected or expected_ids")
        label = "expected_ids" if "expected_ids" in row else "expected"
        if tasks and label not in tasks[0]["payload"]:
            raise ValueError("Cannot mix exact and retrieval labels")
        if label == "expected_ids" and not _ids(row[label]):
            raise ValueError("expected_ids must contain at least one relevant ID")
        data = {key: value for key, value in row.items() if key not in {"id", "group", label}}
        if set(data) == {"input"}:
            data = data["input"]
        elif (
            "input" in data
            or not isinstance(data.get("query"), str)
            or not data["query"].strip()
            or reserved.intersection(key.casefold() for key in data)
        ):
            raise ValueError(f"Row {index} needs either input or a flat query with context")
        fingerprint = hashlib.sha256(_canonical(data).encode()).hexdigest()
        identifier = row.get("id", f"case-{fingerprint[:20]}")
        group = row.get("group", "default")
        if type(identifier) is int:
            identifier = str(identifier)
        if not isinstance(identifier, str) or not identifier.strip() or not isinstance(group, str):
            raise ValueError(f"Invalid case id or group on row {index}")
        if fingerprint in seen_inputs or identifier in seen_ids:
            raise ValueError(f"Duplicate input or case id on row {index}")
        seen_inputs.add(fingerprint)
        seen_ids.add(identifier)
        payload = {"input": data, label: row[label]}
        tasks.append({"id": identifier, "payload": payload, "group": group})
    _canonical(tasks)
    return tasks


def _mismatch(metric: str, payload: dict, output: Any) -> str | None:
    """Return feedback for public diagnosis without copying labels or command output."""
    if metric == "exact" and "expected" in payload:
        # JSON booleans must not compare equal to integers, even inside objects.
        expected = payload["expected"]
        if _canonical(output) == _canonical(expected):
            return None
        if type(output) is not type(expected):
            return "The prediction has the wrong JSON type."
        if isinstance(output, list) and len(output) != len(expected):
            return "The predicted array has the wrong length."
        if isinstance(output, dict) and output.keys() != expected.keys():
            return "The predicted object has missing or extra fields."
        return "The predicted value differs from the exact label."
    if re.fullmatch(r"hit@[1-9][0-9]*", metric) and "expected_ids" in payload:
        if isinstance(output, dict):
            output = output.get("ranked_ids")
        ranked = _ids(output)
        expected = _ids(payload["expected_ids"])
        if not expected:
            raise ValueError("Missing relevant IDs")
        if set(expected).intersection(ranked[: int(metric[4:])]):
            return None
        if set(expected).intersection(ranked):
            return f"A relevant ID ranked below the {metric} cutoff."
        return "No relevant ID was returned."
    raise ValueError("Choose exact for expected or hit@K with a positive K for expected_ids")


def _invoke(root: Path, command: list[str], stdin: str) -> Any:
    """Run one trusted command without inheriting scorer paths or package search overrides."""
    allowed = {"PATH", "SYSTEMROOT", "WINDIR", "PATHEXT", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL"}
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    env.update(
        PYTHONPATH=os.pathsep.join((str(root / "src"), str(root))),
        PYTHONUTF8="1",
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
    )
    with tempfile.TemporaryFile() as stream:
        try:
            result = subprocess.run(
                command,
                input=stdin.encode(),
                cwd=root,
                env=env,
                timeout=30,
                stdout=stream,
                stderr=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired:
            raise ValueError("Project command exceeded 30 seconds") from None
        if result.returncode:
            raise ValueError(f"Project command exited {result.returncode}")
        stream.seek(0)
        limit = 4 * 1024 * 1024
        body = stream.read(limit + 1)
    if len(body) > limit:
        raise ValueError("Project output exceeds 4 MiB")
    try:
        return json.loads(body.decode("utf-8"), object_pairs_hook=_unique_keys)
    except (ValueError, RecursionError):
        raise ValueError("Project command must return one valid JSON value") from None


def _pytest_case(nodeid: str) -> bool:
    """Observe the call phase separately from collection, setup and teardown failures."""
    import pytest

    sys.path[:0] = [str(Path.cwd() / "src"), str(Path.cwd())]
    outcomes = []

    class Reports:
        @pytest.hookimpl(hookwrapper=True)
        def pytest_runtest_makereport(self, item, call):
            report = (yield).get_result()
            if item.nodeid != nodeid or report.skipped or hasattr(report, "wasxfail"):
                outcomes.append(None)
            elif call.when == "call":
                if report.passed and call.excinfo is None:
                    outcomes.append(True)
                elif (
                    report.failed
                    and call.excinfo
                    and isinstance(call.excinfo.value, (AssertionError, pytest.fail.Exception))
                ):
                    outcomes.append(False)
                else:
                    outcomes.append(None)
            elif not report.passed:
                outcomes.append(None)

    args = ["--rootdir=.", "--confcutdir=.", "-p", "no:cacheprovider", "-o", "addopts=", nodeid]
    with redirect_stdout(sys.stderr):
        code = pytest.main(args, plugins=[Reports()])
    if outcomes == [True] and code == 0:
        return True
    if outcomes == [False] and code == 1:
        return False
    raise ValueError("Expected exactly one executed pytest case")


def _run_pytest(root: Path, nodeid: str, python: str | Path) -> bool:
    if not isinstance(nodeid, str):
        raise ValueError("Missing pytest node ID")
    file, *names = nodeid.split("::")
    if (
        len(names) not in (1, 2)
        or not all(name.isidentifier() for name in names)
        or not re.fullmatch(r"\w[\w./ -]*\.py", file)
        or not (root / file).resolve().is_relative_to(root)
    ):
        raise ValueError("Expected a relative pytest node ID inside the checkout")
    command = [str(python), "-I", str(Path(__file__).resolve()), "_pytest", nodeid]
    try:
        outcome = _invoke(root, command, "")
    except ValueError as exc:
        raise ValueError(
            "Cannot score this pytest node. Check dependencies, setup, skips and errors."
        ) from exc
    if type(outcome) is not bool:
        raise ValueError("Missing pytest outcome")
    return outcome


def check_controls(
    metric: str, tasks: list[dict], *, python: str | Path = sys.executable
) -> dict[str, int]:
    """Exercise known positive and negative outputs without evaluating the project.

    Args:
        metric (str): exact, hit@K or pytest.
        tasks (list[dict]): Normalized examples. Pytest uses disposable controls instead.
        python (str | Path): Interpreter with pytest installed for pytest controls.

    Returns:
        dict[str, int]: Number of successful positive and negative controls.

    Raises:
        ValueError: The scorer failed a control or the metric does not match the labels.
        OSError: The control environment is unavailable.
    """
    if metric == "pytest":
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "test_control.py").write_text(
                "def test_good():\n    assert 2 + 2 == 4\n\n"
                "def test_bad():\n    assert 2 + 2 == 5\n",
                encoding="utf-8",
            )
            if not _run_pytest(root, "test_control.py::test_good", python) or _run_pytest(
                root, "test_control.py::test_bad", python
            ):
                raise ValueError("Pytest controls failed")
        return {"positive": 1, "negative": 1}
    if not tasks:
        raise ValueError("Scorer controls require labelled tasks")
    for task in tasks:
        payload = task["payload"]
        if "expected_ids" in payload:
            good, bad = payload["expected_ids"][:1], []
        else:
            good = payload["expected"]
            bad = None if good is not None else False
        if _mismatch(metric, payload, good) or not _mismatch(metric, payload, bad):
            raise ValueError("Label controls failed")
    return {"positive": len(tasks), "negative": len(tasks)}


def main(argv: list[str]) -> None:
    """Execute one frozen command scenario and report its measured binary outcome.

    Args:
        argv (list[str]): pytest, or exact or hit@K followed by -- and literal command argv.

    Returns:
        None: Writes a Result JSON to the operator-selected protocol file.

    Raises:
        ValueError: Invalid protocol, command failure or invalid worker output.
    """
    if not argv:
        raise ValueError("Expected a scorer")
    if argv[0] == "_pytest" and len(argv) == 2:
        print(json.dumps(_pytest_case(argv[1])))
        return
    root = Path(os.environ["EVOKIT_VERSION_DIR"]).resolve()
    task = json.loads(Path(os.environ["EVOKIT_TASK_FILE"]).read_text(encoding="utf-8"))
    payload = task["payload"]
    metric = argv[0]
    if argv == ["pytest"]:
        passed = _run_pytest(root, payload["nodeid"], sys.executable)
        failure = None if passed else "The pytest assertion failed."
    elif metric != "pytest" and len(argv) >= 3 and argv[1] == "--":
        check_controls(metric, [task])
        output = _invoke(root, argv[2:], _canonical(payload["input"]) + "\n")
        failure = _mismatch(metric, payload, output)
    else:
        raise ValueError("Expected pytest or a metric followed by -- and command arguments")
    reason = failure or f"{metric} passed"
    result = {"outcome": failure is None, "reason": reason, "cost": {"runs": 1}}
    Path(os.environ["EVOKIT_RESULT_FILE"]).write_text(_canonical(result), encoding="utf-8")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, KeyError) as error:
        raise SystemExit(str(error)) from None
