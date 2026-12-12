---
name: strategy-learning
description: Test reusable worker advice on comparable jobs before applying it to future tasks.
---

# Learn across jobs

## Summary

A task family groups jobs whose inputs, acceptance criteria and workers
are comparable. The operator chooses the family. A job pins its active
strategy at the start. The strategy is a short text instruction sent to
the draft worker. The host retains control of the evaluator, permissions,
review policy and workflow.

## Configure once

From a checkout with Codex and Claude configured (including
`ANTHROPIC_API_KEY` for the Claude CLI adapter), start a private
[Studio](auto.md) for a family of comparable reports.

```console
uv run --frozen evokit studio --family reports --learn --reviewer claude
```

Submit a goal and any input files. Later jobs in this family pick up
verified advice automatically. Choose a different family for different
work. Use the same working directory or specify a shared private
`--library DIR`. Family names start with an ASCII letter or digit and
can contain letters, digits, underscores and hyphens.

| Command | Effect |
| --- | --- |
| `evokit run "GOAL" --agent codex --family reports --state DIR` | Use the active strategy and record the final TaskRun decision. |
| `evokit auto "GOAL" --family reports` | Also generate and audit checks, optimize the draft and save eligible evaluation cases. |
| `evokit auto "GOAL" --family reports --learn --reviewer claude` | Also attempt a strategy trial after delivery. |
| `evokit learn --family reports --reviewer claude` | Try one trial using available cases, without starting a job. |
| `evokit learn --family reports --reviewer claude --cases tasks.json` | Use an explicit benchmark and previously recorded experience. |

Omit `--family` to keep jobs independent. With a family, the default root
is `.evokit/experience`. It contains raw inputs, plans, files, failed
attempt feedback, final decisions, trial evidence and strategy versions.
Protect it like your project data. During learning, replay workers receive
historical goals and inputs. The proposer receives bounded feedback and
diagnosis summaries. Select providers permitted to handle this material.
Use stateless clients without access to private records or earlier sessions.
Two configured clients can still share a model or provider.

## What triggers a change

1. Finish a job and record the experience once. Rejected jobs can inform
   proposals. Automatic practice uses accepted jobs with audited, fully
   passing declarative checks and no limitations. It excludes executable
   checks. Ordinary TaskRun jobs can contribute feedback without a suite.
2. Wait for six fresh, distinct goal and input pairs. Take up to twelve
   eligible cases automatically. For an explicit benchmark use a JSON
   array of 6 to 64 objects, each with `goal`, `inputs`, `plan` and
   [`suite`](evaluation.md). Include at least one prior experience in the
   family. Exact identity checks cannot detect paraphrases or assess
   whether the family is representative.
3. Reserve the cases before calling agents. META splits them into
   diagnosis, selection and hidden confirmation. The strategy author
   sees feedback from diagnosis and eligible historical summaries. It
   receives no selection or confirmation answers. A separately configured
   reviewer checks the new rule for generality and scope.
4. Compare the incumbent and proposed rules with the same worker on
   first drafts of the same tasks. The host scores actual returned
   files. Require improvement above the selection noise threshold, positive
   net gain on both selection and confirmation, and no per-case regression
   on either. Confirmation runs once. The library checks that the tested
   parent is still current before updating the active version.
5. A later job loads the new advice. A running job keeps its pinned version.
   Failed review, no gain or failed confirmation leaves the parent in place.
   Fresh feedback starts the next cycle. A small hidden set provides
   evidence on these cases only. It cannot guarantee future performance.

## Costs and recovery

Learning is opt-in and requires a separate reviewer. Budget for up to
`4 + 4 * case_count` draft replays plus a proposal and review per trial.
Controlled tools can add further calls within each step. These are workflow
limits. Provider billing, response times and tool costs vary.

Inspect `strategy_version` for the rule used by the job. The optional
`learning` result describes the trial after delivery. `waiting` reports
available cases, `promoted` identifies the new version, `retained` explains
why the old version won and `blocked` indicates an operational problem.
A clientless `evokit decide` records the verdict without dispatching agents.
Use `evokit learn` or the next learning-enabled job to train.

The family journal reserves cases once. An interrupted trial stays reserved.
Inspect `trials.jsonl` and the matching trial directory before continuing.
A job resume can recover a completed trial receipt. It will not restart a
reserved batch of calls. A training failure does not retract delivered files.

## Try a custom evaluator

```console
uv run --frozen python examples/strategy_loop.py
```

The [offline example](../examples/strategy_loop.py) uses scripted agents and
a Python evaluator. The first job requires a correction for duplicates.
META compares rules on twelve other lists. A fresh TaskRun reopens the
library and completes its first draft without that correction.

For other domains, pass a trusted `evaluator(case, files) -> bool` and
explicit cases to `StrategyTrainer`. A custom evaluator permits cases
without `suite`. Change `evaluator_version` and `worker_version` when the
implementation or settings change. Use [agents](agents.md) for any client
that implements the JSON contract. For non-file outputs or continuous
scores, define a [Scenario](concepts.md) and run a [campaign](campaign.md).
