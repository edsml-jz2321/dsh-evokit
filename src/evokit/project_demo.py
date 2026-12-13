"""Offline project discovery, review and promotion using scripted agents."""

import difflib
import json
import tempfile
from pathlib import Path

from .project import Project

_SOURCE = """import json
import sys

value = json.load(sys.stdin)
print(json.dumps(2 * value + 1))
"""
_FIXED = _SOURCE.replace("2 * value + 1", "2 * value")


def _improve(request: dict) -> dict:
    if not request["failures"] or request["files"] != {"predict.py": _SOURCE}:
        raise ValueError("Expected failures on the original demo predictor")
    patch = difflib.unified_diff(
        _SOURCE.splitlines(keepends=True),
        _FIXED.splitlines(keepends=True),
        "a/predict.py",
        "b/predict.py",
    )
    proposal = {
        "targets": ["predict.py"],
        "mechanism": "Remove the constant offset from every doubled value.",
        "predicted_effect": 2,
        "falsification": "The paired net gain is zero or negative.",
        "prior": {"attempt": None, "difference": "First correction of the arithmetic rule."},
    }
    return {"candidates": [{"patch": "".join(patch), "proposal": proposal}]}


def _review(request: dict) -> dict:
    change = {"path": "predict.py", "before": _SOURCE, "after": _FIXED}
    return {
        "approvals": [
            {"proposal_id": item["id"], "rationale": "Only the shared arithmetic rule changes."}
            for item in request["proposals"]
            if item["changes"] == [change]
        ]
    }


def demo() -> dict:
    """Run one measured generation on a disposable Python project with no model calls.

    Args:
        None.

    Returns:
        dict: Campaign metrics, adopted patch and source verification.

    Raises:
        ValueError: Discovery, confirmation or the source integrity check failed.
    """
    with tempfile.TemporaryDirectory(prefix="ek-demo-") as tmp:
        root = Path(tmp) / "project"
        root.mkdir()
        source = root / "predict.py"
        source.write_bytes(_SOURCE.encode())
        cases = [{"input": n, "expected": 2 * n} for n in (-8, -1, 0, 3, 11, 32)]
        labels = root / "cases.json"
        labels.write_bytes(json.dumps(cases).encode())
        plan = Project.inspect(root, "Return twice the input integer.")
        preview = plan.preview()
        if preview["phase"] != "planned" or preview["cases"] != len(cases):
            raise ValueError("Could not prepare the demo project")
        result = plan.run(
            Path(tmp) / "experiment",
            agent=_improve,
            reviewer=_review,
            max_generations=1,
            latency_ratio=5.0,
        )
        if source.read_bytes() != _SOURCE.encode() or json.loads(labels.read_bytes()) != cases:
            raise ValueError("The demo changed the original project")
        if result["phase"] != "stopped" or result["metrics"]["adoptions"] != 1:
            raise ValueError("The demo did not confirm and adopt the correction")
        return {
            "phase": result["phase"],
            "cases": preview["cases"],
            "metric": preview["metric"],
            "metrics": result["metrics"],
            "patch": result["patch"],
            "source_unchanged": True,
            "summary": (
                "Scripted agents proposed and reviewed one arithmetic correction. "
                "META verified it on separate cases and adopted it in a temporary copy."
            ),
        }
