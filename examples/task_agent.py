"""Offline JSON agent for the evokit run example.

Supply names.txt as an input. Run this script with no arguments for planning
and writing, and in a separate process with --review for independent checks.
"""

import argparse
import json
import sys


def respond(request: dict, *, review: bool) -> dict:
    """Build or check a sorted report of distinct names.

    Args:
        request: The public task request from EvoKit.
        review: True only for a separately launched reviewer.

    Returns:
        dict: A plan, a proposed report or a review for the requested step.

    Raises:
        ValueError: Wrong role or no usable names in the supplied input.
    """
    role = request["role"]
    if role not in ({"reviewer"} if review else {"planner", "worker"}):
        raise ValueError("Wrong role for this process")
    names = [line.strip() for line in request["inputs"]["names.txt"].splitlines() if line.strip()]
    if not names:
        raise ValueError("Supply at least one name in names.txt")
    if role == "planner":
        return {
            "deliverables": ["report.txt"],
            "criteria": [
                "Trim whitespace and omit empty lines.",
                "Write each distinct name once, preserving case.",
                "Sort in Unicode order and end every line with a newline.",
            ],
        }
    if role == "worker":
        report = "".join(name + "\n" for name in sorted(set(names)))
        return {"files": {"report.txt": report}}

    # Derive all checks from the supplied input and actual file contents.
    report = request["files"]["report.txt"]
    lines = report.splitlines()
    passed = (
        report == "\n".join(lines) + "\n"
        and lines == sorted(lines)
        and len(lines) == len(set(lines))
        and set(lines) == set(names)
    )
    return {
        "passed": passed,
        "feedback": (
            "The report matches the input."
            if passed
            else "Check the input names, uniqueness, ordering and final newline."
        ),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review", action="store_true")
    options = parser.parse_args()
    print(json.dumps(respond(json.load(sys.stdin), review=options.review)))
