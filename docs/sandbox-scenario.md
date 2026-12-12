---
name: sandboxed-command-scenarios
description: Use a YAML command scenario to score one task at a time in Bubblewrap or Docker.
---

# Run a scenario scorer in a sandbox

## Summary

Set `sandbox` and `sandbox_files` together in a YAML command scenario.
`Workspace.open`, CLI and MCP runs, [managed META](tools.md#managed-meta-workflow)
and `doctor --run` then launch each scoring command in a fresh offline sandbox.
The choice applies to the scorer. Configure [agent processes](agents.md)
separately. Omitting both fields keeps the existing trusted host command
and its `EVOKIT_*` file protocol. Python adapters run on the host.

## Configure the scorer

In an [onboarded scenario](onboarding.md), choose a fixed scoring program and
the exact UTF-8 files it needs. This example reads a capitalization rule from
`rule.txt`, initially containing `upper`. Use a JSON array in `tasks.json` with
unique task IDs and enough tasks for each required split. Each payload in this
example has a `text` string and an `expected` string.

```yaml
# scenario.yaml
editable: [rule.txt]
tasks: tasks.json
command: [python3, -I, score.py]
sandbox: bwrap
sandbox_files: [score.py]
timeout_seconds: 15
```

For Docker, replace `bwrap` with `docker:my-scorer:1` using a trusted local
image containing Python, `/bin/sh` and `cp`. Pin an image digest for repeatable
runs. Bubblewrap requires Linux user namespaces and the system interpreter.
See [command isolation](isolation.md) for resource limits and prerequisites.

The runner receives a JSON object with `id`, `group` and `payload` on stdin.
Write one UTF-8 [Result](onboarding.md) object to stdout and exit successfully.
Report the contract's cost unit on every invocation.

```python
# score.py
import json
import sys
from pathlib import Path

sample = json.load(sys.stdin)["payload"]
rule = Path("rule.txt").read_text(encoding="utf-8").strip()
transform = {"upper": str.upper, "lower": str.lower}.get(rule)
passed = transform is not None and transform(sample["text"]) == sample["expected"]
print(json.dumps({"outcome": passed, "reason": "exact match check", "cost": {"calls": 1}}))
```

The working directory contains copies of the candidate's editable files and
the exact paths in `sandbox_files`. Use `[]` when all support lives in the
image. Keep support files fixed and exclude credentials and other task data
from both sets. EvoKit rejects known private paths, the scenario YAML, the
configured task corpus and the playbook. The rest of the frozen checkout
stays on the host. Output files are discarded. Use the optional JSON `output`
field for public diagnostics and omit `trace_path`.

The program can read the current task, including any labels in its payload.
Keep scoring independent from candidate edits. In this example, the fixed
scorer reads a rule as data. Executing candidate code alongside the scorer
would let it influence the score. If evaluation must run untrusted programs,
use an independent trusted evaluator to check their outputs.

## Verify and recover

Run `evokit doctor --config scenario.yaml` for static checks. Test live
execution with `evokit doctor --config scenario.yaml --run` in a separate
calibration copy. Add `--labels` with reviewed public labels to verify scorer
agreement. Start managed META in a fresh workspace.

A missing runtime, unavailable image, timeout, invalid result or forbidden
trace path makes the task fail. EvoKit never retries the command on the host.
A failed arm blocks managed META. Inspect the operator's records, correct the
runtime and verify it in calibration. Start a new epoch when changing the
sandbox, command, support list or scorer.
