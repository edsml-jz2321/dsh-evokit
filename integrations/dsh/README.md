# EvoKit for DeepSeek Harness

## Summary

The DSH plugin lets you give EvoKit a goal in the current conversation.
The `evokit` skill guides the agent through the next request from the Python
engine. You can inspect the result in chat without opening Studio or writing
a scenario. The bundle also includes `onboard`, `evolve` and `meta` for
scored campaigns. Install the matching Python engine alongside the bundle.

The **0.2.0 source checkout** supports managed META. DSH can submit patches
against a fixed version. Python tests approved changes on paired tasks and
requires sealed confirmation before moving the base. The published **0.1.11**
packages support the manual workflow. In manual mode, the operator confirms
after adoption and must revert if confirmation fails.

In one public BFCL pilot, held-out accuracy went from **41 to 47 of 50 after
confirmation**. Results on other tasks may differ.

For scored campaigns, supply editable file globs, stable tasks and a runner that
executes and scores each task. A keyless offline example in the
[repository](https://github.com/edsml-jz2321/dsh-evokit#minimal-example) runs
without a model or provider key.

## Start in chat from the source checkout

For one-step setup from the source root, run
`python3 scripts/setup_plugin.py dsh`. This installs the engine and
plugin together. Reopen your DSH profile. Ask EvoKit to improve the
current project or try `evokit demo` offline. The manual alternative follows.

Use Python 3.11+, uv, Git, Node 24, npm, pnpm and a configured DSH client.
Chat requires the source version of **both** components. Start in the
repository root in a shell with `EVOKIT_CONFIG`, `EVOKIT_MCP_PROFILE`
and `EVOKIT_MCP_COMMAND` unset. Install the plugin once in your
existing DSH chat profile. Here the built-in profile is `web`.

```console
npm pack ./integrations/dsh --ignore-scripts
dsh plugin --profile web add ./dsh-evokit-0.2.0.tgz
uv run --frozen dsh web
```

For later sessions, repeat only the last command from the checkout.
It puts the checkout's Python executable and `evokit` on PATH for DSH.
You can also set `EVOKIT_MCP_COMMAND` to the absolute path of that
`evokit` executable when launching DSH from a different project.

In DSH, ask "Use EvoKit to build catalog.json with prices 1 through 12
for products A through L." The agent uses `task_start`, follows the
requested steps with `task_reply` and retrieves the files with
`task_result`. Keep the job ID. If the conversation stops, give the agent
that ID in the same workspace and ask it to check `task_status` before
continuing. The DSH session can incur provider charges. Inspect the
actual files before using them.

For terminal-only tasks, use `headless` as the DSH profile when adding the
tarball. Then run `uv run --frozen dsh headless "Use EvoKit to sort Ada,
Grace, Ada into a unique names.txt"`. A new arbitrary profile name can
load only the base services without a chat UI. The Python MCP profile is
independent of the DSH profile. If only scenario tools appear, check the
environment settings below.

The source bundle was checked on Linux ARM64 with DSH 0.2.2-rc.4.
An offline agent exercised the registered headless tools through a full
catalog revision. The web profile was checked by inspecting the composed
configuration. These checks used no model requests.

## Install from the registry for manual campaigns

Install Python 3.11+, uv, Node 24, pnpm and DSH 0.2.2-rc.1 or later.
The published bundle was checked on Windows with DSH 0.2.2-rc.1 and
0.2.2-rc.4. Later releases and Linux and macOS integration remain unverified.

```console
dsh plugin --profile web add dsh-evokit
uv tool install dsh-evokit
dsh web
```

Run the last command from your scenario directory. The bundle uses `evokit`
on PATH and its own skills. For managed campaigns, use the source checkout.

## Try managed META from a source checkout

From the repository root, install the checkout's Python engine and run the
offline demo with Git and Node.js on PATH. No model or DSH session is needed.

```console
uv sync --frozen --group dev
uv run --frozen python examples/managed_meta.py
```

To try the native scenario binding, build and install the matching plugin
from this checkout into your DSH application profile. Use PowerShell from the
repository root. The example assumes a fresh trusted scenario at `./my-system`.

```powershell
npm pack ./integrations/dsh --ignore-scripts
dsh plugin --profile web add ./dsh-evokit-0.2.0.tgz
$env:EVOKIT_MCP_COMMAND = (Resolve-Path ./.venv/Scripts/evokit.exe).Path
$env:EVOKIT_WORKSPACE = (Resolve-Path ./my-system).Path
$env:EVOKIT_CONFIG = (Resolve-Path ./my-system/scenario.yaml).Path
dsh plugin --profile web list
```

Keep these settings for the DSH session. On POSIX, use `.venv/bin/evokit`
and export the corresponding variables.

| Native plugin setting | Effect |
| --- | --- |
| `EVOKIT_MCP_COMMAND` | Python CLI executable. Defaults to `evokit` on PATH. |
| `EVOKIT_WORKSPACE` | MCP working directory. Defaults to the directory where DSH starts. |
| `EVOKIT_CONFIG` | Select the improver profile and bind it to one scenario YAML. A relative path resolves under the MCP working directory. A blank value fails startup. |
| `EVOKIT_MCP_PROFILE` | Defaults to `chat` without a scenario. Choose `improver` without `EVOKIT_CONFIG` to restore unbound scenario access. The plugin rejects `operator` and rejects `chat` with a bound scenario. |
| `EVOKIT_SKILL_ROOT` | Directory containing the four skills. Defaults to the installed bundle's `skills` directory. |

Pass the bound path as `config` on every campaign tool call. The directory
setting alone permits requests for other scenarios in unbound improver
mode. The portable MCP manifest always starts the chat profile. To bind
a campaign with a portable client, configure it to launch
`evokit mcp --config /path/to/scenario.yaml` explicitly. Keep the operator
server, unbound connections, shell, private files and credentials outside
the improver's reach. The host controls those permissions.

## Hand proposals to DSH

On the trusted host, create a
[contract](https://github.com/edsml-jz2321/dsh-evokit/blob/main/docs/tools.md#operator-decisions)
in `contract.json`. Authorize the task budget before the first run. From the
checkout root, start the campaign before any smoke or execution in this epoch.

```console
uv run --frozen evokit run "Improve answer accuracy" --config ./my-system/scenario.yaml --contract contract.json --agent mcp
```

If the returned phase is `propose`, start `dsh web` with the
settings above. Give DSH the goal and bound path. Ask it to use `evolve` to
inspect `meta_status`, read the editable text with `version_files` and send
one batch using `meta_submit`. A successful submission returns `review`.
The operator checks the actual diffs and calls `meta_review` separately.
To delegate that decision to a configured reviewer, the trusted host can
instead resume the same campaign.

```console
uv run --frozen evokit run "Improve answer accuracy" --config ./my-system/scenario.yaml --agent mcp --reviewer claude --resume
```

An automated reviewer may approve changes that trigger paid execution.
Check the next phase before requesting further proposals. Only the operator
may authorize `meta_final`, with explicit human approval. For a lost response,
read `meta_status` before resuming the existing campaign.

For direct dispatch without DSH, choose `--agent codex`, `claude`, `openai`
or `command`. A goal without `--config` uses the generic task workflow.
See the [agent setup guide](https://github.com/edsml-jz2321/dsh-evokit/blob/main/docs/agents.md)
and [campaign guide](https://github.com/edsml-jz2321/dsh-evokit/blob/main/docs/campaign.md)
for provider settings and review policy.

## Install the published 0.1.11 release in an isolated profile

Download and verify
`dsh_evokit-0.1.11-py3-none-any.whl`, `dsh-evokit-0.1.11.tgz` and `SHA256SUMS` from the
[release page](https://github.com/edsml-jz2321/dsh-evokit/releases).
Use PowerShell with an existing scenario at `./my-system`.

```powershell
uv tool install ./dsh_evokit-0.1.11-py3-none-any.whl
$env:EVOKIT_WORKSPACE = (Resolve-Path ./my-system).Path  # optional; defaults to the directory where dsh starts
$env:DSH_HOME = Join-Path (Get-Location) 'private-dsh/home'
$env:DSH_AGENTS_HOME = Join-Path (Get-Location) 'private-dsh/agents'
$env:HOME = $env:DSH_HOME
$env:USERPROFILE = $env:DSH_HOME
$env:DSH_TELEMETRY_DISABLED = '1'
$env:DSH_TELEMETRY_MODE = 'DISABLED'
dsh plugin --profile evokit add ./dsh-evokit-0.1.11.tgz
dsh plugin --profile evokit list
dsh --profile evokit --dump-config
```

Keep these variables for each launch. On other shells, set the same absolute
paths using the shell's environment syntax. Package listing checks installation.
`--dump-config` checks configuration without starting an agent or making model
requests.

## Configure your improver

Use your own provider key in DSH's local credential settings or a process-local
environment variable. Set the provider URL and model in your private DSH profile.
Keep credentials out of version control. No particular gateway is required. For optional
file-key accounting, adapt
[the relay example](https://github.com/edsml-jz2321/dsh-evokit/blob/main/integrations/relay/README.md),
set `EVOKIT_IMPROVER_BASE_URL` to its loopback `/v1` endpoint and
`EVOKIT_RELAY_CLIENT_TOKEN` to its local client token, then apply
`improver.patch.yml` with `--patch`. Adapt the example model policy to your
provider and confirm model support and pricing before execution.

Use `onboard` to define the scenario. Keep `evokit mcp --profile operator
--config /path/to/scenario.yaml` in a separate trusted process. The operator
can also use the CLI or Python SDK. See the
[managed workflow](https://github.com/edsml-jz2321/dsh-evokit/blob/main/docs/tools.md#managed-meta-workflow)
for the commands and permissions.

## Inspect tools without a model

The source includes `list-tools.mjs` and `list-tools.patch.yml`. Copy the overlay
to a private directory, replace `EVOKIT_TOOL_INSPECTOR_URI` with the module's file
URI, and pass it with `--patch`. It disables model adapters and credential services
and exits after comparing registered MCP tools against `evokit tools` and
checking that the `evokit`, `onboard`, `evolve` and `meta` skills are registered.
The inspector passes the same working directory, profile and scenario binding to
`evokit tools`. Opening a fresh scenario can initialize its workspace.

## Add the market index

DSH ships no built-in plugin index. Enable **Custom plugin indexes**, open
**Discover → Add index source**, and enter
`https://edsml-jz2321.github.io/dsh-evokit/index.json`.
Its entries install the `dsh-evokit` package from npm.

Distributed under the [MIT license](LICENSE).
