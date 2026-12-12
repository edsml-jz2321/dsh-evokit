---
name: meta
description: Operate an evokit campaign through the Python META controller. Use for starting a managed epoch, reviewing proposed changes, resuming work or authorizing a final measurement. Also covers existing manual epochs.
metadata:
  version: 0.1.4
---

# Operate META

## Summary

Prefer **managed META** for a new campaign. The Python controller advances the
workflow, runs the scenario, applies gates and decides whether to change the base.
The operator sets the contract and reviews proposals. An improver uses the
`evolve` skill to analyze failures and submit candidates.

Pass the scenario YAML path as `config` to every tool. The default MCP server
exposes the improver profile. Keep the operator server separate and restrict an
untrusted improver to a server bound to this config. Shell, private workspace
and unrestricted Python access belong to the trusted host.

## Select the operator interface

The DSH plugin exposes improver tools and never starts a campaign on its own.
For the native DSH bundle, the host can bind the server with `EVOKIT_CONFIG`
set to the scenario YAML path. Leave operator commands on a trusted host.

For a fresh scored campaign, the operator can run the scheduler directly.

```console
evokit run "Improve answer accuracy" --config scenario.yaml --contract contract.json --agent mcp
```

This starts managed META and hands the proposal step to an MCP client.
Give the client the goal and bound scenario path. For direct dispatch, the
operator can select a configured `codex`, `claude`, `openai` or `command` agent.
Only add `--reviewer` when authorized to delegate approval to an independent
reviewer. Without a reviewer, inspect the staged changes and decide manually.
Use the same goal and scenario with `--resume` to continue a scheduled campaign.
The scheduler leaves final measurement to explicit human approval.

## Find the current step

Read `meta_status` before acting on an existing campaign. Check `phase`,
`step_id`, `generation` and `base`. Use the current step ID for each submission,
review or final approval. After a lost response or stale ID, read status again.
An error that the workflow has never started calls for checking
`scenario_describe`, `version_current`, `ledger_history` and the operator's
`contract_read` to distinguish a fresh epoch from an existing manual campaign.
Investigate other errors before taking action.

## Start a managed epoch

When using the operator tools directly, call `meta_start` **once**, before any arm, smoke or
`doctor --run` in that workspace. The call records the contract and may start
paid work immediately. Skip this call if the scheduler started META.
Check existing authorization and the scenario's cost
units first. Use `evokit tools --profile operator` for the exact input schema.

| Input | Decision to make |
| --- | --- |
| `contract.objective` and `contract.guards` | Set the primary score, `latency_ratio` and each `cost_ratio` ceiling relative to the parent. |
| `contract.noise_plan` | Set `repeats` to at least two and name the measurement `method`. |
| `contract.confirmation_rule.min_net` | Choose the minimum paired net before seeing private evidence. Zero requires no loss. A negative value allows a fixed noise margin. |
| `contract.budget` and `max_task_cost` | Set `unit`, `total` and `per_generation`. Every invocation must report that unit. Set a positive upper bound the runner guarantees per invocation in the same unit. Account for repeats and private measurements. |
| `contract.stagnation_window` and `contract.confirmation_wear_budget` | Limit generations without a confirmed adoption and private confirmation decisions. The wear budget defaults to four. |
| `max_generations`, `min_proposals`, `workers` | Set the generation limit, batch minimum and concurrency. Defaults are one, four and one respectively. |

Python anchors the scorer and split assignments. Keep scope, anchors and budget
fixed within the epoch. External services can charge before reporting cost.
Reconcile missing or uncertain accounting before authorizing further spending.

## Respond to the controller

- **`propose`** — Give the improver the step ID, base and public evidence.
  Have it read the full `failure_cards` index for `diagnosis_run`, inspect
  representative traces and check correct controls with similar surface
  features. Collect at least `min_proposals` distinct hypotheses in one
  `meta_submit` batch. Each candidate carries a unified Git patch against the
  current base and a proposal. Staging runs no scenario tasks.
- **`review`** — Independently inspect every staged proposal with
  `version_diff(parent=base, child=version)`. Check the actual files the runner
  loads, the predicted net, the falsification test and any cited prior attempt.
  Prefer the smallest change that tests one mechanism. Reject fixture-specific
  examples, literal answers, hand edits to generated rows, unsupported settings
  and leaks in derived artifacts, even if a literal scan passes.
- Send `meta_review` with the review step ID and an `approvals` array. Each
  approval contains a unique `proposal_id` and a concrete `rationale` for why it should
  generalize. Omitted proposals are rejected. Use an empty array to reject the
  whole batch. Review can trigger paid evaluation and a change of base.
- **Interrupted work** — Check status and any active worker first. The operator
  calls `meta_resume` to continue from the recorded step. If input is pending,
  it returns that request. Keep the original workspace and inputs. Never start
  a second campaign or replay uncertain paid work to recover a lost response.
- **`blocked`** — Report the cause and retained evidence. The controller cannot
  advance. Do not try to force a transition through a manual tool.
- **`stopped`** — Report the stop reason and results. Only with explicit human
  approval and a reserved final split may the operator call `meta_final` with
  the stopped step ID. The operator can retrieve the saved `measurement` with
  `meta_resume` if the response was lost after finalization.
  Public status omits it. At `finalized` the campaign is complete.

Managed META owns snapshots, runs, noise estimation, gates, confirmation and
adoption. It compares approved candidates with the same control using mean
scores. The highest paired net among passing candidates wins. Batch order
breaks ties. The winner must pass private confirmation before the base
moves. A failed confirmation leaves the parent current. Never use confirmation
to rank proposals or share its tasks, scores, traces or aggregates with improvers.
Each opening spends wear. Final compares the current base with the epoch's
starting version once, with no subsequent tuning. Without a reserved final
split, use fresh tasks for a separate evaluation.

## Existing manual epochs

Use this path only for a manual campaign. An epoch already under META control
rejects independent lifecycle changes, including operator calls.

1. Before preparing any arm, use `contract_record` and verify `contract_read`.
   The manual operator tracks spending and stagnation.
2. Follow the manual loop in `evolve`. Review each proposal before spending.
   Smoke the exact launch configuration, repeat the incumbent on selection,
   measure noise and pair candidates with the same tasks and repeats. Prefer
   `run_interleaved` when provider drift matters. Resume interrupted arms using
   their original IDs and parameters.
3. Inspect fixes, breaks, group tables, ratios and traces through
   `compare_paired` and `run_results`. Require a passing `gate_check`.
   For an `adopt-no-harm` decision, record the concrete generic benefit.
   Use `ledger_adopt` for the selected candidate. Queue promising runner-ups
   with `queue=true` and reevaluate them on the new base.
4. After adoption call `confirm_adoption` on the current version. If the verdict
   is `not_confirmed`, use `ledger_revert` with the reason. Tell analysts only
   that the change failed confirmation. Keep private evidence sealed.
5. Stop at the budget, stagnation or wear limit, or on unresolved accounting
   or integrity errors. Ask the human before opening `final_measure` once.

## Report the evidence

Read `ledger_history`, `proposal_list` and `meta_metrics`. Report changes to the
base, rejected or unconfirmed proposals, measured gains and noise, costs, stop
reason and remaining options. Separate selection, confirmation and final results.
Review prediction error, acceptance rate and gain per cost when revising the
improver playbook at an epoch boundary. Never lower a gate to rescue a result.
