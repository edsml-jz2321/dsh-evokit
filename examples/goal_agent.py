#!/usr/bin/env python3
"""Offline fixture for two exact EvoKit goals. Send one JSON request on stdin.

"Build catalog.json with prices 1 through 12 for products A through L" starts
with a deliberate off-by-one error. META can measure and correct all 12 prices.

"Write a poem" produces poem.txt. The designer leaves the suite empty because
the goal gives no objective criteria, so the operator reviews the result.
"""

import json
import sys

CATALOG = "Build catalog.json with prices 1 through 12 for products A through L"
POEM = "Write a poem"
PRODUCTS = "ABCDEFGHIJKL"
CRITERION = "Each product from A through L has its one-based alphabetical position as its price."


def _audit(suite: dict) -> bool:
    """Check each proposed price against the goal and require full product coverage."""
    checks = suite["checks"]
    if suite["limitations"] or len(checks) != len(PRODUCTS):
        return False
    covered = set()
    for check in checks:
        price = check.get("expected")
        if (
            check["file"] != "catalog.json"
            or check["criterion"] != CRITERION
            or check["op"] != "json_field"
            or type(price) is not int
            or not 1 <= price <= 12
            or check["path"] != [chr(ord("A") + price - 1)]
        ):
            return False
        covered.add(price)
    return len(covered) == len(PRODUCTS)


def _unique_keys(pairs: list) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate product")
    return result


def _verify(files: dict) -> bool:
    """Read actual prices independently of proposed checks and reported scores."""
    if set(files) != {"catalog.json"}:
        return False
    try:
        prices = json.loads(files["catalog.json"], object_pairs_hook=_unique_keys)
    except (ValueError, TypeError, RecursionError):
        return False
    return (
        isinstance(prices, dict)
        and set(prices) == set(PRODUCTS)
        and all(type(v) is int and v == ord(k) - ord("A") + 1 for k, v in prices.items())
    )


def respond(request: dict) -> dict:
    """Answer a single host request for one of the two demonstration goals.

    Args:
        request: Public goal and role-specific context from EvoKit.

    Returns:
        dict: One response for the current role.

    Raises:
        ValueError: The goal or role falls outside this fixture.
    """
    goal, role = request["goal"], request["role"]
    if goal not in (CATALOG, POEM):
        raise ValueError(f'Use exactly "{CATALOG}" or "{POEM}" with this offline demo.')
    if goal == POEM:
        if role == "planner":
            return {"deliverables": ["poem.txt"], "criteria": ["Write an original poem."]}
        if role == "designer":
            return {"checks": [], "limitations": ["A reader must judge the poem."]}
        if role == "worker":
            poem = "The tide goes out.\nA gull walks down the steps\nwe thought were gone.\n"
            return {"files": {"poem.txt": poem}}
        if role in {"reviewer", "verifier"}:
            return {"passed": False, "feedback": "Ask a reader to review the poem."}
    elif role == "planner":
        return {"deliverables": ["catalog.json"], "criteria": [CRITERION]}
    elif role == "designer":
        return {
            "checks": [
                {
                    "name": f"Price of product {product}",
                    "criterion": CRITERION,
                    "file": "catalog.json",
                    "op": "json_field",
                    "path": [product],
                    "expected": price,
                }
                for price, product in enumerate(PRODUCTS, start=1)
            ],
            "limitations": [],
        }
    elif role == "auditor":
        passed = _audit(request["context"]["suite"])
        return {
            "passed": passed,
            "feedback": (
                "All twelve products have the requested price checks."
                if passed
                else "Check each product exactly once against its alphabetical position."
            ),
        }
    elif role in {"worker", "improver"}:
        # The draft deliberately counts from zero. The improver fixes the starting index.
        prices = {k: v for v, k in enumerate(PRODUCTS, start=1 if role == "improver" else 0)}
        result = {"files": {"catalog.json": json.dumps(prices, indent=2) + "\n"}}
        if role == "improver":
            result.update(
                mechanism="Start numbering prices at one to correct the uniform offset.",
                falsification="Any product still has the wrong price.",
                predicted_effect=5,
            )
        return result
    elif role in {"reviewer", "verifier"}:
        if role == "verifier":
            files = request["context"]["files"]
        elif "context" in request:
            files = request["context"]["after"]
        else:
            files = request["files"]
        passed = _verify(files)
        return {
            "passed": passed,
            "feedback": (
                "The catalog maps A through L to the integers 1 through 12 in order."
                if passed
                else "Supply only catalog.json with one correct integer price per product."
            ),
        }
    raise ValueError(f"Unsupported role {role!r} for this demo goal.")


if __name__ == "__main__":
    try:
        print(json.dumps(respond(json.load(sys.stdin.buffer))))
    except (ValueError, KeyError, TypeError) as error:
        sys.exit(f"Goal demo error: {error}")
