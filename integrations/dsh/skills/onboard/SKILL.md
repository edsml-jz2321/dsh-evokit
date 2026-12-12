---
name: onboard
description: Onboard an existing repository as an evokit scenario by finding editable artifacts, stable tasks and a run-and-score entrypoint, then scaffolding and checking the integration.
---

# Onboard a system

## Summary

Use this workflow for a system with repeatable, scored tasks. For a standalone
deliverable, the trusted host can use `evokit run` with a goal and an agent,
omitting `--config`. Keep that task separate from scored META campaigns.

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
