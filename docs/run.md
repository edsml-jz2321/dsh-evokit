---
name: run-a-task
description: Start and resume text deliverables, configure acceptance checks or route work to a scored campaign.
---

# Run a task

## Summary

Give EvoKit a goal and selected text inputs. The planner proposes named outputs
and observable criteria. A worker writes a complete draft. The host checks its
shape, then waits for human review or runs the verification policy you chose.
An accepted job returns a directory of files. It never applies edits to your
source tree or publishes the files.

Use [automatic jobs](auto.md) for generated checks and within-job META
comparisons. Both commands can [share a family strategy](learning.md)
with `--family NAME`.

## Offline walkthrough

From this checkout, use Python 3.11+ and uv. This POSIX shell example runs two
instances of the local [demo program](../examples/task_agent.py). Its only job is
to sort and deduplicate names. It makes no network or model requests.

```sh
uv sync --frozen --group dev
root="$PWD"
demo="$(mktemp -d)"
cd "$demo"
printf 'Grace\nAda\nGrace\n' > names.txt
worker="$(python3 -c 'import json,sys; print(json.dumps([sys.executable,sys.argv[1]]))' "$root/examples/task_agent.py")"
reviewer="$(python3 -c 'import json,sys; print(json.dumps([sys.executable,sys.argv[1],"--review"]))' "$root/examples/task_agent.py")"
"$root/.venv/bin/evokit" run "Sort unique names into report.txt" \
  --input names.txt --require report.txt --state job \
  --agent command --command "$worker" --sandbox trusted \
  --reviewer command --review-command "$reviewer" --review-sandbox trusted
"$root/.venv/bin/evokit" status --state job
```

Expect `phase` to be `accepted` and `report.txt` in the returned `output` folder to
contain Ada followed by Grace. The reviewer checks the file against the source.
Use `trusted` only for host-approved programs. For untrusted offline executables
select [Bubblewrap or a local Docker image](isolation.md).

## Configure a job

Use `evokit run --help` for the options. The host chooses all executables,
models, endpoints and limits. An agent can propose file contents, but cannot
set its score, change a limit, run a check of its own choosing or authorize
a release.

| Option | Purpose |
| --- | --- |
| `--state DIR` | Private job directory. Defaults to `.evokit/task`. Choose a fresh directory for each new job. |
| `--input PATH` | Repeat for relative UTF-8 input files under the current directory. Only named inputs are read. |
| `--require PATH` | Repeat to fix the exact deliverables. Omit to use the planner's names. |
| `--agent` | Select `codex`, `claude`, `openai` or `command`. See [adapter prerequisites](agents.md). |
| `--reviewer` | Select an additional client for evaluation, using `--review-model`, `--review-endpoint`, `--review-command` or `--review-sandbox` as applicable. |
| `--max-attempts` | Draft count including the first draft. Defaults to three. |
| `--timeout` | Seconds per command or HTTP socket operation. Defaults to 180. |
| `--check`, `--check-sandbox` | Trusted verification command as a JSON argument array and its execution mode. |

Inputs and outputs are each limited to 64 files and a 1 MiB JSON file map.
Use UTF-8 and portable relative paths. Links, path traversal and common private
filenames are refused. Inspect ordinary files for sensitive content yourself.
Network clients receive the public request, including the goal and supplied
text. Keep the job directory private. It contains the journal, prompts or
input data, provider responses and all staged drafts. Keep secrets out of
arguments and check output.

Codex and Claude run as trusted installed clients. To use a compatible provider,
select `--agent openai --model MODEL --endpoint https://HOST/v1/chat/completions`
and supply `EVOKIT_API_KEY` in the operator environment. Separate invocations
do not establish reviewer independence. Choose a trusted reviewer or a separate
verification method. Provider charges are independent of the draft count.

### Checks and review

A verifier runs in a fresh directory populated with the draft. It receives
`goal`, `plan` and `inputs` as a JSON object on stdin. Return a JSON object such
as `{"passed":false,"feedback":"The report is missing two names."}` on stdout
with exit code zero. Reserve nonzero exits for operational failures. Use a
trusted verifier from the runtime image or a fixed absolute path on a trusted
host. Never use a worker-written file as the authoritative check.

A negative check returns the feedback to the worker. When both a verifier
and reviewer are set, the reviewer sees only drafts that pass verification.
When neither is set, inspect the files at `review` and take one action.

```console
evokit decide --state job --step-id ID --accept
evokit decide --state job --step-id ID --reject "Include the missing entries"
```

Replace ID with the current `step_id`. A rejection leaves a new `draft`
step for the next resume, or ends at `rejected` when attempts run out.
An accepted file has passed the chosen policy. A model opinion alone cannot
prove semantic correctness. Automation should inspect `phase` even on exit
code zero. A paused or rejected job also returns a valid JSON status.

### Recovery

Read `evokit status --state job`. Use `evokit run` with the same goal,
`--state job --resume` and the worker and reviewer settings. Omit file inputs,
required names and verification options. The journal retains the original
inputs, plan, draft limit and check. Resume validates the recorded output
before trusting it.

A response that reached storage is reused for the same request. If the call
may have started but no usable reply was committed, first check the external
job and its cost. Retrieve its actual reply, then run
`evokit resolve --state job --step-id ID --reply recovered.json` and resume.
Only the operator should attach a reconciled response. The original receipt
is kept. The same validation rules apply to the recovered reply.

## Scored campaigns

For repeatable optimization, use a frozen [scenario](onboarding.md) and a
[META contract](tools.md#operator-decisions). Keep the contract outside the
scenario. The example below can spend provider and evaluation budget.

```console
evokit run "Improve accuracy without adding calls" --config system/scenario.yaml --contract contract.json --agent codex --reviewer claude --max-generations 3
```

To use DSH, replace the improver with `--agent mcp` and connect the
[bound plugin](../integrations/dsh/README.md) to that scenario. At `propose`
the host returns control to the MCP client. After `meta_submit`, continue with
the same goal, config and adapters using `--resume`. Omit the launch limits.
Use `evokit resolve --config system/scenario.yaml --step-id ID --reply recovered.json`
for reconciled campaign responses. The [Campaign SDK](campaign.md) exposes
the same loop to Python callers. Final measurement requires separate approval.
