---
name: evolve
description: Analyze public failures and propose changes to editable artifacts in an onboarded evokit scenario. Use for managed META candidate batches or experiments in an existing manual epoch.
metadata:
  version: 0.1.6
---

# Improve an evokit system

## Summary

For a new project with a goal and no bound configuration, use the bundled
`onboard` skill and the trusted host's `evokit evolve` preview first.
For a saved project experiment use `evokit evolve --resume DIR`.

Use the improver profile and pass the scenario YAML path as `config` on every
call. Start with `scenario_describe` for the editable scope, task counts and
domain primer. Read `meta_status` to learn the current phase, step ID and base.
Prefer managed META for new campaigns. If it has never started, ask the operator
to start it using the `meta` skill, or follow the manual loop only when the
campaign is known to be manual. A status error alone does not grant permission
to launch tasks.

## Diagnose and design candidates

1. Read the complete `failure_cards` index for the diagnosis run. Cluster by
   mechanism. Check representative original traces through their archived
   pointers and compare with correct controls that share the same features.
   Verify which artifact, language and stage the runner actually loads.
2. Inspect `ledger_history` and `proposal_list` for prior attempts, measured
   selection noise and the current lineage. On HB, `records_query` supports
   comparisons including `flipped_between: [parent, child]`.
   `failures_similar` retrieves related earlier failures. Both are optional.
3. Choose distinct, falsifiable mechanisms. Predict the net change in summed
   per-task selection scores. Compare it with the measured threshold when
   available. Explain which public failures should change and what their traces
   should show. Keep task evidence in records and out of editable artifacts.
4. Prepare each candidate independently against the exact current base.
   Inspect the diff for task IDs, fixture strings, labels, expected answers and
   leaks in examples, memories or generated files. Change the generator when
   it owns the rows. Check that the system supports any settings you use.
   A passing literal scan cannot establish that a change generalizes.

## Submit to managed META

The trusted host may hand you this step through `evokit run` with `--agent mcp`.
Work through the bound improver connection. During `propose`, read
`diagnosis_run` and `base` from `meta_status`. Use `version_files` with
`version` set to that base for the exact public editable text. Request a subset
of `paths` if needed. If the input exceeds the tool's limits, tell the operator
which files you need. Keep the host's private workspace inaccessible.

Submit one complete batch with `meta_submit(step_id, candidates)`. Meet the campaign's
`min_proposals` requirement, which defaults to four. Each candidate needs a
distinct mechanism and a distinct snapshot. Send a `patch` with a unified Git
diff against `base` and a `proposal` with these five fields.

| Field | What to send |
| --- | --- |
| `targets` | Exact editable paths covering every changed file |
| `mechanism` | Why this change should help unseen tasks |
| `predicted_effect` | Finite numeric prediction in net score-sum units |
| `falsification` | Observable result that would disprove the hypothesis |
| `prior` | An object with `attempt` set to an earlier proposal ID or null, and `difference` explaining what changed |

Use the current step ID returned by the controller. After a lost response or
stale submission, read `meta_status` again. A changed base requires new patches
and fresh predictions. The controller stages the batch locally and records the
playbook version. Hand off the staged proposals for independent operator review.
Do not supply scores, verdicts or a next phase.

When the phase is `review`, wait for the operator. If execution was interrupted,
report the current state to the operator for `meta_resume`. For `blocked`,
`stopped` or `finalized`, report the outcome and stop. Only the controller can
run experiments, evaluate gates, confirm a selection winner and move the base.
Use `run_results`, `compare_paired` and the public ledger to understand measured
fixes, breaks, group effects, costs and latency.

## Manual loop for existing manual epochs

Use the following tools only outside managed META, within the operator's
existing execution authorization and budget.

1. Verify the current base with `version_current`. Make sure the operator has
   established the contract before any arm. Measure incumbent selection noise
   with at least two repeats and `noise_estimate`.
2. Apply the diagnosis and proposal guidance above. Create a snapshot with
   `version_create` and record the five fields with `proposal_create`.
   Smoke each candidate with `run_launch(smoke=true)` before buying a full arm.
   Investigate execution errors before proceeding.
3. Pair full candidate arms with the incumbent on identical tasks and repeats.
   Use `run_interleaved` for same-window comparisons when providers may drift.
   Keep an interrupted arm on its original machine and inputs. Resume only
   with the original run ID and parameters after checking its status and costs.
4. Inspect `run_results` and `compare_paired`. Use `majority` for binary votes
   with ties counting as failure or `mean` for scores. Check the original
   traces of fixes and breaks against the prediction.
5. Use `gate_check` with measured noise. Attest `generic=true` only after
   reviewing the mechanism. An `adopt-no-harm` verdict needs a concrete benefit
   such as lower cost. Report passing verdicts and runner-ups to the operator
   for `ledger_adopt`. Retest queued ideas on a changed base.

## Evidence boundaries

Diagnosis explains failures and selection chooses a candidate. Confirmation
checks only that candidate against its parent. Respect the `not_confirmed` bit
and leave private tasks, scores, outputs and traces sealed. The separate final
measurement requires explicit human approval and ends tuning.

Use stage replay only when dependencies and costs are accounted for. Separate
implementation fixes from changes to measured behavior. A change to the scorer
or frozen support requires a new epoch. Track prediction error, acceptance and
gain per cost with `meta_metrics`. Revise this playbook at epoch boundaries
using that evidence. Report unknown costs or integrity failures to the operator.
