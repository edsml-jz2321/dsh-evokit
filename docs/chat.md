---
name: in-chat-tasks
description: Use EvoKit directly in a Codex or DeepSeek Harness conversation, recover a job and inspect its files.
---

# Run a task in your current conversation

## Summary

Ask the agent already in your conversation to use EvoKit. Give it the
goal and any relevant text. It uses the bundled `evokit` skill and a local
MCP server to plan, design checks, draft and revise text files. Python
controls the steps, evaluates the actual files and retains the results.
Studio is optional. No nested model client is launched.

Try asking in your preferred language.

> Use EvoKit to create catalog.json with prices 1 through 12 for products A
> through L. Check each price and show me the result.

The conversation can use your normal model quota. Use public inputs you
are willing to share with the active provider. The plugin accepts named
UTF-8 text, never a command, credential or local input path to read.
Use the host's normal file permissions to select relevant source text.

## Install once

For a single setup command, follow [Start here](../README.md#start-here).
Use the manual steps below for custom environments. For repository changes,
the bundled skill uses the host's [project workflow](projects.md).

Use the 0.2.0 source checkout for both the Python engine and plugin.
The published 0.1.11 packages predate chat mode. Install Python 3.11+,
Git and uv. Run these commands once from the repository root.

```console
uv tool install .
evokit tools --profile chat
```

The second command should list four tools. Ensure the application can
find that same `evokit` executable on PATH. An existing older installation
may still win PATH lookup. Use the checkout-specific alternative below
to keep an existing installation intact.

### Codex plugin

Use a CLI with `codex plugin` support. Register this repository as a
[local marketplace](https://developers.openai.com/plugins/build/plugins)
and install its plugin.

```console
codex plugin marketplace add .
codex plugin add dsh-evokit@evokit-local
codex mcp list
```

Look for the `evokit` server running `mcp --profile chat`. Restart an
already running desktop client and open a new conversation. If the plugin
is missing, check the EvoKit marketplace in the plugin directory and
confirm that local plugins are enabled. The marketplace references the
same portable bundle as DSH. Only the bundle goes into the plugin cache.
Reinstall the cached plugin when updating the checkout's bundled skills.

### Codex MCP only

If your client uses [MCP configuration](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)
directly, register the checkout executable once. Choose this or the plugin
installation above to avoid duplicate servers. The following commands work in a POSIX shell.

```sh
uv sync --frozen
codex mcp add evokit -- "$PWD/.venv/bin/evokit" mcp --profile chat
```

For PowerShell, resolve the Windows executable path.

```powershell
uv sync --frozen
codex mcp add evokit -- (Resolve-Path ./.venv/Scripts/evokit.exe).Path mcp --profile chat
```

This option provides the tools and server instructions without installing
the skill bundle. Keep the checkout and virtual environment at that path.

### DeepSeek Harness

Use Node 24, npm, pnpm and a configured DSH client. Package the source
bundle and add it to the profile you already use. For DSH's own chat,
run the following commands and reopen the conversation.

```console
npm pack ./integrations/dsh --ignore-scripts
dsh plugin --profile web add ./dsh-evokit-0.2.0.tgz
dsh web
```

For terminal-only use, choose the built-in `headless` profile instead.
Install the tarball once and pass a goal directly to DSH.

```console
dsh plugin --profile headless add ./dsh-evokit-0.2.0.tgz
dsh headless "Use EvoKit to build catalog.json with prices 1 through 12 for products A through L."
```

Use the same DSH profile for later conversations. On DSH 0.2.2-rc.4,
adding a plugin to a new custom profile name can produce a base profile
without a chat interface. Leave `EVOKIT_CONFIG`
and `EVOKIT_MCP_PROFILE` unset for ordinary chat. See [DSH setup](../integrations/dsh/README.md)
for running the checkout engine without a global install and selecting a
scored scenario. The standalone `evokit mcp` command keeps its previous
improver default.

## Follow the result

The agent handles these calls in the conversation. Keep the private job
ID if you want to continue elsewhere on the same host.

| Tool | What happens |
| --- | --- |
| `task_start` | A goal starts a fresh job. Optional `inputs` map names to literal text. Optional `required` pins exact output names. |
| `task_reply` | The host validates a single reply against the outstanding step, records it and advances to the next request. |
| `task_status` | Resume a local transition or recover the outstanding request after a lost response. It never starts a new job. |
| `task_result` | Inspect the checked files and limitations. Above 24,000 characters, request a named `file` and follow `next_offset` for additional pages. |
| `task_review` | Available only over MCP when the client advertises form elicitation. The user can accept, reject or dismiss the form after seeing the draft. |

A reply cannot choose the next phase, assign a score or grant a human
decision. A repeat submission using an old step ID is rejected. If the
conversation stops, ask "Use EvoKit to continue job JOB_ID" in a new
conversation. The job advances when the agent calls a tool. There is
no unattended agent between turns.

The [META workflow](auto.md#how-meta-decides) chooses how to compare
revisions. Check `evidence.level` in the result. A `paired` result uses
the same checks on both drafts. A `split` result uses separate checks
for confirmation, though the same conversation may have designed them.
An `unscored` draft requires human judgment.

Review the staged files before using them. When the phase is `review`,
the files are available as a draft. If the client cannot show a form,
the draft remains pending. A trusted operator can record a decision
using `evokit decide --state DIR --step-id ID --accept` or
`--reject "FEEDBACK"`. Use the job directory under the server's chat
root and the review step ID from `task_result`. Never treat a dismissed
form or a model's statement as recorded user approval.

## Scope and storage

- The host stores chat jobs in `~/.evokit/chat/JOB_ID`. Set
  `EVOKIT_CHAT_ROOT` in the server environment for a different private
  location. Keep job IDs and files private. Use a dedicated, access-controlled
  root per user. The server accepts no caller-selected output directories.
- Optionally set `EVOKIT_CHAT_FAMILY` on the host to reuse a
  [family strategy](learning.md) and record terminal feedback. The default
  library is the `experience` directory beside the chat root. Keep the same
  settings on resume. Chat never initiates paid replay training. A trusted
  host can use `evokit learn` with the same library and an independent reviewer.
- The same conversation sees design and review requests. A passing score
  measures the generated checks. It does not establish independent or blind
  verification. Chat runs declarative checks only. For a separate reviewer,
  isolated program checks or automatic cross-job learning, use
  [automatic jobs](auto.md). Keep [operator tools](tools.md) separate.
