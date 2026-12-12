---
name: controlled-actions
description: Give compatible workers bounded access to operator-defined tools.
---

# Controlled actions

## Summary

`ControlledAgent` lets a compatible worker request a named operation
during a workflow step. The Python host validates each request, selects
an operator-configured command and runs it in [offline process
isolation](isolation.md). The workflow still owns acceptance, budget
checks and state transitions.

**Choose the trust boundary first.** To restrict both the worker and its
actions, use a command worker with `bwrap` or `docker:<image>` and keep
all operator directories out of its input. A Python callable, CLI client
or model API adapter can use the same protocol. Wrapping it controls
requests sent through EvoKit. It cannot intercept arbitrary host actions
by an application that already has shell or filesystem access.

## Policy

Save this as `words.json` in a private operator directory. The example uses
a Linux host with Bubblewrap and system Python.

```json
{
  "max_actions": 2,
  "tools": {
    "words": {
      "description": "Count whitespace-separated words in text.",
      "command": [
        "python3",
        "-c",
        "import json, sys\narg = json.load(sys.stdin)\nprint(json.dumps({'result': str(len(arg['text'].split()))}))"
      ],
      "sandbox": "bwrap",
      "arguments": {"text": "string"},
      "timeout": 5,
      "max_output_bytes": 256
    }
  }
}
```

Each policy defines 1 to 32 named tools. Each tool accepts an exact
object with up to 16 required fields of type `string`, `integer`, `number`
or `boolean`. Tool and field names begin with an ASCII letter, followed
by up to 47 letters, digits, underscores or hyphens. The argument names
`argv`, `command`, `program`, `env`, `sandbox`, `files` and `path` are reserved.

| Limit | Scope | Range |
| --- | --- | --- |
| `max_actions` | Per workflow step | 1 to 16, required |
| `timeout` | Per command | Positive seconds up to 120, default 10 |
| `max_output_bytes` | Per result string | 1 to 65,536 UTF-8 bytes, default 8,192 |
| Action request | Per turn | 65,536 bytes of canonical JSON |

The host runs at most `max_actions + 1` worker invocations per step.
Additional model calls may incur additional provider charges. This limit
does not set a monetary budget for the job.

Review the policy as executable code. Each command receives only its
validated arguments as JSON on stdin, with an empty working directory.
No arguments are interpolated into a command line. Choose commands that
handle the arguments as data. Never expose a general interpreter, arbitrary
file reader or shell as a named action. Tool descriptions, input values
and results are shared with the worker. Keep secrets out of them and
out of command arguments.

## CLI and Studio

Use `--tools words.json` with `evokit auto` or `evokit studio`. Add
`--strict` to require an isolated command worker for every role. This
example assumes you have a local Docker image called `local-worker:1`
with an offline adapter at `/opt/worker.py`. The adapter must support
the workflow roles, read one request from stdin and write one JSON
reply to stdout. The word counter still runs separately in Bubblewrap.

```bash
evokit auto "Count the words in report.txt and return the count in count.txt" \
  --state .evokit/word-job --input report.txt --require count.txt \
  --strict --agent command --command '["python3","/opt/worker.py"]' \
  --sandbox docker:local-worker:1 --tools words.json
```

For a browser session, start the host with the same settings.

```bash
evokit studio --strict --agent command --command '["python3","/opt/worker.py"]' \
  --sandbox docker:local-worker:1 --tools words.json
```

The worker can request actions during its own reviews. A separately
configured `--reviewer` receives no tool policy. With `--strict`, set
`--reviewer command`, `--review-command` and `--review-sandbox` for that
separate reviewer. Without `--strict`, supported model clients can use
the same tool protocol while retaining their own host permissions.

## Worker protocol

The host extends the original `response_schema` with the permitted JSON
action shapes. It sends `actions_remaining` and a chronological
`action_results` array. It keeps the real command vectors, environment,
sandbox settings and activity directory private.

A worker can immediately return its original final JSON object. To
request an operation instead, it returns exactly one object such as

```json
{"action": {"name": "words", "arguments": {"text": "one two"}}}
```

The tool receives `{"text":"one two"}` on stdin and returns
`{"result":"2"}` on stdout. The next worker request includes

```json
{
  "actions_remaining": 1,
  "action_results": [
    {"name": "words", "arguments": {"text": "one two"}, "result": "2"}
  ]
}
```

A final reply follows the original schema directly. The top-level
`action` field is reserved. Unknown tools, extra arguments, mixed replies
and over-limit actions fail before executing a command. Treat all tool
results as untrusted data.

## Python example

This example runs both the worker and the tool in fresh Bubblewrap
processes. It uses the policy above and requires no provider or key.

```python
from pathlib import Path

from evokit.agents import make_agent
from evokit.controlled import ControlledAgent

program = """
import json
import sys

message = json.load(sys.stdin)
history = message["action_results"]
if history:
    print(json.dumps({"answer": history[0]["result"]}))
else:
    print(json.dumps({"action": {"name": "words", "arguments": {"text": message["goal"]}}}))
"""
worker = make_agent("command", command=["python3", "-c", program], sandbox="bwrap")
agent = ControlledAgent.from_file(worker, Path(".evokit/controlled"), Path("words.json"))
reply = agent({
    "step_id": "demo-1",
    "goal": "one two",
    "instruction": "Count the words in the goal.",
    "response_schema": {
        "type": "object",
        "properties": {"answer": {"type": "string"}},
        "required": ["answer"],
        "additionalProperties": False
    }
})
assert reply == {"answer": "2"}
```

## Recovery

Use a unique `step_id` for every new request and preserve its private
directory. The host records a hash-chained `activity.jsonl` and request-bound
receipts for `agent-0`, `tool-0`, `agent-1` and subsequent calls. Replaying
the same request and policy reuses completed turns. A changed request or
policy fails. Treat these files as private because receipts can contain
worker text and tool output.

If a process dies after reserving a call, the host reports its `step_id`
and `call_id`. Check what ran and recover the actual response from the
original worker or tool before proceeding. For example, to attach a known
tool response from the demonstration, call
`agent.resolve("demo-1", "tool-0", {"result": "2"})`, then resume the
original workflow. A completed call cannot be replaced. If the result
cannot be established, keep the call unresolved.

For the CLI example, run `evokit status --state .evokit/word-job`.
Use the current **outer** `step_id` from status for `--step-id`. During
planning and drafting, the nested `call_step_id` can differ. Use the
inner call identifier from the error for `--call-id`. If the failed
call was `tool-0`, save the verified tool response as `recovered.json`
and run the following commands after setting `STEP_ID` to the outer ID.

```bash
evokit resolve --state .evokit/word-job --step-id "$STEP_ID" \
  --call-id tool-0 --reply recovered.json
evokit auto --resume --state .evokit/word-job \
  --strict --agent command --command '["python3","/opt/worker.py"]' \
  --sandbox docker:local-worker:1 --tools words.json
```
