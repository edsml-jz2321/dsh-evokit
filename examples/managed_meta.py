"""Run a managed generation with Git and Node.js, without a model or API key.

uv run --frozen python examples/managed_meta.py
"""

import json
import shutil
import tempfile
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from evokit import Meta, Workspace

DROP_PREFIX = "--- a/prefix.txt\n+++ b/prefix.txt\n@@ -1 +1 @@\n-LOUD:\n+\n"


def scripted_worker(cards: list[dict]) -> dict:
    """Propose removing the global prefix if the diagnosis supports it.

    Args:
        cards (list[dict]): Public failure cards from the echo scenario.

    Returns:
        dict: One candidate containing a patch and its falsifiable proposal.

    Raises:
        ValueError: If the failures do not match the known prefix problem.
    """
    if not cards or any(card["reason"] != "unexpected prefix" for card in cards):
        raise ValueError("Expected echo failures caused by the global prefix")
    return {
        "patch": DROP_PREFIX,
        "proposal": {
            "targets": ["prefix.txt"],
            "mechanism": "Remove the extra text prepended to every message.",
            "predicted_effect": 4,
            "falsification": "Paired net gain is zero or negative.",
            "prior": {"attempt": None, "difference": "First correction of the global prefix."},
        },
    }


def run(workspace: Workspace, worker: Callable[[list[dict]], dict] = scripted_worker) -> dict:
    """Run one managed generation and review the staged edit as the operator.

    Args:
        workspace (Workspace): Fresh command-echo workspace.
        worker (Callable[[list[dict]], dict]): Maps public diagnosis cards to one candidate.

    Returns:
        dict: Public state after META has processed the review or stopped early.
    """
    contract = {
        "objective": "Echo each input exactly.",
        "guards": {"latency_ratio": 1.2, "cost_ratio": {"calls": 1.0}},
        "confirmation_rule": {"min_net": 0},
        "noise_plan": {"repeats": 2, "method": "paired flip rate and net spread"},
        "budget": {"unit": "calls", "total": 200, "per_generation": 200},
        "stagnation_window": 1,
    }
    meta = Meta(workspace)
    state = meta.start(contract, max_generations=1, min_proposals=1, max_task_cost=1.0)
    if state["phase"] != "propose":
        return state
    candidate = worker(workspace.cards(state["diagnosis_run"]))
    state = meta.submit(state["step_id"], [candidate])

    # The operator checks the actual snapshot independently of the worker's claims.
    proposal = state["proposals"][0]
    change = workspace.diff(state["base"], proposal["version"])
    approvals = []
    if change["diff"] == DROP_PREFIX:
        approvals.append(
            {
                "proposal_id": proposal["id"],
                "rationale": "Only the global prefix changes. The same rule applies to all inputs.",
            }
        )
    return meta.review(state["step_id"], approvals)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="ek-meta-") as temporary:
        root = shutil.copytree(
            Path(__file__).parent / "command-echo",
            Path(temporary) / "scenario",
            ignore=shutil.ignore_patterns(".evokit", "__pycache__"),
        )
        with closing(Workspace.open(root / "scenario.yaml")) as workspace:
            state = run(workspace)
            print(json.dumps({"state": state, "metrics": workspace.metrics()}, indent=2))
