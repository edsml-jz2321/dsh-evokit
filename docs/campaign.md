---
name: managed-campaign
description: Use Campaign to schedule an improver and independent reviewer on a scored scenario.
---

# Automate a scored campaign

## Summary

`Campaign` connects an improver and a separately authorized reviewer to
[managed META](tools.md#managed-meta-workflow). Supply either role as a Python
callable or an [agent adapter](agents.md). Leave a role unassigned to pause for
an external decision. META owns evaluation, confirmation and adoption.

## Context and contract

Start with an [onboarded scenario](onboarding.md) in a fresh workspace. Choose a
[contract](tools.md#operator-decisions) before running any smoke tests. The
goal describes the improvement for the agents. The frozen scorer measures it.
Each invocation of the scenario must report the contract's cost unit. Budget
model requests to external adapters separately.

Use automated review only when you trust the reviewer to authorize execution
of the changed artifacts. The SDK rejects the same callable object in both
roles. The host controls identities, permissions and independence. Keep
secrets out of editable files, public error messages and the goal. Python
callbacks and the scenario runner execute with their host's privileges.
[Process isolation](isolation.md) applies to the commands configured to use it.

## Integrate

This offline example uses the source checkout's Node.js echo runner and
[scripted improver](../examples/managed_meta.py). Run it from the repository
root with the project's Python environment, Node.js and Git available.

```python
import shutil
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from evokit import Campaign, Workspace
from examples.managed_meta import DROP_PREFIX, scripted_worker


def improve(request):
    return {"candidates": [scripted_worker(request["failures"])]}


def review(request):
    return {
        "approvals": [
            {"proposal_id": item["id"], "rationale": "Removes only the global prefix."}
            for item in request["proposals"]
            if item["diff"] == DROP_PREFIX
            and item["changes"] == [{"path": "prefix.txt", "before": "LOUD:\n", "after": "\n"}]
        ]
    }


contract = {
    "objective": "Echo every input exactly",
    "guards": {"latency_ratio": 1.2, "cost_ratio": {"calls": 1.0}},
    "confirmation_rule": {"min_net": 0},
    "noise_plan": {"repeats": 2, "method": "paired flip rate and net spread"},
    "budget": {"unit": "calls", "total": 200, "per_generation": 200},
    "stagnation_window": 1,
}
with TemporaryDirectory() as temp:
    root = shutil.copytree(
        "examples/command-echo", Path(temp) / "echo", ignore=shutil.ignore_patterns(".evokit")
    )
    with closing(Workspace.open(root / "scenario.yaml")) as ws:
        result = Campaign(ws, improve, review).run(
            "Remove the unwanted prefix", contract=contract, min_proposals=1
        )
        assert result["phase"] == "stopped"
        assert ws.metrics()["adoptions"] == 1
```

The example changes the retained base in a temporary copy. It sets the minimum
to one proposal for a single known failure. The default minimum is four.

## Requests and recovery

Each agent receives a JSON object with `role`, `goal`, `step_id`, `generation`,
`base`, `instruction` and `response_schema`. The host validates the reply and
submits it only to the corresponding META checkpoint.

| Role | Additional inputs | Required response |
| --- | --- | --- |
| Improver | Editable UTF-8 `files`, `min_proposals` and up to 64 compact diagnosis `failures` | `{"candidates": [...]}` with a patch and proposal per item |
| Reviewer | Staged `proposals` with actual `diff` and per-file `changes` including before and after text | `{"approvals": [...]}` with a proposal ID and rationale per item. An empty list rejects all |

The scheduler limits each encoded request to 1 MiB and each snapshot to
512 KiB. It omits fixed support files, trace pointers and private measurements.
For larger inputs, use a manual role and the scoped [META tools](tools.md).

For an external improver such as DSH, omit `agent`. The campaign returns
`propose`. Submit the portfolio through `meta_submit`. For manual review,
omit `reviewer` and use `meta_review` when the campaign returns `review`.

Reopen the same workspace and call `campaign.run(goal, resume=True)` with
the identical goal. META retains the original limits. The operator can supply
different adapters for the next input. A recorded reply is reused for its
original request. If a call lost its response, reconcile it with the provider
and use `evokit resolve` to attach the recovered reply before resuming.

At `stopped`, inspect the results. Final measurement requires separate human
approval and an operator call to `meta_final`. A `blocked` state needs
operator investigation.
