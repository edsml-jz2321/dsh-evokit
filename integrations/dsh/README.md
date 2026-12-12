# evokit for DeepSeek Harness

## Summary

The DSH plugin gives an agent evokit's MCP tools and the `onboard`, `evolve`
and `meta` skills. Install the Python engine separately. The trusted host
starts each campaign and controls review. Installing or starting the plugin
does not launch a campaign or authorize paid work.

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

## Install from the registry for manual campaigns

Install Python 3.11+, uv, Node 24, pnpm and DSH 0.2.2-rc.1 or later.
The published bundle was checked on Windows with DSH 0.2.2-rc.1 and
0.2.2-rc.4. Later releases and Linux and macOS integration remain unverified.

```console
dsh plugin --profile evokit add dsh-evokit
uv tool install dsh-evokit
dsh --profile evokit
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
from this checkout into a separate DSH profile. Use PowerShell from the
repository root. The example assumes a fresh trusted scenario at `./my-system`.

```powershell
npm pack ./integrations/dsh --ignore-scripts
dsh plugin --profile evokit-dev add ./dsh-evokit-0.2.0.tgz
$env:EVOKIT_MCP_COMMAND = (Resolve-Path ./.venv/Scripts/evokit.exe).Path
$env:EVOKIT_WORKSPACE = (Resolve-Path ./my-system).Path
$env:EVOKIT_CONFIG = (Resolve-Path ./my-system/scenario.yaml).Path
dsh plugin --profile evokit-dev list
```

Keep these settings for the DSH session. On POSIX, use `.venv/bin/evokit`
and export the corresponding variables.

| Native plugin setting | Effect |
| --- | --- |
| `EVOKIT_MCP_COMMAND` | Python CLI executable. Defaults to `evokit` on PATH. |
| `EVOKIT_WORKSPACE` | MCP working directory. Defaults to the directory where DSH starts. |
| `EVOKIT_CONFIG` | Bind the improver MCP server to one scenario YAML. A relative path resolves under the MCP working directory. A blank value fails startup. Omission leaves the server unbound. |
| `EVOKIT_SKILL_ROOT` | Directory containing the three skills. Defaults to the installed bundle's `skills` directory. |

Pass the bound path as `config` on every tool call. The directory setting
alone permits requests for other scenarios. If you use the portable MCP
manifest instead of the native DSH patch, configure the client to launch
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

If the returned phase is `propose`, start `dsh --profile evokit-dev` with the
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
checking that the `onboard`, `evolve` and `meta` skills are registered.
The inspector passes the same working directory and scenario binding to
`evokit tools`. Opening a fresh scenario can initialize its workspace.

## Add the market index

DSH ships no built-in plugin index. Enable **Custom plugin indexes**, open
**Discover → Add index source**, and enter
`https://edsml-jz2321.github.io/dsh-evokit/index.json`.
Its entries install the `dsh-evokit` package from npm.

Distributed under the [MIT license](LICENSE).
