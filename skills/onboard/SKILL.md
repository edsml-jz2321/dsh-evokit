---
name: onboard
description: Use EvoKit to improve the current project from a goal, set up self-evolution, discover tests or generate and verify examples, and connect custom scored tasks. 现有项目接入、自动评测与自进化。
---

# Onboard a system

## Summary

Start with the user's goal in the current repository. Use the host's normal
project permissions and terminal. Keep the user in the current conversation.
For one-off deliverables use the `evokit` skill. The chat MCP tools accept
text only. If host commands are unavailable, give the user the preview command.

## Start from a goal

1. Run `evokit evolve "GOAL"` in the project with the goal as one literal
   argument. This preview never executes project code or makes model calls.
   Keep secrets out of the goal. Do not read hidden cases or private records.
2. Check the selected files, tests, metric, interpreter and budget against
   the user's objective. Narrow with `--editable` as needed. Use actual
   project evidence to choose among discovered functions, predictors and
   datasets. Use `--function src/model.py:rank`, `--metric hit@5` or
   `--dataset cases.json` only when justified. Map generation and relative
   latency limits to `--max-generations` and `--latency-ratio`. A run count
   does not enforce token or model cost limits. Do not silently drop a constraint.
3. Resolve missing decisions from the repository first. Ask only about
   remaining business rules, trust, permissions or spending. Never guess gold
   labels or choose tests unrelated to the objective. For an existing custom
   scorer use the scenario workflow below.
4. With authorization for trusted project execution, repeat with
   `--execute`. Save the exact state path. Use independently configured
   `--agent` and `--reviewer` only if authorized for those roles and costs.
   Without those options the current conversation can provide proposals.
   A paused experiment has no background agent. After a lost response, read
   `evokit evolve --resume DIR` before taking another step.
5. For `needs_designer`, follow `design.request`. Save just the proposed
   cases array to `design.path` and repeat with the same `--state DIR`.
   At `draft`, send only `design.request` to a separate authorized judge.
   Use `--case-review FILE` with that judge's response wrapped as
   `{"request_id":"...","reply":{...}}` using `design.request_id`.
   Disagreement stops the run. If objective truth is unavailable, report
   what is missing. Never pass unverified drafts as trusted datasets.
6. At `propose`, use only the public request, previously measured comparisons
   and a general fix. Save the JSON response matching `request.response_schema`
   to a private file outside the source. Call
   `evokit evolve --resume DIR --execute --step-id ID --reply FILE`.
   At `review`, show the actual diff to an independent reviewer or the
   operator. Use the same command for the authorized decision. Never approve
   your own candidate or attribute a model decision to the user.
7. Report measured selection results, confirmation, accepted files and any
   limitations. The original checkout stays unchanged. Only integrate the
   accepted changes into the source if the user authorized it.

## Define the scenario

Help the operator connect an existing system to evokit. Keep its language,
runtime, scorer and deployment conventions. The three required pieces are
editable file globs, stable JSON tasks and a runner that returns a measured
outcome, reason and cost. No model-provider or database interface is required.

Inspect the repository's instructions and existing test/evaluation commands.
Identify the run command and the independent scoring boundary. Ask the operator
for any missing decisions about editable scope, task source, success criterion
or execution budget. Propose concrete globs that exclude scorers, labels, task data,
credentials and frozen environment configuration. Do not invent a success score.

Run `evokit init --help`, then scaffold in a small scenario directory. The command below uses Node.

```console
evokit init ./evolution --editable "prompts/*.md" --tasks ./public-tasks.json --command-argv node run-and-score.mjs
```

Use `--adapter python` before `--command-argv` for a Python SDK skeleton. A blank
interactive command creates an unfinished runner that refuses execution until
implemented. Init never overwrites existing files. Put executable/frozen support
inside the scenario root, or pin external dependencies explicitly. Verify that
the runner reads EVOKIT_TASK_FILE, uses EVOKIT_VERSION_DIR and writes one Result
JSON to EVOKIT_RESULT_FILE. Trace files must remain inside its isolated checkout.

Run `evokit doctor --config ./evolution/scenario.yaml` first. This checks the
epoch anchors without executing the runner. Review counts, edit scope, public
literal scans and split isolation. Skipped checks remain incomplete. Keep
labels and private task sources outside an untrusted agent's filesystem access.
The host must provide isolation.

## Preserve a fresh epoch for managed META

Before delegating to DSH, have the operator set `EVOKIT_CONFIG` to the absolute
scenario YAML path in the native plugin environment. Get the base ID from
`version_current` and verify that `version_files` shows only public editable text.
Recheck globs if those files include sensitive data. Keep the campaign workspace
free of prepared arms, including a smoke or `doctor --run`. Once META starts, plain
`doctor` checks the current snapshot and direct execution is disabled.

The operator starts the campaign with `evokit run` using `--config`,
`--contract` and `--agent mcp`, or calls `meta_start` directly.
Either path anchors the contract and can begin paid work.

For calibration, use a separate copy of the scenario with a fresh workspace.
Check that the copy's `workspace` and any named HB storage point away from the
campaign. With existing execution authorization and budget, run the following
in the calibration copy.

```console
evokit doctor --config scenario.yaml --run --labels ../calibration.json
```

Use only human-verified public task IDs and scores for calibration. The check
runs two public diagnosis tasks twice plus any other labeled public tasks once.
Inspect agreement, stability, cost units and task time. Every managed invocation
must report the chosen budget unit. Missing costs are unknown. Stop on execution
or accounting errors and reconcile uncertain work before retrying.

For a separate manual smoke, use `version_current` and then `run_launch` with
that version, `split=diagnosis`, `smoke=true`, `workers=1` and `wait=true`.
Inspect `run_results`. Preserve the run ID across interruptions.

Hand off the campaign config path, editable scope, task counts per split, scorer
identity, calibration evidence, costs and unresolved checks. Tell the operator
which cost unit every invocation reports and what upper bound is supported for
`max_task_cost`. The `meta` skill covers the contract, managed workflow and
existing manual epochs. Onboarding alone grants no authority to spend, adopt
changes or deploy them.
