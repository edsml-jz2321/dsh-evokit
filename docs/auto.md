---
name: automatic-jobs
description: Start from a goal, generate a test suite, evolve a draft and inspect the result.
---

# From one goal to a reviewed result

## Summary

`evokit auto` accepts a natural-language goal. A Python workflow calls
[TaskRun](run.md) to plan and write files. Before drafting, a designer and
an auditor work out how to score the result. [META](campaign.md) can then
compare proposed revisions on the frozen tests. The host stages files in
the job directory and leaves your source tree unchanged.

## Start a job

From a checkout, use Git, Python 3.11+, uv and a configured [agent](agents.md).
The default client is Codex. Invocations can use provider quota.

```console
uv run --frozen evokit auto "Build catalog.json with prices 1 through 12 for products A through L"
```

Use `--input names.txt` for a local UTF-8 file and `--require report.txt` to
pin an output. Both flags repeat. Jobs use fresh directories under
`.evokit/jobs` unless you select `--state DIR`. Keep the returned `state`
and the contents of that directory private. Files and model replies are
saved there. Network clients receive the text supplied to their role.

For a browser interface, run the following command and open the full local
URL printed in your terminal. Keep its session token private.

```console
uv run --frozen evokit studio --reviewer claude
```

Studio binds to loopback. It lets you submit goals, attach text inputs, watch
the current phase and score, inspect individual checks, download files and
record review decisions. Use `--root DIR` for a dedicated private job folder.
Stop with Ctrl+C. Reopen with the same settings to work on saved jobs.
The operator selects clients, budgets and tool access when starting Studio.

## Try the workflow without a model

The [scripted client](../examples/goal_agent.py) handles exactly two goals.
Run these commands in a POSIX shell at the repository root. Only use
`trusted` for programs you trust with your account.

```sh
uv sync --frozen --group dev
worker="$(python3 -c 'import json,sys; print(json.dumps([sys.executable,sys.argv[1]]))' "$PWD/examples/goal_agent.py")"
.venv/bin/evokit auto "Build catalog.json with prices 1 through 12 for products A through L" \
  --agent command --command "$worker" --sandbox trusted
.venv/bin/evokit auto "Write a poem" --agent command --command "$worker" --sandbox trusted
```

The first draft starts numbering at zero. The improved catalog should pass
all 12 checks with one adoption. The poem has no objective acceptance rule.
It should stop at `review` with a staged file for you to read.

## How the host decides

1. Freeze deliverable paths and criteria. Ask for [declarative checks](evaluation.md).
   Validate their shape, run positive and negative examples and audit the
   suite before drafting. Allow two design attempts. An unusable suite leads
   to human review.
2. Draft with the active [family strategy](learning.md), if configured.
   With at least six checks and at most 512 KiB of draft text, use META.
   Split the checks into diagnosis, selection and hidden confirmation.
   The improver gets public failure information. The reviewer sees the
   before and after files. Only reviewed changes can enter paired comparison
   and confirmation. The host creates the diff and controls adoption.
3. For smaller suites or larger drafts, use bounded TaskRun corrections.
   This path can use all check feedback and never claims a hidden comparison.
   `--max-generations` limits generations or corrections to 1 through 20,
   with a default of 3. These limits count iterations and do not cap bills.
4. Recheck all files against the complete suite. Require a final assessment
   of the files against the goal and inputs. Missing coverage, failed checks,
   stated limitations or an adverse final assessment require human review.
   An operational failure can block the job. Human acceptance preserves
   the actual score and records who made the decision.

By default, review uses fresh calls to the same client and reports
`reviewer=shared`. Set `--reviewer` for separate calls to a second client.
Choose genuinely independent models or experts where this matters. A
generated suite can encode a mistaken assumption. Inspect the objective,
the checks and the actual files before relying on the result.

## Execution boundaries

The designer selects supported predicates. Only `--program-sandbox bwrap`
or `--program-sandbox docker:IMAGE` enables JSON program checks. The host
runs the staged program in the chosen offline environment. Choose agent
isolation separately. For isolated command clients use `--strict` and an
explicit `--sandbox` for the worker and `--review-sandbox` for a separate
reviewer. Use `--tools POLICY.json` for [mediated actions](controlled.md).
Trusted clients with other capabilities remain under your control.

## Inspect and continue

Use the returned state directory and the latest step ID. Replace the
placeholders below. Choose a single decision after reading the files.

```console
evokit status --state DIR
evokit decide --state DIR --step-id ID --accept
evokit decide --state DIR --step-id ID --reject "Missing the totals"
evokit auto --state DIR --resume
```

On resume, repeat the original client, family, learning and sandbox flags.
Omit inputs and limits. A final rejection closes this automatic job.
If a call may have run, reconcile its original response with
`evokit resolve --state DIR --step-id ID --reply reply.json` before
resuming. A controlled action additionally needs `--call-id`. Never
guess a missing response or repeat an uncertain provider call.
