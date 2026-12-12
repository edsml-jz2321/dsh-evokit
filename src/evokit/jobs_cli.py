"""Trusted host entry points for general jobs and scored campaigns."""

from __future__ import annotations

import argparse
import json
from contextlib import closing
from pathlib import Path
from typing import Any

from .agents import Agent, _decode, make_agent
from .campaign import Campaign
from .storage import public_path
from .task_run import TaskRun
from .workspace import Workspace

_DEFAULT_STATE = Path(".evokit/task")
_ADAPTERS = ("codex", "claude", "openai", "command")


def _agent(options: argparse.Namespace, reviewer: bool = False) -> Agent | None:
    name = options.reviewer if reviewer else options.agent
    prefix = "review_" if reviewer else ""
    fields = {k: getattr(options, prefix + k) for k in ("command", "sandbox", "model", "endpoint")}
    if name in (None, "mcp"):
        if any(value is not None for value in fields.values()):
            raise ValueError("Adapter settings require a local agent or reviewer")
        return None
    return make_agent(name, **fields, timeout=options.timeout)


def _inputs(names: list[str]) -> dict[str, str]:
    result = {}
    if len(names) > 64:
        raise ValueError("Choose at most 64 inputs")
    for name in names:
        path = Path(public_path(name))
        if any(
            p.is_symlink() or getattr(p, "is_junction", lambda: False)()
            for p in (path, *path.parents)
        ):
            raise ValueError("Input must not follow links")
        if name in result or not path.is_file() or path.stat().st_size > 1024 * 1024:
            raise ValueError("Expected unique regular input files of at most 1 MiB")
        result[name] = path.read_bytes().decode("utf-8")
    return result


def _run(options: argparse.Namespace) -> dict:
    agent = _agent(options)
    reviewer = _agent(options, reviewer=True)
    if options.config:
        if any(
            (
                options.state,
                options.input,
                options.require,
                options.check is not None,
                options.check_sandbox,
            )
        ):
            raise ValueError("A scored campaign takes its data and checks from the scenario")
        if options.resume and any(getattr(options, k) is not None for k in _LIMITS):
            raise ValueError("Omit generation, worker and cost limits on resume")
        if options.max_attempts is not None:
            raise ValueError("Use --max-generations for scored campaigns")
        contract = None
        if options.contract:
            contract = json.loads(options.contract.read_text(encoding="utf-8-sig"))
        with closing(Workspace.open(options.config)) as workspace:
            campaign = Campaign(workspace, agent, reviewer)
            return campaign.run(
                options.goal,
                contract=contract,
                resume=options.resume,
                **{k: v for k, v in vars(options).items() if k in _LIMITS and v is not None},
            )

    if options.contract or any(getattr(options, k) is not None for k in _LIMITS):
        raise ValueError("A contract and scenario parameters require --config")
    if agent is None:
        raise ValueError("MCP handoff requires a scored campaign with --config")
    run = TaskRun(options.state or _DEFAULT_STATE, agent, reviewer)
    if options.resume:
        saved = run.status()
        if saved["goal"] != options.goal:
            raise ValueError("Goal differs from the recorded task")
        if options.max_attempts is not None and options.max_attempts != saved["max_attempts"]:
            raise ValueError("Resume cannot change the attempt limit")
        if reviewer is not None and not saved["reviewer"]:
            raise ValueError("Resume cannot add automated review to an existing task")
        if (
            saved["reviewer"]
            and reviewer is None
            and saved["phase"] not in {"accepted", "rejected"}
        ):
            raise ValueError("Resume requires the configured reviewer")
        if options.input or options.require or options.check is not None or options.check_sandbox:
            raise ValueError("Resume uses saved inputs, outputs and checks. Omit these options.")
        return run.resume()
    return run.run(
        options.goal,
        inputs=_inputs(options.input),
        required=options.require,
        check=options.check,
        sandbox=options.check_sandbox,
        timeout=options.timeout,
        max_attempts=3 if options.max_attempts is None else options.max_attempts,
    )


