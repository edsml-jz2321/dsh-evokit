# Connect a worker or reviewer

An `Agent` is a callable that takes a public request dictionary and returns one
reply dictionary. The host chooses the agent. Never let a model choose the
program, endpoint, credential, sandbox or acceptance policy for the next call.
Keep private measurements and secrets out of the request. A network agent sends
the whole request to its provider.

## Python and custom programs

Pass a callable directly when the implementation is trusted Python. No registry
or subclass is needed. The workflow supplies the instruction, `response_schema`
and any public context. It validates the returned object against that step's
contract before accepting it.

```python
from evokit.agents import Agent, make_agent

request = {
    "instruction": "Write a short title",
    "response_schema": {
        "type": "object",
        "properties": {"title": {"type": "string"}},
        "required": ["title"],
        "additionalProperties": False,
    },
}


def fixed_title(request: dict) -> dict:
    return {"title": "Weekly report"}


author: Agent = fixed_title
assert author(request)["title"] == "Weekly report"
```

For programs in other languages, choose `command`. The operator supplies literal
arguments and an explicit [execution mode](isolation.md). This example uses a
locally available image containing the worker.

```python
author = make_agent(
    "command",
    command=["/app/write-title", "--json"],
    sandbox="docker:my-worker:1",
    timeout=30,
)
```

Read a single UTF-8 JSON request from standard input. Write one JSON object to
standard output and exit with status 0. Use standard error for diagnostics.
The worker starts in an empty, disposable directory on every call. Requests
carry their own context. The adapter passes no provider keys to commands.
Use `trusted` only for programs with permission to run on the host.

## Model adapters

| Adapter | Operator setup | Behavior |
| --- | --- | --- |
| `make_agent("codex")` | Install a recent [Codex CLI](https://developers.openai.com/codex/cli/reference/). Use a dedicated signed-in `CODEX_HOME` or supply `CODEX_API_KEY` to the process. | Runs `codex exec` with stdin, ephemeral sessions, read-only sandbox, user configuration skipped, shell and web search disabled and no configured MCP servers. With no explicit home or key, the client uses the operator's default Codex directory. |
| `make_agent("claude")` | Install a recent [Claude Code CLI](https://code.claude.com/docs/en/cli-reference) and provide `ANTHROPIC_API_KEY` to the process. | Uses print mode, no built-in tools, strict MCP configuration, no session persistence and [bare mode](https://code.claude.com/docs/en/headless). Bare mode requires an API key even with a subscription login. |
| `make_agent("openai", model=..., endpoint=...)` | Provide `EVOKIT_API_KEY`, the exact model name and a full trusted Chat Completions URL. | Requires [JSON object mode](https://developers.openai.com/api/docs/guides/structured-outputs/) and one completed text reply. Direct HTTPS requests only, except HTTP for loopback test services. Redirects are refused. |

For an OpenAI-compatible provider such as [DeepSeek](https://api-docs.deepseek.com/guides/json_mode),
use the operator's configured model name and a provider-specific key.

```python
import os

reviewer = make_agent(
    "openai",
    endpoint="https://api.deepseek.com/chat/completions",
    model=os.environ["REVIEW_MODEL"],
)
```

Both CLI adapters accept an optional `model` argument. They invoke trusted
vendor software with a disposable working directory. They rely on the installed
client's flags, authentication and administrative policies. They do not provide
an OS isolation boundary for untrusted executables. Use a dedicated account for
the client and keep operator records inaccessible to that account. An
unsupported CLI flag fails the call. EvoKit never retries with weaker settings.

External adapters reject malformed, duplicate-key or non-object JSON.
The default timeout is 180 seconds per subprocess or HTTP socket operation.
EvoKit makes one dispatch per call. Vendor software can implement internal
retries. A timeout or a malformed answer may still incur a provider charge.
Check accounting before resuming an uncertain call. The scenario execution
budget does not impose a spending limit on agent services.
