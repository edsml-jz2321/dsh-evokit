# Command isolation

`evokit.isolation.run_process` runs a command selected by the operator. It
accepts explicit text files and stdin, starts one process with a deadline,
and returns its UTF-8 stdout. Give the worker only the inputs it needs. Keep
the journal, verification rules, hidden examples, credentials and private
workspace on the host.

| Mode | Use | Requirements and limits |
| --- | --- | --- |
| `docker:<image>` | Offline checks that need a specific runtime or dependencies | Local Docker daemon and a trusted image already on that daemon. EvoKit never pulls images. |
| `bwrap` | Offline Linux checks with system tools | Bubblewrap on PATH, working user and network namespaces, system binaries and libraries. Use external resource limits for CPU, memory and process counts. |
| `trusted` | Operator-approved host clients, including agents that need network access | The process has the operator's file and network permissions. Only use this mode with trusted executables and inputs safe for them to consume. |

`validate_command(argv, sandbox)` checks the command syntax and looks up
the host launcher without executing it. It cannot confirm that an image is
present, that a namespace can start, or that an in-sandbox executable exists.
The host resolves the launcher again immediately before staging each call.
A missing runtime or denied namespace fails the call. Switching to trusted
execution requires an explicit operator choice. A temporary directory and
a filtered environment alone provide no host access control.

## Example

On a Linux host with Bubblewrap and system Python, this check reads only
the supplied text and reports its length.

```python
from evokit.isolation import run_process

answer = run_process(
    ["python3", "-c", "from pathlib import Path\nprint(len(Path('draft').read_text()))"],
    stdin="",
    files={"draft": "Sample"},
    timeout=10,
    sandbox="bwrap",
)
assert answer.strip() == "6"
```

Each call creates a fresh working directory. Files use relative paths and
UTF-8 text. EvoKit rejects known private paths such as `.env` and `.ssh/`.
Check file contents before sharing them. The worker can edit its copies.
Changes are discarded on exit.
Pass payloads through `stdin` and `files`. Keep the executable, arguments,
image, environment and sandbox selection under operator control.

## Runtime boundaries

Both offline modes use UID and GID 65534, a read-only mount containing
only the projected files, a writable temporary `/work`, and a separate
network namespace. They require `/bin/sh` and `cp` to copy the input files
into scratch space. Arguments pass through as a literal vector. Both
modes reject custom environment overrides.

- [Docker](https://docs.docker.com/reference/cli/docker/container/run/)
  uses a read-only root filesystem, drops all capabilities and limits
  execution to one CPU, 512 MiB of memory and 64 processes. The temporary
  mounts at `/work` and `/tmp` allow 64 MiB each. Select an image with no
  secrets or additional volumes. Pin its digest for repeatable runs.
  The Docker client runs with an empty config directory. A local
  `DOCKER_HOST` Unix socket or named pipe can select the daemon.
- [Bubblewrap](https://manpages.debian.org/bookworm/bubblewrap/bwrap.1.en.html)
  exposes read-only system binary and library directories under `/usr`
  and the filesystem root. It creates private PID and mount namespaces.
  User-installed interpreters and virtual environments in home directories
  are unavailable. Use Docker when a checker requires extra packages.
- Trusted mode starts with the host PATH, a temporary home and minimal
  platform settings. The operator can supply selected environment values.
  Use absolute paths for executables outside PATH. Keep secrets out of
  command arguments and worker output.

Each output stream has a 4 MiB limit. Timeout, excess output, nonzero
exit or invalid stdout encoding fail the call. Errors omit the command
and child diagnostics. Treat successful stdout as untrusted data.
An interrupted command may have incurred external charges. Reconcile
uncertain work before any retry.

The isolation choice applies to the command launched through this API.
For a YAML runner, explicitly select process isolation as described in
[Sandboxed command scenarios](sandbox-scenario.md). In-process Python
adapters and scorers remain trusted host code.
For shared or adversarial workloads, provision a dedicated, restricted
runner and independent host resource limits.