_LIMITS = ("max_generations", "min_proposals", "workers", "max_task_cost")


def _resolve(options: argparse.Namespace) -> dict:
    reply = _decode(options.reply.read_bytes())
    if options.config:
        with closing(Workspace.open(options.config)) as ws:
            Campaign(ws).resolve(options.step_id, reply)
    else:
        TaskRun(options.state or _DEFAULT_STATE).resolve(options.step_id, reply)
    return {"step_id": options.step_id, "resolved": True}


def run_cli(argv: list[str]) -> dict[str, Any]:
    """Run one trusted host command.

    Args:
        argv: Command and arguments after the executable.

    Returns:
        dict: Serializable checkpoint or resolution receipt.
    """
    parser = argparse.ArgumentParser(prog="evokit", allow_abbrev=False)
    commands = parser.add_subparsers(dest="command_name", required=True)
    run = commands.add_parser("run", allow_abbrev=False)
    run.add_argument("goal")
    run.add_argument("--state", type=Path, help="Job directory, default .evokit/task")
    run.add_argument("--resume", action="store_true", help="Continue with the frozen plan")
    run.add_argument("--timeout", type=float, default=180, help="Seconds per external invocation")
    run.add_argument("--agent", choices=(*_ADAPTERS, "mcp"), required=True)
    run.add_argument("--reviewer", choices=_ADAPTERS, help="Separate trusted review client")
    for prefix in ("", "review-"):
        run.add_argument(f"--{prefix}model")
        run.add_argument(f"--{prefix}endpoint", help="Full Chat Completions URL")
        run.add_argument(f"--{prefix}command", type=json.loads, help="JSON argument array")
        run.add_argument(f"--{prefix}sandbox", help="bwrap, docker:<image> or explicit trusted")
    jobs = run.add_argument_group("Text deliverables")
    jobs.add_argument("--input", action="append", default=[], help="Relative UTF-8 input path")
    jobs.add_argument("--require", action="append", help="Exact required output path, repeatable")
    jobs.add_argument("--check", type=json.loads, help="Verifier argument array in JSON")
    jobs.add_argument("--check-sandbox", help="bwrap, docker:<image> or explicit trusted")
    jobs.add_argument("--max-attempts", type=int, help="Draft limit including first attempt (3)")
    campaign = run.add_argument_group("Scored campaigns")
    campaign.add_argument("--config", type=Path, help="Trusted scenario YAML")
    campaign.add_argument("--contract", type=Path, help="META contract JSON for new campaigns")
    for key in _LIMITS:
        campaign.add_argument(
            "--" + key.replace("_", "-"), type=float if key == "max_task_cost" else int
        )
    status = commands.add_parser("status", allow_abbrev=False)
    status.add_argument("--state", type=Path, default=_DEFAULT_STATE)
    decide = commands.add_parser("decide", allow_abbrev=False)
    decide.add_argument("--state", type=Path, default=_DEFAULT_STATE)
    decide.add_argument("--step-id", required=True)
    decision = decide.add_mutually_exclusive_group(required=True)
    decision.add_argument("--accept", action="store_true")
    decision.add_argument("--reject", metavar="FEEDBACK")
    recover = commands.add_parser("resolve", allow_abbrev=False)
    location = recover.add_mutually_exclusive_group()
    location.add_argument("--config", type=Path)
    location.add_argument("--state", type=Path)
    recover.add_argument("--step-id", required=True)
    recover.add_argument("--reply", type=Path, required=True, help="Reconciled JSON response")
    options = parser.parse_args(argv)
    if options.command_name == "run":
        return _run(options)
    if options.command_name == "resolve":
        return _resolve(options)
    task = TaskRun(options.state)
    if options.command_name == "status":
        return task.status()
    return task.decide(
        options.step_id,
        passed=options.accept,
        feedback="Accepted by operator" if options.accept else options.reject,
    )
