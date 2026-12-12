"""Learn a reusable reporting rule from a correction, with no provider or API key.

Run with Git available using `uv run --frozen python examples/strategy_loop.py`.
The scripted agents illustrate the protocol. META evaluates their actual output.
"""

import json
import tempfile
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path

from evokit import StrategyLibrary, StrategyTrainer, TaskRun

RULE = "For distinct-item reports, remove duplicate lines before sorting."
CORRECTION = "The report repeats items. Include each distinct source item only once."
EVALUATOR_VERSION = "distinct-report-1"


def _plan() -> dict:
    return {
        "deliverables": ["report.txt"],
        "criteria": ["Include each distinct source item once in alphabetical order."],
    }


def _case(subject: str, rows: str) -> dict:
    return {
        "goal": f"List the distinct {subject} from source.txt alphabetically in report.txt.",
        "inputs": {"source.txt": rows},
        "plan": _plan(),
    }


def practice_cases() -> list[dict]:
    """Return twelve comparable goals separate from the two ordinary jobs."""
    return [
        _case("flowers", "rose\nlily\nrose\niris\n"),
        _case("trees", "oak\noak\nash\nelm\n"),
        _case("birds", "wren\ntern\ntern\nowl\n"),
        _case("colors", "teal\nred\nblue\nred\n"),
        _case("fabrics", "silk\nwool\nsilk\nwool\nlinen\n"),
        _case("metals", "zinc\niron\ntin\ntin\n"),
        _case("spices", "cumin\nclove\ncumin\n"),
        _case("instruments", "oboe\nharp\nflute\noboe\n"),
        _case("sports", "tennis\npolo\ntennis\ngolf\n"),
        _case("shapes", "square\noval\noval\ncircle\n"),
        _case("grains", "rye\nrice\nrye\noats\n"),
        _case("minerals", "quartz\nmica\njade\nmica\n"),
    ]


def writer(request: dict) -> dict:
    """Sort the source, applying a correction or an independently promoted rule."""
    if request["role"] == "planner":
        return _plan()
    if request["role"] != "worker":
        raise ValueError("Expected a planning or drafting request")
    rows = request["inputs"]["source.txt"].splitlines()
    strategy = request.get("strategy", {}).get("instructions", "")
    if request.get("feedback") == CORRECTION or strategy == RULE:
        rows = list(set(rows))
    return {"files": {"report.txt": "\n".join(sorted(rows)) + "\n"}}


def evaluate(case: dict, files: dict[str, str]) -> bool:
    """Require exact coverage and strictly increasing adjacent lines."""
    source = case["inputs"]["source.txt"].splitlines()
    lines = files["report.txt"].splitlines()
    return set(lines) == set(source) and all(a < b for a, b in pairwise(lines))


def review(request: dict) -> dict:
    """Check drafts against the source and strategy changes against the allowed rule."""
    if request["role"] == "strategy_reviewer":
        change = request["context"]
        passed = not change["before"] and change["after"] == RULE
        return {
            "passed": passed,
            "feedback": "General duplicate removal rule." if passed else "Unexpected change.",
        }
    if request["role"] != "reviewer":
        raise ValueError("Expected a review request")
    passed = evaluate(request, request["files"])
    feedback = "All distinct items appear once." if passed else CORRECTION
    return {"passed": passed, "feedback": feedback}


def propose(request: dict) -> dict:
    """Generalize a documented retry into a rule with a measurable prediction."""
    if request["role"] != "strategist" or not any(
        CORRECTION in record["failures"] for record in request["experiences"]
    ):
        raise ValueError("Expected a recorded duplicate-item correction")
    return {
        "instructions": RULE,
        "mechanism": "Removing repeated entries prevents duplicate output lines.",
        "falsification": "The paired selection score does not increase.",
        "predicted_effect": 5,
    }


def run(root: Path, worker: Callable[[dict], dict] = writer) -> dict:
    """Run a corrected job, train on other goals, then start an unrelated item list.

    Args:
        root: Fresh directory for the library, training trial and two jobs.
        worker: Planner and report writer shared across jobs and both practice arms.

    Returns:
        dict: Attempt counts, paired gains and the rule available to the next job.
    """
    library = StrategyLibrary(root / "pool", "reports")
    first = _case("fruits", "pear\napple\npear\nplum\n")
    before = TaskRun(root / "one", worker, review, library=library).run(
        first["goal"], inputs=first["inputs"]
    )
    trial = StrategyTrainer(
        library,
        worker,
        propose,
        review,
        evaluator=evaluate,
        evaluator_version=EVALUATOR_VERSION,
    ).train(cases=practice_cases())

    # Reopen the library like a separate client. No feedback or rule is passed by hand.
    library = StrategyLibrary(root / "pool", "reports")
    second = _case("planets", "mars\nvenus\nearth\nmars\nearth\n")
    after = TaskRun(root / "two", worker, review, library=library).run(
        second["goal"], inputs=second["inputs"]
    )
    return {
        "first_attempts": before["attempt"],
        "training": trial["phase"],
        "reason": trial["reason"],
        "selection_net": trial["selection_net"],
        "confirmation_net": trial["confirmation_net"],
        "instructions": library.current()["instructions"],
        "next_attempts": after["attempt"],
        "experiences": len(library.experiences()),
    }


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="evokit-strategy-") as temporary:
        print(json.dumps(run(Path(temporary)), indent=2))
