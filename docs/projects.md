---
name: project-evolution
description: Improve a repository from a goal in Codex or DSH, reuse tests, generate cases and resume a measured META experiment.
---

# Improve a project from a goal

## Summary

Open the project in your client and ask EvoKit to improve a measurable behavior.
The bundled skill uses the host terminal. Python chooses the next step, prepares
a separate working copy and measures the proposed edits. It never applies the
winner to your source checkout automatically.

## Try it offline

From the EvoKit checkout, with Python 3.11+, uv and Git, run
`uv tool run --from . evokit demo`. After [setup](../README.md#start-here) you
can run `evokit demo` anywhere. Look for one adoption and
`source_unchanged: true`. The example creates a temporary Python project,
discovers a predictor, evaluates six labelled inputs, fixes a constant
offset and verifies the patch. The two agents are scripted. No API key is used.

## Start in your repository

For a practice project, open [examples/retrieval](../examples/retrieval)
in your client. It contains a single Python ranking function and 12 synthetic
searches over a help center. You can preview it from the EvoKit checkout
with `uv run --frozen evokit evolve "Improve Hit@5" --project examples/retrieval`.
Expect five diagnosis cases, five selection cases and two for confirmation.
Keep the labels out of the agent conversation.

Ask your agent to use EvoKit, describe the behavior and mention constraints.
For example, “Use EvoKit to improve retrieval Hit@5 in the current project.
Limit latency growth to 10%. Return the evidence and the changed files.”

The equivalent local preview is

```console
evokit evolve "Improve retrieval Hit@5" --latency-ratio 1.1
```

Preview reads the project without importing its code, collecting pytest
tests or calling models. Review `editable`, `metric`, `predict`, `missing`,
the invocation budget and scan warnings. Check that the measured behavior
matches the goal. The CLI recognizes Hit@K in a goal. Give numeric limits
as flags. The host agent can translate the user's instructions into these flags.
Each example needs a distinct input and ID. If discovery finds duplicate
examples, check the filename and row in `discovery.warnings`. Correct the
file or select a verified dataset before starting an experiment.

| Evidence already available | What EvoKit can prepare |
| --- | --- |
| Ordinary pytest tests | Individual test selectors, each scored on a real assertion result. Collection errors, skips and setup failures cannot count as passes. |
| JSON or JSONL with `input` and `expected` | Typed JSON equality, including nested objects and lists. |
| Rows with `input` or a flat `query` plus context and `expected_ids` | Hit@K. Each query scores one if any relevant ID occurs in the first K predictions. Specify K in the goal or with `--metric hit@5`. |
| Unlabelled project with a known prediction interface | A request for proposed cases and a separate blind answer check. |
| Existing custom evaluator | Its location when recognized. Follow [scenario onboarding](onboarding.md) for a custom score, private dependencies or cost unit. |

Unless directed otherwise, the CLI uses three or more discovered pytest
cases first, then a single compatible dataset. It can recognize a JSON
stdin/stdout script in Python or Node, or a public single-input Python
function. Resolve ambiguity with `--dataset cases.json`, `--function src/model.py:rank`
or `--predict '["python","predict.py"]'`. A function receives the input as
one JSON value. A command reads the same value on stdin, runs from the staged
checkout and must print one JSON value. For retrieval, return a list of
distinct IDs or an object with `ranked_ids`. Use relative project paths.
External wrappers are trusted to load the current checkout.

Use `--project DIR` for another root and `--editable 'src/rank*.py'` to
restrict candidate files. Use `--python PATH` for project dependencies.
The default interpreter is the project's standard `.venv` if found,
then EvoKit's Python. The scanner limits discovery to 8,192 entries, 16 MiB
of UTF-8 files and 2 MiB per file. It skips links, generated directories,
hidden files and likely credentials. It proposes at most ten editable files
within 512 KiB. Inspect this scope before sharing any file with a provider.
If a project needs other files, test plugins, custom harnesses or a build,
use a [custom scenario](onboarding.md).

## Run with approval

Only run trusted code. Working copies protect normal edits. They provide
no operating-system sandbox. A process with host access can still read
private files, modify the filesystem or use the network. The chat MCP server
does not accept arbitrary paths or shell commands. Use separate accounts or
[isolation](isolation.md) where you need enforcement beyond the tool boundary.

For a trusted project with applicable tests, run

```console
evokit evolve "Fix arithmetic errors" --execute --max-generations 1
```

This measures the current version and pauses for a proposal when ready.
The host prints the state path before execution. Keep it private. Use
`--state DIR` for a specific new destination. The default is a new
directory under `~/.evokit/projects`. Every invocation with a new goal
starts a separate experiment.

With independently configured clients and authorization for model calls,
the same command can schedule both roles.

```console
evokit evolve "Improve retrieval Hit@5" --latency-ratio 1.1 --execute --agent codex --reviewer claude
```

Use [agent adapters](agents.md) for other clients. The operator chooses
trusted clients and ensures independence. Use stateless, separated calls
with no direct access to the private experiment. A shared conversation
cannot provide independent judgment.

The default CLI limit is three generations and one candidate per generation.
Two consecutive generations without adoption can stop earlier. `--budget N`
caps project invocations including calibration. The preview estimates a
full allowance when cases are available. Synthetic controls, design and
model charges are separate. A run count does not constrain API calls or
money inside the target. Use a dedicated cost-reporting scenario for those
limits. The latency ratio defaults to 1.2 and includes process startup.

## When the project lacks labelled examples

Give the agent the input format and a verifiable rule. For example, “Return
twice the input integer.” With an unambiguous predictor and no cases,
execution requests a design automatically. Use `--design` to explicitly
design fresh cases. A designer can abstain if facts are missing.
Three to 64 distinct examples are supported. A reviewer receives only
the objective and inputs and must agree on every answer. Synthetic
agreement is evidence of consistency. Check important business facts against
trusted data. A draft, disagreement or unanswered question cannot start META.

In chat, the host handles the files. Without a configured designer, the
`needs_designer` response includes `design.request` and `design.path`.
Save the proposed JSON array at that private path. Repeat the original
command with the returned `--state DIR`. A `draft` includes a blind
request and `request_id`. Give just that request to an independent judge.
Repeat with `--case-review FILE` containing `request_id` and the judge's
`reply`, or supply `--reviewer`. Use a new design for disputed data or
supply corrected, verified labels with `--dataset`.

## Read results and continue

Python checks known correct and incorrect outcomes and repeats public
diagnosis cases in a separate calibration copy. Check `calibration` for
the evidence source, repeat agreement and controls. Calibration failures
stop before META. Missing dependencies, invalid JSON, skipped tests and
nonrepeatable scores need investigation. Successful controls cannot prove
that the tests or labels represent the intended real-world task.

META measures the baseline, estimates noise, compares approved changes
on the same selection tasks, and checks the winner on separate confirmation
cases. The selection gain must exceed measured noise. The confirmation
score must not regress, and latency and cost guards must pass. A small set
can provide weak evidence. The next generation receives the public comparisons
and prior mechanisms. Hidden measurements stay out of the proposal request.

- Read a trusted experiment with `evokit evolve --resume DIR`. No role is
  dispatched. To advance, append `--execute` and the authorized adapters.
- At `propose` or `review`, send only `request` to the matching role. Save
  the JSON reply, then run
  `evokit evolve --resume DIR --execute --step-id ID --reply FILE`.
  The operator reviews the real diff before allowing changed code to run.
  Empty approvals reject the proposal. Stale steps are refused.
- Reconcile an uncertain campaign call using [resolve](run.md) with the
  returned config and step ID. Resume the same state after reconciliation.
- Check `metrics.comparisons`, `metrics.confirmation`, `changed`, `patch`
  and the exported editable files in `artifacts`. A stopped run can have
  zero adoptions. Review accepted changes before integrating them. Later
  experiments start from the project files you select.

For repeated text deliverables and reusable advice across jobs, use
[task families](learning.md).
