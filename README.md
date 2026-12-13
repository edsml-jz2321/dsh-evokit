---
description: Use META to run an agent on a goal or improve a system on scored tasks.
---

<!-- mcp-name: io.github.edsml-jz2321/dsh-evokit -->

# evokit

[![edsml-jz2321/dsh-evokit MCP server](https://glama.ai/mcp/servers/edsml-jz2321/dsh-evokit/badges/score.svg)](https://glama.ai/mcp/servers/edsml-jz2321/dsh-evokit)

EvoKit is a META-driven framework for improving agent outputs and strategies.
Give it a goal in Codex or DeepSeek Harness (DSH). META coordinates the work
in Python, from planning and test design through experiments and delivery.
It can also improve an existing system on a fixed set of scored tasks.

**Source preview for 0.2.0.** Use this checkout for the new commands. Published
0.1.11 packages support the manual workflow.

## Start here

With Python 3.11+, Git, uv and your configured client, run **one** setup
command from this directory. DSH also needs Node 24, npm and pnpm. Keep
the checkout in place and open a new conversation after installation.

| Client | Install the matching engine and plugin |
| --- | --- |
| Codex | `python3 scripts/setup_plugin.py codex` |
| DeepSeek Harness | `python3 scripts/setup_plugin.py dsh` |

Use `--dry-run` to see the commands first. To try a full measured generation
without an account or an installation, run `uv tool run --from . evokit demo`.
It uses scripted agents and real Python processes in a temporary project.

## Improve a project

To try this on a small, deliberately flawed ranker, open
[`examples/retrieval`](examples/retrieval) as your project. It comes with
12 synthetic searches and relevance labels. You can point the same workflow
at your own repository.

In the repository, ask **"Use EvoKit to improve this project's retrieval
Hit@5. Keep latency within 10% of the baseline. Show the evidence and patch."**
The bundled skill uses the host's terminal. You can also preview directly.

```console
evokit evolve "Improve retrieval Hit@5" --latency-ratio 1.1
```

Preview reads local files only. Check the selected scope, tests, metric and
run cap. With `--execute`, Python stages a private copy, checks the scorer,
then starts META. Project code runs with host permissions. Use trusted
projects only. A configured independent reviewer can automate review.
Otherwise the operator decides which changes to run. See the
[project walkthrough](docs/projects.md) for discovery, generated cases,
resume and delivery.

## Use EvoKit in chat

Ask **"Use EvoKit to sort these names, remove duplicates and return a text
file. Grace, Ada, Grace."** The current agent works through the task with
the Python controller and brings the result back to the conversation.
No Studio window, scenario YAML or second model login is required.

See [in-chat tasks](docs/chat.md) for prerequisites, an MCP-only setup,
human review and recovery. The active conversation can consume model quota.
Checks designed in that conversation are self-checks.

## Run a goal from the terminal or Studio

Use Python 3.11+, Git, uv and a configured Codex CLI. Model calls may incur
charges. Choose the command line or open the private URL printed by Studio.

```console
uv run --frozen evokit auto "Build catalog.json with prices 1 through 12 for products A through L"
uv run --frozen evokit studio
```

META freezes the checks before TaskRun writes the first draft. With three
or more checks, META reserves a separate set for confirmation. With one or
two, it compares revisions on the same checks and reports the evidence
as `paired`. Unscored work waits for human review.

Open the returned `output` directory or inspect the files in Studio.
A job in `review` needs your judgment. See [the META workflow](docs/auto.md)
for a diagram, an offline demo, limits and recovery.

To learn across similar jobs, configure a separate reviewer and start Studio
with a task family. Subsequent submissions need only a goal and any inputs.

```console
uv run --frozen evokit studio --family reports --learn --reviewer claude
```

This opts into retaining task data and additional model calls. The first
trial needs six comparable, eligible cases. New jobs use a changed strategy
only after review and paired gains on both selection and hidden confirmation
cases. Try the [cross-task example](examples/strategy_loop.py) without a key
using `uv run --frozen python examples/strategy_loop.py`.

## Run a task

With Python 3.11+, uv and a configured Codex CLI, run this from the checkout.
The client may incur provider charges.

```console
uv run --frozen evokit run "Summarize the project for a new contributor" --input README.md --require summary.md --agent codex
```

Open the files under the returned `output` path. With no automated check or reviewer
the job waits for your decision. Use `evokit decide --step-id ID --accept` after
inspection, or add `--reviewer claude` at launch for a separately configured review.
The original files stay in place. See [task inputs and recovery](docs/run.md)
for an offline walkthrough, independent checks and bounded corrections.

| Goal | Entry point |
| --- | --- |
| Generate and audit a scorer from a goal | [Automatic jobs](docs/auto.md) and [checks](docs/evaluation.md) |
| Reuse validated strategies on future jobs | [Task families and training](docs/learning.md) |
| Control worker tool requests and execution limits | [Controlled actions](docs/controlled.md) |
| Produce text, code, configuration or a proposed patch | [TaskRun](docs/run.md) |
| Improve prompts, skills, code or settings on stable tasks | [Campaign and META](docs/campaign.md) |
| Connect Codex, Claude, Chat Completions, Python or a JSON program | [Agents](docs/agents.md) |
| Isolate an offline command, checker or scorer | [Docker and Bubblewrap](docs/isolation.md) |
| Connect an existing DSH improver | [DSH setup](integrations/dsh/README.md) |

## Improve a scored system

Supply editable file globs, stable tasks and a scorer. In a managed experiment,
an improver proposes patches and a separate reviewer checks the diffs. META
compares approved candidates under the same conditions. A change must pass
a noise-aware gate and sealed confirmation before becoming the current version.
The experiment records cost, latency and version lineage.

**Documented result.** In one public BFCL pilot, held-out accuracy went from
**41 to 47 of 50 after confirmation**. This result applies to that pilot.

## Minimal example

From a source checkout, use Python 3.11+, uv, Git and Node.js. This example runs locally
without DSH, a model or a provider key.

```console
uv sync --frozen --group dev
uv run --frozen python examples/managed_meta.py
```

The [example](examples/managed_meta.py) copies [command-echo](examples/command-echo)
to a temporary directory. A scripted worker reads public failures and proposes removing
an unwanted prefix. The operator checks the actual diff. Look for `state.phase` equal to
`stopped` and `metrics.adoptions` equal to `1`. The original checkout stays unchanged.

The scenario supplies three pieces in `scenario.yaml`.

```yaml
editable: [prefix.txt]
tasks: tasks.json
command: [node, runner.mjs]
```

The runner reads `EVOKIT_TASK_FILE`, executes against `EVOKIT_VERSION_DIR`, and writes
an outcome and cost to `EVOKIT_RESULT_FILE`. Follow [onboarding](docs/onboarding.md) to
connect your own system. Replace `scripted_worker` with an adapter that returns a patch
and a falsifiable proposal. The example requests one candidate to keep the run short.
Managed META defaults to at least four per generation.

## How the loop works

1. The operator calls `meta_start` on a fresh epoch with a contract and spending limits.
   Python runs the baseline and measures noise.
2. The improver reads `meta_status` and submits a complete batch with `meta_submit`.
   This stages the proposals without running tasks.
3. The operator checks the diffs and calls `meta_review`. Python compares approved
   candidates on matching tasks and checks the selected change on sealed confirmation
   tasks before adoption. Failed confirmation leaves the current base in place.
4. After interruption, the operator uses `meta_resume` to continue from recorded progress.
   If the epoch reserved final tasks, `meta_final` requires a separate operator action
   after human approval. Final results never select changes.

See the [managed tool reference](docs/tools.md#managed-meta-workflow) for inputs,
profiles and recovery. For other tasks, the [Python Harness](docs/concepts.md#custom-workflows)
accepts a trusted transition function and a worker for each requested input.

**Manual mode** remains available for existing integrations. With a recorded contract
the operator adopts first, calls `confirm_adoption`, and must call `ledger_revert` if
confirmation fails. Managed epochs reject those independent decisions. The legacy
`uv run --frozen python examples/scripted_improver.py command-echo` example uses
the older count-only holdout API without a contract.

## Install the published DSH plugin

The DSH plugin requires Python 3.11+, uv, Node 24, DSH 0.2.2-rc.1 or later and DSH's pnpm prerequisite. The published bundle was checked on Windows with 0.2.2-rc.1 and 0.2.2-rc.4. The source plugin also passed an offline task using the DSH 0.2.2-rc.4 headless tool registry on Linux ARM64.

```console
dsh plugin --profile web add dsh-evokit
uv tool install dsh-evokit
dsh web
```

Run the last command from your scenario directory. `EVOKIT_MCP_COMMAND`, `EVOKIT_WORKSPACE` and `EVOKIT_SKILL_ROOT` are optional: they default to `evokit` on PATH, the directory where DSH starts, and the bundle's own `skills` folder. Set them to override these defaults.

Verified alternative: download the wheel, bundle and `SHA256SUMS` from [Releases](https://github.com/edsml-jz2321/dsh-evokit/releases), compare their SHA-256 hashes, then install the files:

```console
uv tool install ./dsh_evokit-0.1.11-py3-none-any.whl
dsh plugin --profile evokit add ./dsh-evokit-0.1.11.tgz
dsh plugin --profile evokit list
```

See the [DSH guide](integrations/dsh/README.md) for an isolated profile and exact PowerShell commands.

Other MCP clients start the same server with uvx:

```json
{
  "mcpServers": {
    "evokit": {
      "command": "uvx",
      "args": ["dsh-evokit", "mcp"]
    }
  }
}
```

Every scenario tool takes the path as `config`. The example starts an unbound improver server
using the published package. For a managed epoch, run the checkout's
`uv run --frozen evokit mcp --config /path/to/scenario.yaml` for the improver and keep
the operator process separate. Only the trusted operator should have access to
`--profile operator` and the private workspace.

Configure the improver model in your DSH profile using **your own provider key** and your provider's supported model name. Keep the key in DSH's local credential settings or a process environment variable, never in this repository. The optional [relay](integrations/relay/README.md) supports file-based keys and accounting; adapt its example endpoint, model identity and illustrative prices before use. No key is included or required for the offline example. Installing or listing the plugin makes no model requests; starting evolution may incur provider charges.

## Safety and limits

Set budgets, anchors, noise policy and a stopping rule before experiments. Repeated mean gates use threshold/√R; majority gates retain the single-repeat threshold. Confirmation has a limited wear budget and is not an untouched final benchmark. The BFCL pilot above is a confirmation result from one small task set.

Python callbacks and ordinary scenario commands execute with host permissions.
Choose a [sandboxed scorer](docs/sandbox-scenario.md) to restrict a command to one task
and its designated files. Protect sealed tasks and records with OS permissions.
Review proposals for task literals and leakage. Scenario budgets exclude provider
charges for planning, generation and review.

See [concepts](docs/concepts.md), [tools](docs/tools.md), [storage](docs/storage.md), [caching and recovery](docs/caching.md) and [contributing](CONTRIBUTING.md). This project uses the [MIT license](LICENSE), Copyright (c) 2026 quei.
