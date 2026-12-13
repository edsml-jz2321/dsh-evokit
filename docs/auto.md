---
name: automatic-jobs
description: Run a goal with META, compare revisions and interpret the evidence for a decision.
---

# From one goal to a reviewed result

## Summary

Give META a goal in [chat](chat.md), Studio, the CLI or Python. It coordinates
planning, scoring, revision experiments and acceptance. [TaskRun](run.md)
produces the initial files. The host stages the result in a private job
directory and leaves your source tree unchanged.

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

## How META decides

Before drafting, META fixes the deliverables and criteria, requests
[objective checks](evaluation.md), validates them and asks an auditor to
review the suite. It allows two design attempts. The improver sees public
failure details and proposes changes to the files. The scoring rules stay
fixed throughout the experiment.

```mermaid
flowchart TD
    Goal[User goal] --> Plan
    subgraph META [META goal workflow]
        Plan[Plan deliverables] --> Suite[Design, audit and freeze checks]
        Suite --> Draft[TaskRun writes the first draft]
        Draft -->|Scored| Base
        subgraph Trials [Revision experiments]
            Base[Measure the current version] --> Need{Try a revision?}
            Need -->|Yes| Propose[Diagnose failures and propose a change]
            Propose --> Review{Reviewer approves?}
            Review -->|Yes| Compare[Compare both versions on matching checks]
            Compare --> Gate{Pass the comparison?}
            Review -->|No| Keep[Keep current version]
            Gate -->|No| Keep
            Gate -->|Paired| Adopt[Use the revision]
            Gate -->|Split| Confirm{Pass hidden confirmation?}
            Confirm -->|Yes| Adopt
            Confirm -->|No| Keep
            Keep --> Need
            Adopt --> Base
        end
        Need -->|No| Verify[Check the result against the goal]
        Draft -->|No objective checks| Human[Human decision]
        Verify -->|Unresolved| Human
        Verify -->|Accepted| Result[Record the outcome]
        Human --> Result
    end
    Result -. Family enabled .-> Feedback[Save experience]
    Feedback -. Eligible for learning .-> Trial[Separate strategy trial]
    Trial -->|Confirmed improvement| Next[New strategy for later jobs]
```

The `evidence.level` field explains what the experiment can establish.

| Frozen checks | Level | How META evaluates a change |
| --- | --- | --- |
| 3 or more | `split` | Use disjoint diagnosis, selection and confirmation sets. A candidate must pass the selection gate and hidden confirmation before adoption. With 3–5 checks, just one check is held out. |
| 1 or 2 | `paired` | Score both versions on the same checks. Keep a reviewed change only if it improves the score without breaking any passing check. There is no hidden set. |
| 0 | `unscored` | Stage the draft for human judgment. No measured improvement can be claimed. |

For example, a single check can show that a revised list matches the
sorted, unique input. It says nothing about performance on other lists.
To change the advice used by later jobs, enable [family learning](learning.md)
with a separate reviewer. The strategy trial needs at least six distinct,
comparable cases. A failed trial leaves the existing strategy in place.

Each draft or revision must fit the 1 MiB limit for a file map encoded
as canonical JSON. The check count determines the comparison method.
`--max-generations` accepts 1 through 20 and defaults to 3. This limits
iterations. Set provider spending limits separately.

Before automatic acceptance, all checks must pass, coverage must be
complete and a verifier must approve the actual files against the goal
and inputs. Failed checks, stated limitations or an adverse assessment
require human review. Human approval preserves the measured score.
An operational failure can block the job.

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

For an automatic job, `mode` is `meta`. Check `phase` for the job's next
action, `meta_phase` for experiment progress and `evidence.reason` for the
choice of comparison. The number of checks is in `evidence.checks`. Each entry in
`metrics.comparisons` records a prediction, the measured net gain, fixes,
regressions and the adoption decision. The next proposal receives a
summary of the latest public comparison. Confirmation scores stay private.
In Python, create the job with `Meta.for_goal(directory, agent, reviewer)`
and call `run(goal)`. Use `status(detail=True)` to inspect `meta_history`
without starting a new experiment. The `AutoRun` entry point remains
available.

Use the returned state directory and the latest step ID. Replace the
placeholders below. Choose a single decision after reading the files.

```console
evokit status --state DIR
evokit decide --state DIR --step-id ID --accept
evokit decide --state DIR --step-id ID --reject "Missing the totals"
evokit auto --state DIR --resume
```

Keep the engine version that started an unfinished job. A frozen scorer
is bound to its source files. Changing those files can block a resume,
including upgrades from an earlier preview.

On resume, repeat the original client, family, learning and sandbox flags.
Omit inputs and limits. A final rejection closes this automatic job.
If a call may have run, reconcile its original response with
`evokit resolve --state DIR --step-id ID --reply reply.json` before
resuming. A controlled action additionally needs `--call-id`. Never
guess a missing response or repeat an uncertain provider call.
